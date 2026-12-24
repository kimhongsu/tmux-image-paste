//! The server list.

use gpui_kit::{
    component::{
        Disableable as _, IconName, StyledExt as _,
        button::ButtonVariants as _,
        h_flex,
        menu::{DropdownMenu as _, PopupMenuItem},
        scroll::ScrollableElement as _,
        switch::Switch,
        v_flex,
    },
    prelude::*,
    *,
};

use super::{
    dialogs,
    shell::{Shell, icon},
    widgets::{button, heading, icon_button, muted, page_title, panel, small_button, status_icon},
};
use crate::{
    model::{Engine, GuideAction, MAX_SERVERS, Phase, Server, guide},
    theme::{Palette, TEXT, TEXT_LARGE},
};

pub fn render(shell: &mut Shell, cx: &mut Context<Shell>) -> impl IntoElement {
    let model = shell.model.read(cx);
    let servers = model.servers().to_vec();
    let ready = model.is_ready();
    let known = model.state.is_some();
    let starting = model.engine == Engine::Starting;
    let all_on = !servers.is_empty() && servers.iter().all(|server| model.is_enabled(server));
    let full = servers.len() >= MAX_SERVERS;

    let header = h_flex()
        .flex_none()
        .px(px(24.))
        .pb(px(16.))
        .gap(px(8.))
        .child(page_title("서버"))
        .when(!servers.is_empty(), |this| {
            this.child(muted(format!("{}/{MAX_SERVERS}", servers.len()), cx).pt(px(4.)))
        })
        .child(div().flex_1())
        .when(!servers.is_empty(), |this| {
            this.child(
                button(
                    "toggle-all",
                    if all_on {
                        "모두 끊기"
                    } else {
                        "모두 연결"
                    },
                )
                .disabled(!ready)
                .on_click(cx.listener(move |shell, _, _, cx| {
                    shell
                        .model
                        .update(cx, |model, cx| model.set_all_connected(!all_on, cx));
                })),
            )
            .child(
                button("add", "추가")
                    .primary()
                    .icon(IconName::Plus)
                    .disabled(!ready || full)
                    .on_click(cx.listener(|shell, _, window, cx| {
                        shell.open_form(None, window, cx);
                    })),
            )
        });

    let body = if servers.is_empty() {
        empty(known, ready, starting, cx).into_any_element()
    } else {
        let last = servers.len() - 1;
        let rows: Vec<_> = servers
            .iter()
            .enumerate()
            .map(|(ix, server)| row(shell, server, &servers, ix == last, cx))
            .collect();
        v_flex()
            .id("server-list")
            .size_full()
            .px(px(24.))
            .pb(px(24.))
            .gap(px(12.))
            .child(panel(cx).children(rows))
            .when(full, |this| {
                this.child(muted(
                    format!(
                        "{MAX_SERVERS}개를 모두 썼습니다. 새 서버를 추가하려면 하나를 삭제하세요."
                    ),
                    cx,
                ))
            })
            .overflow_y_scrollbar()
            .into_any_element()
    };
    v_flex()
        .size_full()
        .child(header)
        .child(div().flex_1().min_h_0().child(body))
}

fn empty(known: bool, ready: bool, starting: bool, cx: &mut Context<Shell>) -> impl IntoElement {
    let palette = Palette::of(cx);
    let column = v_flex()
        .size_full()
        .items_center()
        .justify_center()
        .pb(px(64.))
        .px(px(24.));
    if !known {
        return column
            .when(starting, |this| {
                this.gap(px(12.))
                    .child(status_icon("starting", Phase::Connecting, px(20.), cx))
                    .child(muted("엔진을 시작하고 있습니다", cx))
            })
            .when(!starting, |this| {
                this.child(muted("엔진이 시작되면 서버를 표시합니다", cx))
            });
    }
    column
        .child(icon("server").size(px(32.)).text_color(palette.muted))
        .child(heading("아직 저장한 서버가 없습니다").pt(px(16.)))
        .child(
            muted(
                format!(
                    "SSH key로 로그인하는 Linux 서버를 추가하면, 그 서버의 tmux에서 {}로 이미지를 붙여넣을 수 있습니다.",
                    crate::model::PASTE_KEY
                ),
                cx,
            )
            .max_w(px(360.))
            .text_center()
            .pt(px(4.))
            .pb(px(24.)),
        )
        .child(
            button("add-first", "서버 추가")
                .primary()
                .icon(IconName::Plus)
                .disabled(!ready)
                .on_click(cx.listener(|shell, _, window, cx| shell.open_form(None, window, cx))),
        )
}

fn row(
    shell: &Shell,
    server: &Server,
    servers: &[Server],
    last: bool,
    cx: &mut Context<Shell>,
) -> impl IntoElement + use<> {
    let palette = Palette::of(cx);
    let model = shell.model.read(cx);
    let ready = model.is_ready();
    let phase = model.phase(server);
    let enabled = model.is_enabled(server) && ready;
    let id = |name: &str| SharedString::from(format!("{name}-{}", server.id));
    let toggle = server.id.clone();
    let host = if server.ssh_port == 0 {
        server.host.clone()
    } else {
        format!("{}:{}", server.host, server.ssh_port)
    };

    // A server that worked before keeps trying with its last error for a while.
    let failing = matches!(phase, Phase::Error | Phase::Connecting) && server.error.is_some();
    let retrying = failing && phase == Phase::Connecting;

    let line = h_flex()
        .h(px(48.))
        .px(px(16.))
        .gap(px(12.))
        .child(status_icon(id("status"), phase, px(16.), cx))
        .child(
            div()
                .flex_1()
                .min_w_0()
                .truncate()
                .text_size(TEXT_LARGE)
                .font_medium()
                .child(host),
        )
        .child(
            div()
                .w(px(112.))
                .flex_none()
                .truncate()
                .text_color(palette.muted)
                .child(if server.user.is_empty() {
                    "SSH 설정".to_string()
                } else {
                    server.user.clone()
                }),
        )
        .child(
            div()
                .w(px(56.))
                .flex_none()
                .text_color(palette.status(phase))
                .font_medium()
                .child(phase.label()),
        )
        .child(
            Switch::new(id("switch"))
                .checked(enabled)
                .color(palette.text)
                .disabled(!ready)
                .accessibility_label(format!("{} 연결", server.host))
                .on_change(cx.listener(move |shell, on: &bool, _, cx| {
                    shell
                        .model
                        .update(cx, |model, cx| model.set_connected(&toggle, *on, cx));
                })),
        )
        .child(menu(server, ready, cx));

    v_flex()
        .w_full()
        .when(!last, |this| this.border_b_1().border_color(palette.border))
        .child(line)
        .when(failing, |this| {
            this.children(guide(server, servers).map(|guide| {
                let trust = matches!(guide.action, GuideAction::TrustHost(_));
                let (help, retry) = (server.id.clone(), server.id.clone());
                h_flex()
                    // Starts under the host name.
                    .pl(px(44.))
                    .pr(px(16.))
                    .pb(px(12.))
                    .gap(px(8.))
                    .child(
                        div()
                            .flex_1()
                            .min_w_0()
                            .text_size(TEXT)
                            .line_height(px(20.))
                            .when(retrying, |this| this.text_color(palette.muted))
                            .child(if retrying {
                                format!("다시 시도하는 중입니다. {}", guide.summary)
                            } else {
                                guide.summary
                            }),
                    )
                    .when(!trust && !retrying, |this| {
                        this.child(small_button(id("retry"), "다시 연결").ghost().on_click(
                            cx.listener(move |shell, _, _, cx| {
                                shell.model.update(cx, |model, cx| {
                                    model.set_connected(&retry, true, cx);
                                });
                            }),
                        ))
                    })
                    .child(
                        small_button(
                            id("help"),
                            if trust {
                                "fingerprint 확인"
                            } else {
                                "해결 방법"
                            },
                        )
                        .on_click(cx.listener(
                            move |shell, _, window, cx| {
                                shell.show_help(help.clone(), window, cx);
                            },
                        )),
                    )
            }))
        })
}

fn menu(server: &Server, ready: bool, cx: &mut Context<Shell>) -> impl IntoElement + use<> {
    let shell = cx.entity();
    let id = server.id.clone();
    icon_button(
        SharedString::from(format!("menu-{id}")),
        IconName::Ellipsis,
        "더 보기",
    )
    // Pulls the glyph, not its hit area, onto the panel's padding.
    .mr(px(-8.))
    .dropdown_menu_with_anchor(Anchor::TopRight, move |menu, _, _| {
        let action = |run: fn(&mut Shell, String, &mut Window, &mut Context<Shell>)| {
            let (shell, id) = (shell.clone(), id.clone());
            move |_: &ClickEvent, window: &mut Window, cx: &mut App| {
                shell.update(cx, |shell, cx| run(shell, id.clone(), window, cx));
            }
        };
        menu.min_w(px(128.))
            .item(PopupMenuItem::new("수정").disabled(!ready).on_click(action(
                |shell, id, window, cx| {
                    shell.open_form(Some(id), window, cx);
                },
            )))
            .item(PopupMenuItem::new("로그 보기").on_click(action(Shell::show_logs_of)))
            .separator()
            .item(
                PopupMenuItem::new("삭제")
                    .disabled(!ready)
                    .danger()
                    .on_click(action(|shell, id, window, cx| {
                        dialogs::open_delete(shell.model.clone(), id, window, cx);
                    })),
            )
    })
}
