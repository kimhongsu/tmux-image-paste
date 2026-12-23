//! Adding or changing a server.

use gpui_kit::{
    component::{
        ActiveTheme as _, Disableable as _, Icon, IconName, StyledExt as _,
        button::ButtonVariants as _,
        h_flex,
        input::{Input, InputEvent, InputState},
        scroll::ScrollableElement as _,
        v_flex,
    },
    prelude::*,
    *,
};

use super::{
    dialogs::SshKeyHelp,
    shell::icon,
    widgets::{button, icon_button, muted, page_title, panel, status_icon},
};
use crate::{
    api::{ApiError, Check},
    app::AppModel,
    model::{
        Draft, FIRST_PORT, Fault, Field, FieldError, Phase, Server, ServerInput, guide,
        parse_target,
    },
    theme::{CONTROL, Palette, TEXT},
};

/// The user cancelled or the server is saved.
pub struct FormClosed;

pub struct ServerForm {
    model: Entity<AppModel>,
    /// The server being changed; `None` while adding.
    editing: Option<String>,
    user: Entity<InputState>,
    host: Entity<InputState>,
    ssh_port: Entity<InputState>,
    remote_port: Entity<InputState>,
    host_length: usize,
    advanced: bool,
    /// Empty required fields are only wrong once the user tries to go on.
    submitted: bool,
    /// What the engine refused, until the user changes something.
    refused: Vec<FieldError>,
    failure: Option<String>,
    saving: bool,
    test: Test,
    test_number: usize,
    ssh_key: Option<Entity<SshKeyHelp>>,
}

enum Test {
    None,
    Running,
    Done(Vec<Check>),
    Failed(String),
}

impl EventEmitter<FormClosed> for ServerForm {}

impl ServerForm {
    /// `None` when the server to change no longer exists.
    pub fn open(
        model: Entity<AppModel>,
        id: Option<String>,
        window: &mut Window,
        cx: &mut App,
    ) -> Option<Entity<Self>> {
        let server = match &id {
            Some(id) => Some(model.read(cx).server(id)?.clone()),
            None => None,
        };
        Some(cx.new(|cx| Self::new(model, server, window, cx)))
    }

    fn new(
        model: Entity<AppModel>,
        server: Option<Server>,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) -> Self {
        let mut input = |placeholder: &str, value: String| {
            let placeholder = SharedString::from(placeholder.to_string());
            cx.new(|cx| {
                InputState::new(window, cx)
                    .placeholder(placeholder)
                    .default_value(value)
            })
        };
        let port = |port: u16| {
            if port == 0 {
                String::new()
            } else {
                port.to_string()
            }
        };
        let (user, host, ssh_port, remote_port) =
            server.as_ref().map_or_else(Default::default, |server| {
                (
                    server.user.clone(),
                    server.host.clone(),
                    port(server.ssh_port),
                    port(server.remote_port),
                )
            });
        let host_length = host.chars().count();
        let advanced = server.as_ref().is_some_and(|server| server.ssh_port != 0);
        let this = Self {
            model,
            editing: server.map(|server| server.id),
            user: input("user", user),
            host: input("server.example.com", host),
            ssh_port: input("22", ssh_port),
            remote_port: input("18339", remote_port),
            host_length,
            advanced,
            submitted: false,
            refused: Vec::new(),
            failure: None,
            saving: false,
            test: Test::None,
            test_number: 0,
            ssh_key: None,
        };
        for field in [&this.user, &this.host, &this.ssh_port, &this.remote_port] {
            cx.subscribe_in(field, window, Self::on_input).detach();
        }
        if this.editing.is_none() {
            this.user.update(cx, |user, cx| user.focus(window, cx));
        }
        this
    }

    fn on_input(
        &mut self,
        field: &Entity<InputState>,
        event: &InputEvent,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) {
        match event {
            InputEvent::Change => {
                self.refused.clear();
                self.failure = None;
                // Results describe the values that were tested.
                self.clear_test();
                if *field == self.host {
                    let length = self.host.read(cx).value().chars().count();
                    // More than one new character at once is a paste.
                    let pasted = length > self.host_length + 1;
                    self.host_length = length;
                    if pasted {
                        self.split_target(window, cx);
                    }
                }
            }
            InputEvent::Blur if *field == self.host => self.split_target(window, cx),
            InputEvent::PressEnter { .. } => self.submit(window, cx),
            _ => {}
        }
        cx.notify();
    }

    /// Moves `user@` and `:22` from the host box to their own boxes.
    fn split_target(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let text = self.host.read(cx).value();
        let Ok(target) = parse_target(&text) else {
            return;
        };
        if target.host == text.as_ref() {
            return;
        }
        let set = |field: &Entity<InputState>, value: String, window: &mut Window, cx: &mut App| {
            field.update(cx, |field, cx| field.set_value(value, window, cx));
        };
        self.host_length = target.host.chars().count();
        set(&self.host, target.host, window, cx);
        if let Some(user) = target.user {
            set(&self.user, user, window, cx);
        }
        if let Some(port) = target.port {
            set(&self.ssh_port, port.to_string(), window, cx);
            self.advanced = true;
        }
    }

    fn draft(&self, cx: &App) -> Draft {
        let value = |field: &Entity<InputState>| field.read(cx).value().to_string();
        Draft {
            user: value(&self.user),
            host: value(&self.host),
            ssh_port: value(&self.ssh_port),
            remote_port: value(&self.remote_port),
        }
    }

    fn error(&self, field: Field, draft: &Draft) -> Option<String> {
        if let Some(refused) = self.refused.iter().find(|error| error.field == field) {
            return Some(refused.message.clone());
        }
        let untouched = field == Field::Host && draft.host.trim().is_empty() && !self.submitted;
        if untouched {
            return None;
        }
        let errors = draft.validate().err()?;
        errors
            .into_iter()
            .find(|error| error.field == field)
            .map(|error| error.message)
    }

    /// The valid form, or `None` after pointing at what is wrong.
    fn checked_input(
        &mut self,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) -> Option<ServerInput> {
        self.split_target(window, cx);
        self.submitted = true;
        cx.notify();
        match self.draft(cx).validate() {
            Ok(input) => Some(input),
            Err(errors) => {
                self.focus_field(errors[0].field, window, cx);
                None
            }
        }
    }

    fn focus_field(&mut self, field: Field, window: &mut Window, cx: &mut Context<Self>) {
        let input = match field {
            Field::User => &self.user,
            Field::Host => &self.host,
            Field::SshPort => &self.ssh_port,
            Field::RemotePort => &self.remote_port,
        };
        self.advanced |= matches!(field, Field::SshPort | Field::RemotePort);
        input.update(cx, |input, cx| input.focus(window, cx));
    }

    fn submit(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        if self.saving {
            return;
        }
        let Some(input) = self.checked_input(window, cx) else {
            return;
        };
        self.saving = true;
        self.failure = None;
        let editing = self.editing.clone();
        let answer = self.model.read(cx).request(move |client| {
            // Adding takes no tunnel port, so a chosen one is set before the first connection.
            Ok(match (editing, input.remote_port) {
                (Some(id), _) => (client.update_server(&id, &input).map(drop), Some(id)),
                (None, None) => (client.add_server(&input, true).map(drop), None),
                (None, Some(_)) => {
                    let id = client.add_server(&input, false)?.id;
                    let result = client
                        .update_server(&id, &input)
                        .and_then(|_| client.set_connected(&id, true));
                    (result, Some(id))
                }
            })
        });
        cx.spawn_in(window, async move |this, cx| {
            let answer = answer.await;
            let _ = this.update_in(cx, |this, window, cx| {
                this.saving = false;
                match answer {
                    Ok((Ok(()), _)) => cx.emit(FormClosed),
                    Ok((Err(error), id)) => {
                        // The server exists by now, so another try must change it.
                        this.editing = id;
                        this.refuse(error, window, cx);
                    }
                    Err(error) => this.refuse(error, window, cx),
                }
                cx.notify();
            });
        })
        .detach();
    }

    fn refuse(&mut self, error: ApiError, window: &mut Window, cx: &mut Context<Self>) {
        let draft = self.draft(cx);
        let field = match error.code() {
            "invalid_user" => Field::User,
            "invalid_host" | "duplicate" => Field::Host,
            "invalid_port" if draft.remote_port.trim().is_empty() => Field::SshPort,
            "invalid_port" => Field::RemotePort,
            _ => {
                self.failure = Some(error.to_string());
                return;
            }
        };
        self.refused = vec![FieldError::new(field, error.to_string())];
        self.focus_field(field, window, cx);
    }

    fn clear_test(&mut self) {
        self.test = Test::None;
        self.test_number += 1;
        self.ssh_key = None;
    }

    fn start_test(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let Some(input) = self.checked_input(window, cx) else {
            return;
        };
        self.clear_test();
        self.test = Test::Running;
        let number = self.test_number;
        let tested = input.clone();
        let answer = self
            .model
            .read(cx)
            .request(move |client| client.test(&input));
        cx.spawn(async move |this, cx| {
            let answer = answer.await;
            let _ = this.update(cx, |this, cx| {
                if this.test_number != number {
                    return;
                }
                this.test = match answer {
                    Ok(checks) => {
                        if checks.iter().any(|check| check.code == "auth_failed") {
                            this.ssh_key = Some(cx.new(|cx| {
                                SshKeyHelp::new(
                                    &this.model,
                                    &tested.user,
                                    &tested.host,
                                    tested.ssh_port,
                                    cx,
                                )
                            }));
                        }
                        Test::Done(checks)
                    }
                    Err(error) => Test::Failed(error.to_string()),
                };
                cx.notify();
            });
        })
        .detach();
    }

    fn field(
        &self,
        field: Field,
        draft: &Draft,
        label: &'static str,
        help: &'static str,
        cx: &App,
    ) -> Div {
        let palette = Palette::of(cx);
        let state = match field {
            Field::User => &self.user,
            Field::Host => &self.host,
            Field::SshPort => &self.ssh_port,
            Field::RemotePort => &self.remote_port,
        };
        let error = self.error(field, draft);
        v_flex()
            .min_w_0()
            .child(
                div()
                    .text_size(TEXT)
                    .line_height(px(20.))
                    .pb(px(4.))
                    .font_medium()
                    .child(label),
            )
            .child(
                Input::new(state)
                    .id(match field {
                        Field::User => "user",
                        Field::Host => "host",
                        Field::SshPort => "ssh-port",
                        Field::RemotePort => "remote-port",
                    })
                    .aria_label(label)
                    .disabled(self.saving)
                    .h(CONTROL)
                    .bg(palette.surface)
                    .when(error.is_some(), |this| this.border_color(palette.red)),
            )
            .child(match error {
                Some(error) => muted(error, cx).pt(px(4.)).text_color(palette.red),
                None => muted(help, cx).pt(px(4.)),
            })
    }

    fn test_results(&self, cx: &App) -> Option<AnyElement> {
        let palette = Palette::of(cx);
        let checks = match &self.test {
            Test::None => return None,
            Test::Failed(reason) => {
                return Some(
                    panel(cx)
                        .p(px(16.))
                        .text_color(palette.red)
                        .child(format!("연결을 테스트하지 못했습니다. {reason}"))
                        .into_any_element(),
                );
            }
            Test::Running => ["ssh", "platform", "tmux", "f12"]
                .map(|name| (name.to_string(), None))
                .to_vec(),
            Test::Done(checks) => checks
                .iter()
                .map(|check| (check.name.clone(), Some(check)))
                .collect(),
        };
        let last = checks.len().saturating_sub(1);
        let rows = checks.into_iter().enumerate().map(|(ix, (name, check))| {
            let (phase, text) = match check {
                None => (Phase::Connecting, "확인하는 중".to_string()),
                Some(check) => match check.ok {
                    Some(true) => (Phase::Connected, or(&check.message, "정상")),
                    Some(false) => (Phase::Error, problem(check)),
                    None => (
                        Phase::Off,
                        "앞 단계가 실패해 확인하지 않았습니다".to_string(),
                    ),
                },
            };
            let title = match name.as_str() {
                "ssh" => "SSH 로그인",
                "platform" => "Linux와 CPU",
                "tmux" => "tmux",
                "f12" => "F12 단축키",
                other => other,
            };
            h_flex()
                .items_start()
                .gap(px(12.))
                .px(px(16.))
                .py(px(8.))
                .when(ix != last, |this| {
                    this.border_b_1().border_color(palette.border)
                })
                .child(
                    div()
                        .pt(px(2.))
                        .child(status_icon(("check", ix), phase, px(16.), cx)),
                )
                .child(
                    div()
                        .w(px(96.))
                        .flex_none()
                        .line_height(px(20.))
                        .font_medium()
                        .child(title.to_string()),
                )
                .child(
                    div()
                        .flex_1()
                        .min_w_0()
                        .line_height(px(20.))
                        .when(phase != Phase::Error, |this| this.text_color(palette.muted))
                        .child(text),
                )
        });
        Some(panel(cx).children(rows).into_any_element())
    }
}

fn or(text: &str, fallback: &str) -> String {
    if text.is_empty() { fallback } else { text }.to_string()
}

/// The engine's own words, or the guidance for the code when it sent none.
fn problem(check: &Check) -> String {
    if check.code == "host_key_unknown" {
        return match check.detail["fingerprint"].as_str() {
            Some(fingerprint) => format!(
                "처음 연결하는 서버입니다. 추가한 뒤 아래 fingerprint를 확인하면 연결됩니다.\n{fingerprint}"
            ),
            None => or(
                &check.message,
                "처음 연결하는 서버입니다. 터미널에서 ssh로 한 번 접속해 등록하세요.",
            ),
        };
    }
    let server = Server {
        id: String::new(),
        user: String::new(),
        host: String::new(),
        ssh_port: 0,
        remote_port: FIRST_PORT,
        enabled: false,
        last_connected: None,
        phase: Phase::Error,
        error: Some(Fault {
            code: check.code.clone(),
            message: check.message.clone(),
            detail: check.detail.clone(),
        }),
    };
    let fallback = guide(&server, &[]).map_or_else(String::new, |guide| guide.summary);
    or(&check.message, &fallback)
}

impl Render for ServerForm {
    fn render(&mut self, _: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let palette = Palette::of(cx);
        let adding = self.editing.is_none();
        let ready = self.model.read(cx).is_ready();
        let testing = matches!(self.test, Test::Running);
        let draft = self.draft(cx);
        let advanced = self.advanced;

        let header = h_flex()
            .flex_none()
            .px(px(24.))
            .pb(px(16.))
            .gap(px(4.))
            .child(
                icon_button("form-back", IconName::ArrowLeft, "서버 목록으로")
                    .ml(px(-8.))
                    .on_click(cx.listener(|_, _, _, cx| cx.emit(FormClosed))),
            )
            .child(page_title(if adding {
                "서버 추가"
            } else {
                "서버 수정"
            }));

        let target = h_flex()
            .items_start()
            .child(
                self.field(
                    Field::User,
                    &draft,
                    "사용자",
                    "비우면 SSH 설정을 따릅니다",
                    cx,
                )
                .w(px(176.))
                .flex_none(),
            )
            .child(
                div()
                    .w(px(24.))
                    .justify_center()
                    .pt(px(24.))
                    .h(px(56.))
                    .flex()
                    .items_center()
                    .text_color(palette.muted)
                    .child("@"),
            )
            .child(
                self.field(
                    Field::Host,
                    &draft,
                    "서버 주소 또는 SSH alias",
                    "user@host:22를 붙여넣으면 나눠서 채웁니다",
                    cx,
                )
                .flex_1(),
            );
        let ports = h_flex()
            .items_start()
            .gap(px(24.))
            .child(
                self.field(
                    Field::SshPort,
                    &draft,
                    "SSH 포트",
                    "비우면 SSH 설정을 따릅니다",
                    cx,
                )
                .w(px(176.))
                .flex_none(),
            )
            .child(
                self.field(
                    Field::RemotePort,
                    &draft,
                    "서버의 터널 포트",
                    if adding {
                        "비우면 자동으로 정합니다"
                    } else {
                        "이미 쓰는 포트라면 다음 번호를 씁니다"
                    },
                    cx,
                )
                .flex_1(),
            );

        let body = v_flex()
            .id("form-body")
            .size_full()
            .px(px(24.))
            .pb(px(24.))
            .child(
                v_flex()
                    .w_full()
                    .max_w(px(600.))
                    .gap(px(16.))
                    .child(target)
                    .child(
                        v_flex()
                            .items_start()
                            .gap(px(8.))
                            .child(
                                button("advanced", "고급")
                                    .ghost()
                                    .ml(px(-8.))
                                    .px(px(8.))
                                    .icon(
                                        Icon::new(if advanced {
                                            IconName::ChevronDown
                                        } else {
                                            IconName::ChevronRight
                                        })
                                        .size(px(16.)),
                                    )
                                    .on_click(cx.listener(|this, _, _, cx| {
                                        this.advanced = !this.advanced;
                                        cx.notify();
                                    })),
                            )
                            .when(advanced, |this| this.child(ports.w_full())),
                    )
                    .children(self.test_results(cx))
                    .children(self.ssh_key.clone())
                    .when(adding, |this| {
                        this.child(
                            h_flex()
                                .items_start()
                                .gap(px(8.))
                                .child(
                                    div().pt(px(2.)).child(
                                        icon("shield-alert")
                                            .size(px(16.))
                                            .text_color(palette.muted),
                                    ),
                                )
                                .child(
                                    muted(
                                        "연결된 서버는 이 PC의 클립보드에 있는 이미지를 읽을 수 있습니다. 믿을 수 있는 서버만 추가하세요.",
                                        cx,
                                    )
                                    .flex_1()
                                    .min_w_0(),
                                ),
                        )
                    }),
            )
            .overflow_y_scrollbar();

        let footer = h_flex()
            .flex_none()
            .gap(px(8.))
            .px(px(24.))
            .py(px(16.))
            .border_t_1()
            .border_color(cx.theme().border)
            .child(
                button(
                    "test",
                    if testing {
                        "테스트 중"
                    } else {
                        "연결 테스트"
                    },
                )
                .loading(testing)
                .disabled(!ready || self.saving)
                .on_click(cx.listener(|this, _, window, cx| this.start_test(window, cx))),
            )
            .child(
                div()
                    .flex_1()
                    .min_w_0()
                    .text_color(palette.red)
                    .children(self.failure.clone()),
            )
            .child(
                button("cancel", "취소").on_click(cx.listener(|_, _, _, cx| cx.emit(FormClosed))),
            )
            .child(
                button(
                    "save",
                    if adding {
                        "추가 및 연결"
                    } else {
                        "저장"
                    },
                )
                .primary()
                .loading(self.saving)
                .disabled(!ready)
                .on_click(cx.listener(|this, _, window, cx| this.submit(window, cx))),
            );
        v_flex()
            .size_full()
            .child(header)
            .child(div().flex_1().min_h_0().child(body))
            .child(footer)
    }
}
