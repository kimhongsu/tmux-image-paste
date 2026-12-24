//! The window frame: navigation and overall state on the left, one page on the right.

use gpui_kit::{
    component::{
        ActiveTheme as _, Icon, IconName, Selectable as _, TitleBar, WindowExt as _,
        button::{Button, ButtonVariants as _},
        h_flex,
        notification::Notification,
        v_flex,
    },
    prelude::*,
    *,
};

use super::{
    AddServer, CONTEXT, CloseWindow, GoBack, ShowLogs, ShowServers, ShowSettings, close_window,
    dialogs,
    logs::LogsView,
    server_form::{FormClosed, ServerForm},
    servers,
    settings::SettingsView,
    widgets::{button, muted, small_button, status_icon},
};
use crate::{
    app::{AppModel, Notice},
    manual,
    model::{self, Engine, Fix, Phase, ThemeChoice},
    theme::{self, Palette, RADIUS, TEXT, TITLE},
};

const SIDEBAR: Pixels = px(184.);
const TITLE_BAR: Pixels = px(34.);

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Page {
    Servers,
    Settings,
    Logs,
}

pub struct Shell {
    pub model: Entity<AppModel>,
    page: Page,
    form: Option<(Entity<ServerForm>, Subscription)>,
    settings: Entity<SettingsView>,
    logs: Entity<LogsView>,
    theme: ThemeChoice,
    focus: FocusHandle,
    _subscriptions: Vec<Subscription>,
}

impl Shell {
    pub fn new(model: Entity<AppModel>, window: &mut Window, cx: &mut Context<Self>) -> Self {
        let choice = model
            .read(cx)
            .settings()
            .map_or(ThemeChoice::System, |settings| settings.theme);
        theme::apply(choice, window, cx);
        let settings = cx.new(|cx| SettingsView::new(model.clone(), window, cx));
        let logs = cx.new(|cx| LogsView::new(model.clone(), window, cx));
        let focus = cx.focus_handle();
        focus.focus(window, cx);
        let subscriptions = vec![
            cx.observe_in(&model, window, |this, model, window, cx| {
                let choice = model.read(cx).settings().map(|settings| settings.theme);
                if let Some(choice) = choice
                    && choice != this.theme
                {
                    this.theme = choice;
                    theme::apply(choice, window, cx);
                }
                cx.notify();
            }),
            cx.subscribe_in(&model, window, |_, _, notice: &Notice, window, cx| {
                window.push_notification(Notification::error(notice.0.clone()), cx);
            }),
            // A deleted row takes the focus with it, and the shortcuts need one inside.
            cx.on_focus_lost(window, |this, window, cx| this.focus.focus(window, cx)),
            cx.observe_window_appearance(window, |this, window, cx| {
                if this.theme == ThemeChoice::System {
                    theme::apply(this.theme, window, cx);
                }
            }),
        ];
        Self {
            model,
            page: Page::Servers,
            form: None,
            settings,
            logs,
            theme: choice,
            focus,
            _subscriptions: subscriptions,
        }
    }

    pub fn go(&mut self, page: Page, window: &mut Window, cx: &mut Context<Self>) {
        self.page = page;
        self.logs.update(cx, |logs, cx| {
            logs.set_visible(page == Page::Logs, window, cx);
        });
        self.form = None;
        self.focus.focus(window, cx);
        cx.notify();
    }

    pub fn open_form(&mut self, id: Option<String>, window: &mut Window, cx: &mut Context<Self>) {
        let Some(form) = ServerForm::open(self.model.clone(), id, window, cx) else {
            return;
        };
        let closed = cx.subscribe_in(&form, window, |this, _, _: &FormClosed, window, cx| {
            this.go(Page::Servers, window, cx);
        });
        self.go(Page::Servers, window, cx);
        self.form = Some((form, closed));
        cx.notify();
    }

    pub fn show_logs_of(&mut self, id: String, window: &mut Window, cx: &mut Context<Self>) {
        self.model
            .update(cx, |model, cx| model.open_log_tab(&id, cx));
        self.go(Page::Logs, window, cx);
    }

    pub fn show_help(&mut self, id: String, window: &mut Window, cx: &mut Context<Self>) {
        dialogs::open_help(self.model.clone(), cx.entity(), id, window, cx);
    }

    fn sidebar(&self, cx: &mut Context<Self>) -> impl IntoElement {
        let palette = Palette::of(cx);
        let model = self.model.read(cx);
        let state = model.state.as_ref();
        let phase = model::overall(state, &model.engine);
        let label = model::overall_label(state, &model.engine);
        let counts = state
            .filter(|_| model.engine == Engine::Running)
            .map(|state| state.counts)
            .unwrap_or_default();
        let lines: Vec<_> = [
            (Phase::Connected, counts.connected),
            (Phase::Connecting, counts.connecting),
            (Phase::Error, counts.error),
        ]
        .into_iter()
        .filter(|(_, count)| *count > 0)
        .map(|(phase, count)| format!("{count}대 {}", phase.label()))
        .collect();
        let summary = if lines.is_empty() {
            vec![model::summary(state, &model.engine)]
        } else {
            lines
        };
        let update = model.update.ready_version().map(str::to_string);

        v_flex()
            .w(SIDEBAR)
            .h_full()
            .flex_none()
            .bg(palette.sidebar)
            .border_r_1()
            .border_color(palette.border)
            .child(
                div()
                    .h(TITLE_BAR)
                    .flex_none()
                    .window_control_area(WindowControlArea::Drag),
            )
            .child(
                v_flex()
                    .px(px(16.))
                    .pb(px(24.))
                    .child(
                        h_flex()
                            .h(px(32.))
                            .gap(px(8.))
                            .child(status_icon("overall", phase, px(20.), cx))
                            .child(
                                div()
                                    .text_size(TITLE)
                                    .line_height(px(32.))
                                    .font_weight(FontWeight::SEMIBOLD)
                                    .child(label),
                            ),
                    )
                    .children(summary.into_iter().map(|line| muted(line, cx).pl(px(28.)))),
            )
            .child(
                v_flex()
                    .px(px(8.))
                    .gap(px(4.))
                    .child(self.nav(Page::Servers, "서버", icon("server"), cx))
                    .child(self.nav(Page::Settings, "설정", IconName::Settings, cx))
                    .child(self.nav(Page::Logs, "로그", icon("scroll-text"), cx)),
            )
            .child(div().flex_1())
            .when_some(update, |this, version| {
                this.child(
                    v_flex()
                        .mx(px(8.))
                        .p(px(12.))
                        .gap(px(8.))
                        .bg(palette.surface)
                        .border_1()
                        .border_color(palette.border)
                        .rounded(RADIUS)
                        .child(
                            div()
                                .text_size(TEXT)
                                .line_height(px(20.))
                                .child(format!("v{version} 설치 준비됨")),
                        )
                        .child(
                            small_button("install-update", "다시 시작")
                                .primary()
                                .w_full()
                                .accessibility_label("다시 시작하여 업데이트")
                                .tooltip("앱을 다시 시작하여 업데이트합니다")
                                .on_click(cx.listener(|this, _, _, cx| {
                                    this.model.update(cx, |model, cx| model.install_update(cx));
                                })),
                        ),
                )
            })
            .child(
                h_flex()
                    .pl(px(16.))
                    .pr(px(8.))
                    .py(px(12.))
                    .child(muted(concat!("v", env!("CARGO_PKG_VERSION")), cx).flex_1())
                    .child(
                        small_button("manual", "사용 설명서")
                            .ghost()
                            .font_weight(FontWeight::NORMAL)
                            .on_click(|_, _, cx| manual::open(cx)),
                    ),
            )
    }

    fn nav(
        &self,
        page: Page,
        label: &'static str,
        icon: impl Into<Icon>,
        cx: &mut Context<Self>,
    ) -> impl IntoElement {
        let palette = Palette::of(cx);
        let selected = self.page == page;
        Button::new(label)
            .ghost()
            .selected(selected)
            .w_full()
            .h(px(36.))
            .px(px(8.))
            .accessibility_label(label)
            .when(selected, |this| this.bg(palette.selected))
            .child(
                h_flex()
                    .w_full()
                    .gap(px(8.))
                    .text_size(TEXT)
                    .text_color(palette.text)
                    .font_weight(if selected {
                        FontWeight::SEMIBOLD
                    } else {
                        FontWeight::MEDIUM
                    })
                    .child(icon.into().size(px(16.)))
                    .child(label),
            )
            .on_click(cx.listener(move |this, _, window, cx| this.go(page, window, cx)))
    }

    /// Problems of this PC, on every page and apart from server errors.
    fn banners(&self, cx: &mut Context<Self>) -> Vec<AnyElement> {
        let model = self.model.read(cx);
        if let Engine::Down(reason) = &model.engine {
            let fix = button("restart-engine", "엔진 다시 시작")
                .on_click(cx.listener(|this, _, _, cx| this.model.read(cx).restart_engine()));
            return vec![banner(
                "연결을 관리하는 엔진이 멈췄습니다".into(),
                reason.clone(),
                fix,
                cx,
            )];
        }
        let Some(state) = model.state.as_ref().filter(|_| model.is_ready()) else {
            return Vec::new();
        };
        state
            .problems()
            .into_iter()
            .map(|problem| {
                let id = SharedString::from(format!("fix-{}", problem.component));
                let fix = match problem.fix {
                    Fix::Restart(name) => {
                        button(id, "다시 시작").on_click(cx.listener(move |this, _, _, cx| {
                            this.model
                                .update(cx, |model, cx| model.restart_component(name, cx));
                        }))
                    }
                    Fix::ChangePort => {
                        button(id, "포트 바꾸기").on_click(cx.listener(|this, _, window, cx| {
                            this.go(Page::Settings, window, cx);
                            this.settings
                                .update(cx, |settings, cx| settings.focus_port(window, cx));
                        }))
                    }
                    Fix::OpenAccessibility => button(id, "권한 설정 열기").on_click(|_, _, cx| {
                        cx.open_url(
                            "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
                        );
                    }),
                };
                banner(problem.title, problem.body, fix, cx)
            })
            .collect()
    }
}

/// An icon that is not among the component library's own.
pub fn icon(name: &str) -> Icon {
    Icon::empty().path(format!("icons/{name}.svg"))
}

fn banner(title: String, body: String, fix: Button, cx: &App) -> AnyElement {
    let palette = Palette::of(cx);
    h_flex()
        .items_center()
        .gap(px(12.))
        .py(px(12.))
        .px(px(16.))
        .bg(palette.red_surface)
        .border_1()
        .border_color(palette.red_border)
        .rounded(RADIUS)
        .child(
            Icon::new(IconName::TriangleAlert)
                .size(px(16.))
                .text_color(palette.red),
        )
        .child(
            v_flex()
                .flex_1()
                .min_w_0()
                .text_size(TEXT)
                .line_height(px(20.))
                .child(div().font_weight(FontWeight::SEMIBOLD).child(title))
                .child(div().child(body)),
        )
        .child(fix)
        .into_any_element()
}

impl Render for Shell {
    fn render(&mut self, _: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let palette = Palette::of(cx);
        let page = match (&self.form, self.page) {
            (Some((form, _)), Page::Servers) => form.clone().into_any_element(),
            (None, Page::Servers) => servers::render(self, cx).into_any_element(),
            (_, Page::Settings) => self.settings.clone().into_any_element(),
            (_, Page::Logs) => self.logs.clone().into_any_element(),
        };
        let banners = self.banners(cx);
        h_flex()
            .id("shell")
            .key_context(CONTEXT)
            .track_focus(&self.focus)
            .on_action(cx.listener(|this, _: &ShowServers, window, cx| {
                this.go(Page::Servers, window, cx);
            }))
            .on_action(cx.listener(|this, _: &ShowSettings, window, cx| {
                this.go(Page::Settings, window, cx);
            }))
            .on_action(cx.listener(|this, _: &ShowLogs, window, cx| {
                this.go(Page::Logs, window, cx);
            }))
            .on_action(cx.listener(|this, _: &AddServer, window, cx| {
                let model = this.model.read(cx);
                if model.is_ready() && model.servers().len() < model::MAX_SERVERS {
                    this.open_form(None, window, cx);
                }
            }))
            .on_action(cx.listener(|this, _: &GoBack, window, cx| {
                if this.form.is_some() {
                    this.go(Page::Servers, window, cx);
                }
            }))
            .on_action(|_: &CloseWindow, window, _| close_window(window))
            .size_full()
            .items_start()
            .bg(palette.window)
            .text_color(palette.text)
            .font_family(cx.theme().font_family.clone())
            .text_size(TEXT)
            .child(self.sidebar(cx))
            .child(
                v_flex()
                    .flex_1()
                    .min_w_0()
                    .h_full()
                    .child(
                        TitleBar::new()
                            .bg(palette.window)
                            .border_b_0()
                            .on_close_window(|_, window, _| close_window(window)),
                    )
                    .when(!banners.is_empty(), |this| {
                        this.child(
                            v_flex()
                                .flex_none()
                                .gap(px(8.))
                                .px(px(24.))
                                .pb(px(16.))
                                .children(banners),
                        )
                    })
                    .child(div().flex_1().min_h_0().w_full().child(page)),
            )
    }
}
