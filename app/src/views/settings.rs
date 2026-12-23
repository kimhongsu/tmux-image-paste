//! App settings. The engine owns the values; this page shows and changes them.

use gpui_kit::{
    component::{
        Disableable as _, Selectable as _, StyledExt as _,
        button::ButtonVariants as _,
        h_flex,
        input::{Input, InputEvent, InputState},
        scroll::ScrollableElement as _,
        switch::Switch,
        v_flex,
    },
    prelude::*,
    *,
};
use serde_json::json;

use super::widgets::{button, heading, muted, page_title, panel, small_button};
use crate::{
    app::AppModel,
    model::{Field, ThemeChoice, parse_port},
    theme::{CONTROL, Palette, RADIUS, TEXT},
    update::Update,
};

pub struct SettingsView {
    model: Entity<AppModel>,
    port: Entity<InputState>,
    /// The stored port that the box was last filled with.
    shown_port: Option<u16>,
    _subscriptions: [Subscription; 2],
}

impl SettingsView {
    pub fn new(model: Entity<AppModel>, window: &mut Window, cx: &mut Context<Self>) -> Self {
        let port = cx.new(|cx| InputState::new(window, cx));
        let subscriptions = [
            cx.observe_in(&model, window, |this, _, window, cx| {
                this.fill_port(window, cx);
                cx.notify();
            }),
            cx.subscribe_in(&port, window, |this, _, event, _, cx| {
                if matches!(event, InputEvent::PressEnter { .. }) {
                    this.save_port(cx);
                }
                cx.notify();
            }),
        ];
        let mut this = Self {
            model,
            port,
            shown_port: None,
            _subscriptions: subscriptions,
        };
        this.fill_port(window, cx);
        this
    }

    fn stored_port(&self, cx: &App) -> Option<u16> {
        self.model
            .read(cx)
            .settings()
            .map(|settings| settings.local_port)
    }

    /// Follows the engine, but never overwrites what the user is typing for an old value.
    fn fill_port(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let stored = self.stored_port(cx);
        if let Some(port) = stored
            && stored != self.shown_port
        {
            self.shown_port = stored;
            self.port.update(cx, |input, cx| {
                input.set_value(port.to_string(), window, cx)
            });
        }
    }

    pub fn focus_port(&self, window: &mut Window, cx: &mut Context<Self>) {
        self.port.update(cx, |port, cx| {
            port.focus(window, cx);
            port.select_all(window, cx);
        });
    }

    fn typed_port(&self, cx: &App) -> Result<u16, String> {
        parse_port(&self.port.read(cx).value(), 1024, Field::RemotePort)
            .map_err(|error| error.message)
    }

    fn save_port(&self, cx: &mut Context<Self>) {
        if let Ok(port) = self.typed_port(cx)
            && self.stored_port(cx) != Some(port)
        {
            self.change(json!({ "local_port": port }), cx);
        }
    }

    fn change(&self, changes: serde_json::Value, cx: &mut Context<Self>) {
        self.model
            .update(cx, |model, cx| model.change_settings(changes, cx));
    }

    fn switch(
        &self,
        key: &'static str,
        label: &'static str,
        on: bool,
        ready: bool,
        cx: &mut Context<Self>,
    ) -> Switch {
        Switch::new(key)
            .checked(on)
            .color(Palette::of(cx).text)
            .disabled(!ready)
            .accessibility_label(label)
            .on_change(cx.listener(move |this, on: &bool, _, cx| {
                this.change(json!({ (key): on }), cx);
            }))
    }
}

fn section(title: &'static str, rows: Vec<Div>, cx: &App) -> Div {
    let palette = Palette::of(cx);
    let last = rows.len() - 1;
    v_flex()
        .w_full()
        .gap(px(8.))
        .child(heading(title))
        .child(
            panel(cx).children(rows.into_iter().enumerate().map(|(ix, row)| {
                row.when(ix != last, |row| {
                    row.border_b_1().border_color(palette.border)
                })
            })),
        )
}

fn row(
    label: impl Into<SharedString>,
    help: impl Into<SharedString>,
    control: impl IntoElement,
    cx: &App,
) -> Div {
    described_row(label, muted(help, cx), control)
}

fn described_row(label: impl Into<SharedString>, help: Div, control: impl IntoElement) -> Div {
    h_flex()
        .min_h(px(56.))
        .px(px(16.))
        .py(px(8.))
        .gap(px(24.))
        .child(
            v_flex()
                .flex_1()
                .min_w_0()
                .child(
                    div()
                        .text_size(TEXT)
                        .line_height(px(20.))
                        .font_medium()
                        .child(label.into()),
                )
                .child(help),
        )
        .child(div().flex_none().child(control))
}

impl Render for SettingsView {
    fn render(&mut self, _: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let palette = Palette::of(cx);
        let model = self.model.read(cx);
        let ready = model.is_ready();
        let update = model.update.clone();
        let header = page_title("설정").px(px(24.)).pb(px(16.)).flex_none();
        let Some(settings) = model.settings().cloned() else {
            return v_flex()
                .size_full()
                .child(header)
                .child(muted("엔진이 시작되면 설정을 표시합니다", cx).px(px(24.)));
        };

        let theme = h_flex()
            .p(px(4.))
            .gap(px(4.))
            .bg(palette.window)
            .border_1()
            .border_color(palette.border)
            .rounded(RADIUS)
            .children(ThemeChoice::ALL.map(|choice| {
                let on = settings.theme == choice;
                small_button(choice.key(), choice.label())
                    .ghost()
                    .selected(on)
                    .rounded(px(4.))
                    .px(px(12.))
                    .when(on, |this| this.bg(palette.selected))
                    .disabled(!ready)
                    .on_click(cx.listener(move |this, _, _, cx| {
                        this.change(json!({ "theme": choice.key() }), cx);
                    }))
            }));

        let port = self.typed_port(cx);
        let changed = port.as_ref().ok() != Some(&settings.local_port);
        let port_row = described_row(
            "PC의 터널 포트",
            match &port {
                Err(error) => muted(error.clone(), cx).text_color(palette.red),
                Ok(_) => muted("바꾸면 모든 서버에 다시 연결합니다.", cx),
            },
            h_flex()
                .gap(px(8.))
                .child(
                    Input::new(&self.port)
                        .id("local-port")
                        .aria_label("PC의 터널 포트")
                        .w(px(88.))
                        .h(CONTROL)
                        .bg(palette.window)
                        .when(port.is_err(), |this| this.border_color(palette.red)),
                )
                .child(
                    button("save-port", "적용")
                        .disabled(!ready || port.is_err() || !changed)
                        .on_click(cx.listener(|this, _, _, cx| this.save_port(cx))),
                ),
        );

        let disabled = update == Update::Disabled;
        let check = match &update {
            Update::Ready { .. } => button("install", "다시 시작하여 업데이트")
                .primary()
                .on_click(cx.listener(|this, _, _, cx| {
                    this.model.update(cx, |model, cx| model.install_update(cx));
                })),
            _ => button("check", "지금 확인")
                .loading(matches!(update, Update::Checking | Update::Installing))
                .disabled(disabled)
                .on_click(cx.listener(|this, _, _, cx| {
                    this.model
                        .update(cx, |model, cx| model.check_for_update(cx));
                })),
        };
        let notes = match &update {
            Update::Ready { notes_url, .. } => Some(notes_url.clone()),
            _ => None,
        };

        let sections = v_flex()
            .id("settings-body")
            .size_full()
            .px(px(24.))
            .pb(px(24.))
            .child(
                v_flex()
                    .w_full()
                    .gap(px(24.))
                    .child(section(
                        "시작",
                        vec![
                            row(
                                "컴퓨터를 켤 때 시작",
                                "창을 열지 않고 tray에서 시작합니다.",
                                self.switch(
                                    "autostart",
                                    "컴퓨터를 켤 때 시작",
                                    settings.autostart,
                                    ready,
                                    cx,
                                ),
                                cx,
                            ),
                            row(
                                "자동으로 연결",
                                "앱을 시작하면 마지막에 켜져 있던 서버에 연결합니다.",
                                self.switch(
                                    "autoconnect",
                                    "자동으로 연결",
                                    settings.autoconnect,
                                    ready,
                                    cx,
                                ),
                                cx,
                            ),
                        ],
                        cx,
                    ))
                    .child(section(
                        "화면",
                        vec![described_row("테마", div(), theme)],
                        cx,
                    ))
                    .child(section(
                        "업데이트",
                        vec![
                            row(
                                "자동으로 확인하고 받기",
                                "설치는 직접 누를 때만 합니다.",
                                self.switch(
                                    "update_check",
                                    "자동으로 확인하고 받기",
                                    settings.update_check && !disabled,
                                    ready && !disabled,
                                    cx,
                                ),
                                cx,
                            ),
                            row(
                                concat!("현재 버전 v", env!("CARGO_PKG_VERSION")),
                                update.text(),
                                h_flex()
                                    .gap(px(8.))
                                    .when_some(notes, |this, url| {
                                        this.child(
                                            button("notes", "변경 내용")
                                                .ghost()
                                                .on_click(move |_, _, cx| cx.open_url(&url)),
                                        )
                                    })
                                    .child(check),
                                cx,
                            ),
                        ],
                        cx,
                    ))
                    .child(section("고급", vec![port_row], cx)),
            )
            .overflow_y_scrollbar();
        v_flex()
            .size_full()
            .child(header)
            .child(div().flex_1().min_h_0().child(sections))
    }
}
