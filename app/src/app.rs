//! The one model behind the window and the tray. It lives as long as the process.

use std::{
    collections::HashMap,
    path::PathBuf,
    sync::mpsc,
    time::{Duration, Instant},
};

use futures::{
    StreamExt as _,
    channel::{mpsc as stream, oneshot},
};
use gpui_kit::*;

use crate::{
    api::{ApiError, Client},
    engine::{self, Command, Event, Monitor, Timing},
    model::{
        self, Alert, Alerts, Engine, EngineState, LogBuffer, LogTabs, Phase, Server, Settings,
    },
    tray::Look,
    update::{self, Update},
};

const UPDATE_INTERVAL: Duration = Duration::from_secs(24 * 60 * 60);
/// Longest wait for the engine before the window side exits anyway.
const QUIT_LIMIT: Duration = Duration::from_secs(15);

pub struct AppModel {
    pub engine: Engine,
    pub state: Option<EngineState>,
    pub logs: LogBuffer,
    pub log_tabs: LogTabs,
    pub update: Update,
    client: Option<Client>,
    commands: mpsc::Sender<Command>,
    /// Switches the user moved, until the engine reports the same.
    wanted: HashMap<String, Wanted>,
    alerts: Alerts,
    leaving: Option<Leaving>,
    last_check: Option<Instant>,
}

struct Wanted {
    connect: bool,
    /// Reports left to wait for after the engine accepted the request.
    reports: Option<u8>,
}

enum Leaving {
    Quit,
    Install(PathBuf),
}

/// A message for whichever window is open.
pub struct Notice(pub String);

impl EventEmitter<Notice> for AppModel {}
impl EventEmitter<Alert> for AppModel {}

impl AppModel {
    pub fn new(cx: &mut Context<Self>) -> Self {
        cx.spawn(async move |this, cx| {
            loop {
                cx.background_executor()
                    .timer(Duration::from_secs(10))
                    .await;
                if this
                    .update(cx, |this, cx| this.check_on_schedule(cx))
                    .is_err()
                {
                    return;
                }
            }
        })
        .detach();
        Self {
            engine: Engine::Starting,
            state: None,
            logs: LogBuffer::default(),
            log_tabs: LogTabs::default(),
            update: update::initial(),
            client: None,
            commands: Self::watch_engine(cx),
            wanted: HashMap::new(),
            alerts: Alerts::default(),
            leaving: None,
            last_check: None,
        }
    }

    fn watch_engine(cx: &mut Context<Self>) -> mpsc::Sender<Command> {
        let (commands, receiver) = mpsc::channel();
        let (sender, mut events) = stream::unbounded();
        let monitor = Monitor {
            home: engine::home(),
            launch: engine::launch,
            send: move |event| {
                let _ = sender.unbounded_send(event);
            },
            commands: receiver,
            timing: Timing::default(),
        };
        std::thread::spawn(move || monitor.run());
        cx.spawn(async move |this, cx| {
            while let Some(event) = events.next().await {
                if this
                    .update(cx, |this, cx| this.on_event(event, cx))
                    .is_err()
                {
                    return;
                }
            }
        })
        .detach();
        commands
    }

    fn on_event(&mut self, event: Event, cx: &mut Context<Self>) {
        match event {
            Event::Starting => {
                self.engine = Engine::Starting;
                self.client = None;
            }
            Event::Connected(client) => {
                self.client = Some(client);
                self.logs.engine_restarted();
            }
            Event::State(state) => {
                for alert in self.alerts.update(&state) {
                    cx.emit(alert);
                }
                let unchanged =
                    self.engine == Engine::Running && self.state.as_ref() == Some(&*state);
                self.engine = Engine::Running;
                let waiting = self.wanted.len();
                self.wanted.retain(|id, wanted| {
                    let Some(server) = state.servers.iter().find(|server| server.id == *id) else {
                        return false;
                    };
                    if let Some(reports) = &mut wanted.reports {
                        *reports = reports.saturating_sub(1);
                        return server.enabled != wanted.connect && *reports > 0;
                    }
                    true
                });
                self.log_tabs.sync(&state.servers);
                self.state = Some(*state);
                if unchanged && waiting == self.wanted.len() {
                    return;
                }
            }
            Event::Logs(lines) => self.logs.push(lines),
            Event::Down(reason) => {
                self.engine = Engine::Down(reason);
                self.client = None;
                self.wanted.clear();
            }
            Event::Stopped => match self.leaving.take() {
                Some(Leaving::Install(file)) => self.install(file, cx),
                _ => cx.quit(),
            },
        }
        cx.notify();
    }

    pub fn servers(&self) -> &[Server] {
        self.state.as_ref().map_or(&[], |state| &state.servers)
    }

    pub fn server(&self, id: &str) -> Option<&Server> {
        self.servers().iter().find(|server| server.id == id)
    }

    pub fn open_log_tab(&mut self, id: &str, cx: &mut Context<Self>) {
        let servers = self.state.as_ref().map_or(&[][..], |state| &state.servers);
        self.log_tabs.open(id, servers);
        cx.notify();
    }

    /// Called while the log page shows the open tab.
    pub fn view_logs(&mut self, cx: &mut Context<Self>) {
        if self.log_tabs.view(&self.logs) {
            cx.notify();
        }
    }

    pub fn settings(&self) -> Option<&Settings> {
        self.state.as_ref().map(|state| &state.settings)
    }

    /// Whether the engine can take requests now.
    pub fn is_ready(&self) -> bool {
        self.engine == Engine::Running && self.client.is_some()
    }

    /// What to show for a server. Old reports say nothing once the engine is gone.
    pub fn phase(&self, server: &Server) -> Phase {
        if self.engine != Engine::Running {
            return Phase::Off;
        }
        match self.wanted.get(&server.id) {
            Some(wanted) if !wanted.connect => Phase::Off,
            Some(_) if server.phase == Phase::Off => Phase::Connecting,
            _ => server.phase,
        }
    }

    pub fn is_enabled(&self, server: &Server) -> bool {
        self.wanted
            .get(&server.id)
            .map_or(server.enabled, |wanted| wanted.connect)
    }

    pub fn look(&self) -> Look {
        let state = self.state.as_ref();
        Look {
            phase: model::overall(state, &self.engine),
            text: model::tray_text(state, &self.engine),
            can_connect: self.is_ready() && !self.servers().is_empty(),
            update: self.update.ready_version().map(str::to_string),
        }
    }

    /// Runs one engine request on its own thread; a test of a server can take minutes.
    pub fn request<T, F>(&self, job: F) -> impl Future<Output = Result<T, ApiError>> + use<T, F>
    where
        T: Send + 'static,
        F: FnOnce(&Client) -> Result<T, ApiError> + Send + 'static,
    {
        let (sender, answer) = oneshot::channel();
        if let Some(client) = self.client.clone() {
            let commands = self.commands.clone();
            std::thread::spawn(move || {
                let _ = sender.send(job(&client));
                let _ = commands.send(Command::Poll);
            });
        }
        async move { answer.await.unwrap_or(Err(ApiError::Refused)) }
    }

    fn send(
        &self,
        cx: &mut Context<Self>,
        job: impl FnOnce(&Client) -> Result<(), ApiError> + Send + 'static,
        done: impl FnOnce(&mut Self, bool) + 'static,
    ) {
        let answer = self.request(job);
        cx.spawn(async move |this, cx| {
            let answer = answer.await;
            let _ = this.update(cx, |this, cx| {
                done(this, answer.is_ok());
                if let Err(error) = answer {
                    cx.emit(Notice(error.to_string()));
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub fn set_connected(&mut self, id: &str, connect: bool, cx: &mut Context<Self>) {
        self.set_wanted(vec![id.to_string()], connect, cx, {
            let id = id.to_string();
            move |client| client.set_connected(&id, connect)
        });
    }

    pub fn set_all_connected(&mut self, connect: bool, cx: &mut Context<Self>) {
        let ids = self.servers().iter().map(|server| server.id.clone());
        self.set_wanted(ids.collect(), connect, cx, move |client| {
            client.set_all_connected(connect)
        });
    }

    fn set_wanted(
        &mut self,
        ids: Vec<String>,
        connect: bool,
        cx: &mut Context<Self>,
        job: impl FnOnce(&Client) -> Result<(), ApiError> + Send + 'static,
    ) {
        for id in &ids {
            let wanted = Wanted {
                connect,
                reports: None,
            };
            self.wanted.insert(id.clone(), wanted);
        }
        cx.notify();
        self.send(cx, job, move |this, accepted| {
            for id in ids {
                if !accepted {
                    this.wanted.remove(&id);
                } else if let Some(wanted) = this.wanted.get_mut(&id) {
                    // One report may already have been on its way when the engine accepted.
                    wanted.reports = Some(2);
                }
            }
        });
    }

    pub fn trust_host(&mut self, id: String, fingerprint: String, cx: &mut Context<Self>) {
        self.send(
            cx,
            move |client| client.trust_host(&id, &fingerprint),
            |_, _| {},
        );
    }

    pub fn restart_component(&mut self, name: &'static str, cx: &mut Context<Self>) {
        self.send(cx, move |client| client.restart_component(name), |_, _| {});
    }

    pub fn change_settings(&mut self, changes: serde_json::Value, cx: &mut Context<Self>) {
        let answer = self.request(move |client| client.change_settings(changes));
        cx.spawn(async move |this, cx| {
            let answer = answer.await;
            let _ = this.update(cx, |this, cx| {
                match answer {
                    Ok(settings) => {
                        if let Some(state) = &mut this.state {
                            state.settings = settings;
                        }
                    }
                    Err(error) => cx.emit(Notice(error.to_string())),
                }
                cx.notify();
            });
        })
        .detach();
    }

    pub fn restart_engine(&self) {
        let _ = self.commands.send(Command::Restart);
    }

    /// Ends the engine and every connection, then this process.
    pub fn quit(&mut self, cx: &mut Context<Self>) {
        self.leave(Leaving::Quit, cx);
    }

    pub fn install_update(&mut self, cx: &mut Context<Self>) {
        if let Update::Ready { file, .. } = &self.update {
            let file = file.clone();
            self.update = Update::Installing;
            self.leave(Leaving::Install(file), cx);
            cx.notify();
        }
    }

    fn leave(&mut self, how: Leaving, cx: &mut Context<Self>) {
        let installing = matches!(how, Leaving::Install(_));
        self.leaving = Some(how);
        if self.commands.send(Command::Quit).is_err() {
            return self.on_event(Event::Stopped, cx);
        }
        if !installing {
            cx.spawn(async move |_, cx| {
                cx.background_executor().timer(QUIT_LIMIT).await;
                cx.update(|cx| cx.quit());
            })
            .detach();
        }
    }

    fn install(&mut self, file: PathBuf, cx: &mut Context<Self>) {
        let result = cx
            .background_executor()
            .spawn(async move { update::install(&file) });
        cx.spawn(async move |this, cx| {
            let result = result.await;
            let _ = this.update(cx, |this, cx| match result {
                Ok(()) => cx.quit(),
                Err(reason) => {
                    this.update = Update::Failed(format!("설치를 시작하지 못했습니다. {reason}"));
                    this.commands = Self::watch_engine(cx);
                    cx.notify();
                }
            });
        })
        .detach();
    }

    fn check_on_schedule(&mut self, cx: &mut Context<Self>) {
        let wanted = self
            .settings()
            .is_some_and(|settings| settings.update_check);
        let due = self
            .last_check
            .is_none_or(|last| last.elapsed() >= UPDATE_INTERVAL);
        if wanted && due {
            self.check_for_update(cx);
        }
    }

    pub fn check_for_update(&mut self, cx: &mut Context<Self>) {
        if !self.update.can_check() {
            return;
        }
        self.last_check = Some(Instant::now());
        self.update = Update::Checking;
        cx.notify();
        let (sender, answer) = oneshot::channel();
        std::thread::spawn(move || {
            let _ = sender.send(update::check());
        });
        cx.spawn(async move |this, cx| {
            let result = answer
                .await
                .unwrap_or_else(|_| Update::Failed("확인이 중단되었습니다.".into()));
            let _ = this.update(cx, |this, cx| {
                this.update = result;
                cx.notify();
            });
        })
        .detach();
    }
}
