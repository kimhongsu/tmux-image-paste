//! Finds or starts the engine process, watches it, and restarts it once when it dies.

use std::{
    fs,
    path::{Path, PathBuf},
    process::{Child, Command as Process, Stdio},
    sync::mpsc::{Receiver, RecvTimeoutError},
    time::{Duration, Instant},
};

use serde::Deserialize;

use crate::{
    api::{ApiError, Client},
    model::{EngineState, LogLine},
};

#[derive(Clone, Deserialize, PartialEq, Eq)]
struct Control {
    port: u16,
    token: String,
    pid: u32,
}

/// Where the engine keeps `control.json`, its settings and its logs.
pub fn home() -> PathBuf {
    if let Some(home) = isolated_home() {
        return home;
    }
    #[cfg(windows)]
    let base = std::env::var_os("LOCALAPPDATA").map(PathBuf::from);
    #[cfg(not(windows))]
    let base = std::env::var_os("XDG_DATA_HOME")
        .map(PathBuf::from)
        .or_else(|| std::env::home_dir().map(|home| home.join(".local/share")));
    base.or_else(std::env::home_dir)
        .unwrap_or_default()
        .join("tmux-image-paste")
}

/// A test run keeps its data here and must leave the user's PC alone.
pub fn isolated_home() -> Option<PathBuf> {
    std::env::var_os("TMUX_IMAGE_PASTE_HOME")
        .filter(|home| !home.is_empty())
        .map(PathBuf::from)
}

pub fn program() -> PathBuf {
    std::env::var_os("TMUX_IMAGE_PASTE_ENGINE").map_or_else(
        || {
            resources(&std::env::current_exe().unwrap_or_default())
                .join("engine")
                .join(format!(
                    "tmux-image-paste-engine{}",
                    std::env::consts::EXE_SUFFIX
                ))
        },
        PathBuf::from,
    )
}

/// Where the engine and the manual are installed: next to the program, or in the Resources
/// folder of a Mac app.
pub fn resources(program: &Path) -> PathBuf {
    let folder = program.parent().unwrap_or(Path::new(""));
    if cfg!(target_os = "macos") && folder.ends_with("Contents/MacOS") {
        folder.with_file_name("Resources")
    } else {
        folder.into()
    }
}

pub fn launch() -> Result<Child, String> {
    let program = program();
    let ui = std::env::current_exe().map_err(|error| error.to_string())?;
    let mut process = Process::new(&program);
    process
        .arg("--engine")
        .arg("--ui-exe")
        .arg(ui)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt as _;
        use windows_sys::Win32::System::Threading::{CREATE_NEW_PROCESS_GROUP, CREATE_NO_WINDOW};
        process.creation_flags(CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP);
    }
    process
        .spawn()
        .map_err(|error| format!("엔진을 실행하지 못했습니다. {error}\n{}", program.display()))
}

fn read_control(home: &Path) -> Option<Control> {
    serde_json::from_slice(&fs::read(home.join("control.json")).ok()?).ok()
}

/// `control.json` outlives a killed engine, so only an answer proves that it runs.
fn find_running(home: &Path) -> Option<(Control, Client)> {
    let control = read_control(home)?;
    let client = Client::new(control.port, &control.token);
    client.state().ok().map(|_| (control, client))
}

/// Another process, followed by its handle so that a reused id cannot confuse us.
struct Running(#[cfg(windows)] windows_sys::Win32::Foundation::HANDLE);

#[cfg(windows)]
impl Running {
    fn open(pid: u32) -> Option<Self> {
        use windows_sys::Win32::System::Threading::{OpenProcess, PROCESS_SYNCHRONIZE};
        let handle = unsafe { OpenProcess(PROCESS_SYNCHRONIZE, 0, pid) };
        (!handle.is_null()).then_some(Self(handle))
    }

    fn wait(&self, limit: Duration) {
        use windows_sys::Win32::System::Threading::WaitForSingleObject;
        unsafe { WaitForSingleObject(self.0, limit.as_millis() as u32) };
    }
}

#[cfg(windows)]
impl Drop for Running {
    fn drop(&mut self) {
        unsafe { windows_sys::Win32::Foundation::CloseHandle(self.0) };
    }
}

/// Only Windows locks the files of a running program.
#[cfg(not(windows))]
impl Running {
    fn open(_: u32) -> Option<Self> {
        None
    }

    fn wait(&self, _: Duration) {}
}

pub enum Command {
    /// Something changed; do not wait for the next poll.
    Poll,
    Restart,
    Quit,
}

pub enum Event {
    Starting,
    Connected(Client),
    State(Box<EngineState>),
    Logs(Vec<LogLine>),
    Down(String),
    /// The engine is gone because the user asked.
    Stopped,
}

#[derive(Debug, Default)]
struct RestartPolicy {
    last: Option<Instant>,
}

impl RestartPolicy {
    /// Whether to restart after the engine died at `now`.
    fn allow(&mut self, now: Instant) -> bool {
        let too_soon = self
            .last
            .is_some_and(|last| now.duration_since(last) < Duration::from_secs(60));
        self.last = (!too_soon).then_some(now);
        !too_soon
    }
}

#[derive(Clone, Copy)]
pub struct Timing {
    pub poll: Duration,
    pub start: Duration,
    pub stop: Duration,
}

impl Default for Timing {
    fn default() -> Self {
        Self {
            poll: Duration::from_secs(1),
            start: Duration::from_secs(20),
            stop: Duration::from_secs(10),
        }
    }
}

enum Outcome {
    Died(String),
    /// Another engine process wrote `control.json`.
    Replaced,
    Quit,
    Restart,
}

pub struct Monitor<L, S> {
    pub home: PathBuf,
    pub launch: L,
    pub send: S,
    pub commands: Receiver<Command>,
    pub timing: Timing,
}

impl<L, S> Monitor<L, S>
where
    L: FnMut() -> Result<Child, String>,
    S: Fn(Event),
{
    /// Runs until the user quits or the window side goes away.
    pub fn run(mut self) {
        let mut policy = RestartPolicy::default();
        loop {
            (self.send)(Event::Starting);
            let outcome = match self.attach() {
                Ok(Some((control, client))) => {
                    (self.send)(Event::Connected(client.clone()));
                    self.watch(&control, &client)
                }
                Ok(None) => Outcome::Quit,
                Err(reason) => {
                    (self.send)(Event::Down(reason));
                    self.wait_for_restart()
                }
            };
            let outcome = match outcome {
                Outcome::Died(reason) if !policy.allow(Instant::now()) => {
                    (self.send)(Event::Down(reason));
                    self.wait_for_restart()
                }
                outcome => outcome,
            };
            match outcome {
                Outcome::Quit => return (self.send)(Event::Stopped),
                Outcome::Restart => policy = RestartPolicy::default(),
                Outcome::Died(_) | Outcome::Replaced => {}
            }
        }
    }

    /// `None` when the user quit before the engine was ready.
    fn attach(&mut self) -> Result<Option<(Control, Client)>, String> {
        if let Some(found) = find_running(&self.home) {
            return Ok(Some(found));
        }
        let mut child = (self.launch)()?;
        let started = Instant::now();
        let mut quitting = false;
        loop {
            match self.commands.recv_timeout(Duration::from_millis(100)) {
                Ok(Command::Quit) | Err(RecvTimeoutError::Disconnected) => quitting = true,
                Ok(Command::Poll | Command::Restart) | Err(RecvTimeoutError::Timeout) => {}
            }
            if let Some((control, client)) = find_running(&self.home) {
                if quitting {
                    self.stop(&client);
                    return Ok(None);
                }
                return Ok(Some((control, client)));
            }
            // Exit code 0 means that it found another engine, which will answer soon.
            if let Ok(Some(status)) = child.try_wait()
                && !status.success()
            {
                return if quitting {
                    Ok(None)
                } else {
                    Err(
                        "엔진이 시작하자마자 종료되었습니다. 로그 폴더의 engine.log를 확인하세요."
                            .into(),
                    )
                };
            }
            if started.elapsed() > self.timing.start {
                let _ = child.kill();
                return if quitting {
                    Ok(None)
                } else {
                    Err("엔진이 시작되었지만 응답하지 않습니다.".into())
                };
            }
        }
    }

    fn watch(&self, control: &Control, client: &Client) -> Outcome {
        let mut after = 0;
        let mut failures = 0;
        loop {
            let error = match client.state() {
                Ok(state) => {
                    failures = 0;
                    (self.send)(Event::State(Box::new(state)));
                    None
                }
                Err(error) => Some(error),
            };
            match error {
                None => {
                    if let Ok(logs) = client.logs(after) {
                        after = logs.next;
                        if !logs.lines.is_empty() {
                            (self.send)(Event::Logs(logs.lines));
                        }
                    }
                }
                Some(error) => {
                    if read_control(&self.home).is_some_and(|now| now != *control) {
                        return Outcome::Replaced;
                    }
                    failures += 1;
                    let limit = if error == ApiError::Refused { 2 } else { 5 };
                    if failures >= limit {
                        return Outcome::Died(match error {
                            ApiError::Refused => {
                                "엔진이 예기치 않게 두 번 종료되어 다시 시작하지 않았습니다.".into()
                            }
                            error => error.to_string(),
                        });
                    }
                }
            }
            match self.commands.recv_timeout(self.timing.poll) {
                Ok(Command::Quit) => {
                    self.stop(client);
                    return Outcome::Quit;
                }
                // The window side ended without a quit, as at logoff. The engine stays.
                Err(RecvTimeoutError::Disconnected) => return Outcome::Quit,
                Ok(Command::Poll | Command::Restart) | Err(RecvTimeoutError::Timeout) => {}
            }
        }
    }

    fn stop(&self, client: &Client) {
        let process = read_control(&self.home).and_then(|control| Running::open(control.pid));
        let _ = client.quit();
        let started = Instant::now();
        while started.elapsed() < self.timing.stop {
            if client.state() == Err(ApiError::Refused) {
                // It still ends its children, and an installer waits to replace its files.
                if let Some(process) = process {
                    process.wait(self.timing.stop.saturating_sub(started.elapsed()));
                }
                return;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
    }

    fn wait_for_restart(&self) -> Outcome {
        loop {
            match self.commands.recv() {
                Ok(Command::Restart) => return Outcome::Restart,
                Ok(Command::Quit) | Err(_) => return Outcome::Quit,
                Ok(Command::Poll) => {}
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::api::fake;
    use std::sync::{
        Arc,
        atomic::{AtomicUsize, Ordering},
        mpsc,
    };

    struct Home(PathBuf);

    impl Home {
        fn new(name: &str) -> Self {
            let path = std::env::temp_dir().join(format!("tip-ui-{name}-{}", std::process::id()));
            let _ = fs::remove_dir_all(&path);
            fs::create_dir_all(&path).unwrap();
            Self(path)
        }
    }

    impl Drop for Home {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn write_control(home: &Path, port: u16, pid: u32) {
        let text = format!(
            r#"{{"port":{port},"token":"{}","pid":{pid},"version":"0.3.0"}}"#,
            fake::TOKEN
        );
        fs::write(home.join("control.json"), text).unwrap();
    }

    fn fake_engine() -> fake::Engine {
        fake::Engine::start(|line| match line.split('?').next().unwrap() {
            "GET /state" => (200, fake::STATE.into()),
            "GET /logs" => (
                200,
                r#"{"next":1,"lines":[{"n":1,"ts":"t","level":"info","server":"","text":"x"}]}"#
                    .into(),
            ),
            _ => (200, "{}".into()),
        })
    }

    fn dead_port() -> u16 {
        std::net::TcpListener::bind("127.0.0.1:0")
            .unwrap()
            .local_addr()
            .unwrap()
            .port()
    }

    /// A child that has already ended with `code`.
    fn ended(code: i32) -> Child {
        #[cfg(windows)]
        let mut process = Process::new("cmd");
        #[cfg(windows)]
        process.args(["/c", &format!("exit {code}")]);
        #[cfg(not(windows))]
        let mut process = Process::new("sh");
        #[cfg(not(windows))]
        process.args(["-c", &format!("exit {code}")]);
        process.spawn().unwrap()
    }

    fn start(
        home: &Home,
        launch: impl FnMut() -> Result<Child, String> + Send + 'static,
    ) -> (mpsc::Sender<Command>, mpsc::Receiver<Event>) {
        let (commands, receiver) = mpsc::channel();
        let (sender, events) = mpsc::channel();
        let monitor = Monitor {
            home: home.0.clone(),
            launch,
            send: move |event| {
                let _ = sender.send(event);
            },
            commands: receiver,
            timing: Timing {
                poll: Duration::from_millis(20),
                start: Duration::from_secs(5),
                stop: Duration::from_millis(300),
            },
        };
        std::thread::spawn(move || monitor.run());
        (commands, events)
    }

    fn wait_for(events: &mpsc::Receiver<Event>, wanted: impl Fn(&Event) -> bool) -> Event {
        loop {
            let event = events
                .recv_timeout(Duration::from_secs(20))
                .expect("the event never came");
            if wanted(&event) {
                return event;
            }
        }
    }

    #[test]
    fn reuses_a_running_engine() {
        let home = Home::new("reuse");
        let engine = fake_engine();
        write_control(&home.0, engine.port, 1);
        let (commands, events) = start(&home, || panic!("must not start a second engine"));
        wait_for(&events, |event| matches!(event, Event::State(_)));
        wait_for(
            &events,
            |event| matches!(event, Event::Logs(lines) if lines.len() == 1),
        );
        engine.stop();
        drop(commands);
    }

    #[test]
    fn starts_an_engine_when_control_json_is_stale() {
        let home = Home::new("stale");
        write_control(&home.0, dead_port(), 1);
        let engine = fake_engine();
        let (path, port) = (home.0.clone(), engine.port);
        let (commands, events) = start(&home, move || {
            write_control(&path, port, 2);
            Ok(ended(0))
        });
        wait_for(&events, |event| matches!(event, Event::Connected(_)));
        engine.stop();
        drop(commands);
    }

    #[test]
    fn a_stranger_on_the_old_port_is_not_the_engine() {
        let home = Home::new("stranger");
        let stranger = fake::Engine::start(|_| (200, "<html>".into()));
        write_control(&home.0, stranger.port, 1);
        assert!(find_running(&home.0).is_none());
        stranger.stop();
        fs::write(home.0.join("control.json"), "").unwrap();
        assert!(find_running(&home.0).is_none());
    }

    #[test]
    fn restarts_once_and_then_reports() {
        let home = Home::new("restart");
        let launches = Arc::new(AtomicUsize::new(0));
        let (path, count) = (home.0.clone(), launches.clone());
        let (commands, events) = start(&home, move || {
            count.fetch_add(1, Ordering::SeqCst);
            // Answers the start probe and the first poll, then disappears.
            let engine = Arc::new(std::sync::OnceLock::<fake::Engine>::new());
            let (own, answered) = (engine.clone(), AtomicUsize::new(0));
            let started = fake::Engine::start(move |line| {
                if line == "GET /state" && answered.fetch_add(1, Ordering::SeqCst) == 2 {
                    let own = own.clone();
                    std::thread::spawn(move || own.get().map(fake::Engine::stop));
                }
                (200, fake::STATE.into())
            });
            write_control(&path, started.port, count.load(Ordering::SeqCst) as u32);
            let _ = engine.set(started);
            Ok(ended(0))
        });
        wait_for(&events, |event| matches!(event, Event::Down(_)));
        assert_eq!(launches.load(Ordering::SeqCst), 2);
        commands.send(Command::Restart).unwrap();
        wait_for(&events, |event| matches!(event, Event::Connected(_)));
        assert_eq!(launches.load(Ordering::SeqCst), 3);
    }

    #[test]
    fn reports_an_engine_that_cannot_start() {
        let home = Home::new("broken");
        let (commands, events) = start(&home, || Ok(ended(3)));
        wait_for(&events, |event| matches!(event, Event::Down(_)));
        commands.send(Command::Quit).unwrap();
        wait_for(&events, |event| matches!(event, Event::Stopped));

        let (_commands, events) = start(&home, || Err("파일 없음".into()));
        wait_for(
            &events,
            |event| matches!(event, Event::Down(reason) if reason == "파일 없음"),
        );
    }

    #[test]
    fn quitting_stops_the_engine() {
        let home = Home::new("quit");
        let engine = fake_engine();
        write_control(&home.0, engine.port, 1);
        let (commands, events) = start(&home, || panic!("must not start"));
        wait_for(&events, |event| matches!(event, Event::State(_)));
        commands.send(Command::Quit).unwrap();
        wait_for(&events, |event| matches!(event, Event::Stopped));
        let requests = engine.requests.lock().unwrap();
        assert!(
            requests
                .iter()
                .any(|request| request.starts_with("POST /quit"))
        );
    }

    #[test]
    fn a_mac_app_keeps_its_parts_in_resources() {
        let program = Path::new("/Applications/A.app/Contents/MacOS/A");
        let expected = if cfg!(target_os = "macos") {
            "/Applications/A.app/Contents/Resources"
        } else {
            "/Applications/A.app/Contents/MacOS"
        };
        assert_eq!(resources(program), Path::new(expected));
        assert_eq!(resources(Path::new("/opt/a/a")), Path::new("/opt/a"));
    }

    #[test]
    fn a_restart_is_allowed_again_after_a_minute() {
        let mut policy = RestartPolicy::default();
        let now = Instant::now();
        assert!(policy.allow(now));
        assert!(!policy.allow(now + Duration::from_secs(59)));
        let mut policy = RestartPolicy::default();
        assert!(policy.allow(now));
        assert!(policy.allow(now + Duration::from_secs(61)));
    }

    #[cfg(windows)]
    #[test]
    fn follows_a_process_to_its_end() {
        let mut process = Process::new("ping")
            .args(["-n", "3", "127.0.0.1"])
            .stdout(Stdio::null())
            .spawn()
            .unwrap();
        let handle = Running::open(process.id()).unwrap();
        handle.wait(Duration::ZERO);
        assert!(process.try_wait().unwrap().is_none());
        handle.wait(Duration::from_secs(10));
        assert!(process.try_wait().unwrap().is_some());
    }
}
