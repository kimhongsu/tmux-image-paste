//! Dialogs about one server: how to fix it, whether to trust it, and removing it.

use gpui_kit::{
    component::{
        Disableable as _, WindowExt as _, button::ButtonVariants as _, checkbox::Checkbox, h_flex,
        v_flex,
    },
    prelude::*,
    *,
};

use super::{
    shell::Shell,
    widgets::{CodeBlock, button, heading, muted, status_icon},
};
use crate::{
    api::{ApiError, Deleted, SshKey},
    app::{AppModel, Notice},
    model::{GuideAction, Phase, guide},
    theme::{Palette, TEXT},
};

const WIDTH: Pixels = px(520.);

fn title(title: String, subtitle: String, cx: &App) -> Div {
    v_flex()
        // Keeps long titles clear of the close button.
        .pr(px(24.))
        .child(heading(title))
        .child(muted(subtitle, cx).font_weight(FontWeight::NORMAL))
        .pb(px(8.))
}

fn paragraph(text: impl Into<SharedString>) -> Div {
    div()
        .text_size(TEXT)
        .line_height(px(20.))
        .child(text.into())
}

/// The commands that let this PC log in with an SSH key.
pub struct SshKeyHelp {
    key: Option<Result<SshKey, ApiError>>,
    target: String,
}

impl SshKeyHelp {
    pub fn new(
        model: &Entity<AppModel>,
        user: &str,
        host: &str,
        ssh_port: u16,
        cx: &mut Context<Self>,
    ) -> Self {
        let answer = model.read(cx).request(|client| client.ssh_key());
        cx.spawn(async move |this, cx| {
            let answer = answer.await;
            let _ = this.update(cx, |this, cx| {
                this.key = Some(answer);
                cx.notify();
            });
        })
        .detach();
        Self {
            key: None,
            target: ssh_target(user, host, ssh_port),
        }
    }
}

/// What replaces `{target}` in an ssh command. ssh reads options before the destination.
fn ssh_target(user: &str, host: &str, ssh_port: u16) -> String {
    let target = crate::model::target(user, host);
    if ssh_port == 0 {
        target
    } else {
        format!("-p {ssh_port} {target}")
    }
}

impl Render for SshKeyHelp {
    fn render(&mut self, _: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let column = v_flex().w_full().gap(px(8.));
        let key = match &self.key {
            None => return column.child(muted("SSH key를 확인하고 있습니다", cx)),
            Some(Err(error)) => return column.child(paragraph(error.to_string())),
            Some(Ok(key)) => key,
        };
        let register = key.register_command.replace("{target}", &self.target);
        let shell = if cfg!(windows) {
            "PowerShell"
        } else {
            "터미널"
        };
        column
            .when(!key.exists, |this| {
                this.child(paragraph(format!(
                    "1. 이 PC에 SSH key가 없습니다. {shell}에서 key를 만드세요."
                )))
                .child(CodeBlock::new("create-key", key.create_command.clone()))
            })
            .child(
                paragraph(if key.exists {
                    format!("{shell}에서 아래 명령을 실행하세요. 서버 비밀번호를 한 번 묻습니다.")
                } else {
                    "2. 만든 key를 서버에 등록하세요. 서버 비밀번호를 한 번 묻습니다.".into()
                })
                .when(!key.exists, |this| this.pt(px(8.))),
            )
            .child(CodeBlock::new("register-key", register))
    }
}

struct Help {
    model: Entity<AppModel>,
    shell: Entity<Shell>,
    id: String,
    ssh_key: Option<Entity<SshKeyHelp>>,
}

pub fn open_help(
    model: Entity<AppModel>,
    shell: Entity<Shell>,
    id: String,
    window: &mut Window,
    cx: &mut App,
) {
    let state = model.read(cx);
    let Some(server) = state.server(&id).cloned() else {
        return;
    };
    let Some(first) = guide(&server, state.servers()) else {
        return;
    };
    let target = server.target();
    let ssh_key = (first.action == GuideAction::SshKey).then(|| {
        cx.new(|cx| SshKeyHelp::new(&model, &server.user, &server.host, server.ssh_port, cx))
    });
    let help = cx.new(|cx| {
        cx.observe(&model, |_, _, cx| cx.notify()).detach();
        Help {
            model,
            shell,
            id,
            ssh_key,
        }
    });
    window.open_dialog(cx, move |dialog, _, cx| {
        dialog
            .w(WIDTH)
            .p(px(24.))
            .title(title(first.summary.clone(), target.clone(), cx))
            .child(help.clone())
    });
}

impl Render for Help {
    fn render(&mut self, _: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let model = self.model.read(cx);
        let ready = model.is_ready();
        let guide = model
            .server(&self.id)
            .and_then(|server| guide(server, model.servers()));
        let actions = h_flex()
            .w_full()
            .pt(px(8.))
            .gap(px(8.))
            .child(
                button("help-logs", "로그 보기")
                    .ghost()
                    .ml(px(-12.))
                    .on_click(cx.listener(|this, _, window, cx| {
                        window.close_dialog(cx);
                        let id = this.id.clone();
                        this.shell
                            .update(cx, |shell, cx| shell.show_logs_of(id, window, cx));
                    })),
            )
            .child(div().flex_1())
            .child(button("help-close", "닫기").on_click(|_, window, cx| window.close_dialog(cx)));
        let column = v_flex().w_full().gap(px(8.));
        let Some(guide) = guide else {
            // A background retry solved it while the dialog was open.
            return column
                .child(paragraph("지금은 이 서버에 오류가 없습니다."))
                .child(actions);
        };
        let action = guide.action.clone();
        let trust = matches!(action, GuideAction::TrustHost(_));
        column
            .children(guide.steps.into_iter().map(paragraph))
            .children(
                guide
                    .code_block
                    .map(|text| CodeBlock::new("guide-code", text)),
            )
            .when_some(
                match &action {
                    GuideAction::TrustHost(fingerprint) => Some(fingerprint.clone()),
                    _ => None,
                },
                |this, fingerprint| {
                    this.child(CodeBlock::new("fingerprint", fingerprint))
                        .child(muted(
                            "서버에서 ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub 명령으로 비교할 수 있습니다. key 종류가 다르면 파일 이름의 ed25519를 바꾸세요.",
                            cx,
                        ))
                },
            )
            .children(self.ssh_key.clone())
            .child(
                actions.child(
                    button(
                        "help-connect",
                        if trust {
                            "등록하고 연결"
                        } else {
                            "다시 연결"
                        },
                    )
                    .primary()
                    .disabled(!ready)
                    .on_click(cx.listener(move |this, _, window, cx| {
                        let id = this.id.clone();
                        this.model.update(cx, |model, cx| match &action {
                            GuideAction::TrustHost(fingerprint) => {
                                model.trust_host(id, fingerprint.clone(), cx);
                            }
                            _ => model.set_connected(&id, true, cx),
                        });
                        window.close_dialog(cx);
                    })),
                ),
            )
    }
}

struct Delete {
    model: Entity<AppModel>,
    id: String,
    cleanup: bool,
    busy: bool,
    result: Option<Result<Deleted, ApiError>>,
}

pub fn open_delete(model: Entity<AppModel>, id: String, window: &mut Window, cx: &mut App) {
    let Some(server) = model.read(cx).server(&id) else {
        return;
    };
    let target = server.target();
    let view = cx.new(|_| Delete {
        model,
        id,
        cleanup: true,
        busy: false,
        result: None,
    });
    window.open_dialog(cx, move |dialog, _, cx| {
        dialog
            .w(WIDTH)
            .p(px(24.))
            .title(title(view.read(cx).title().into(), target.clone(), cx))
            .child(view.clone())
    });
}

impl Delete {
    fn title(&self) -> &'static str {
        match self.result {
            Some(Ok(_)) => "서버를 삭제했습니다",
            _ if self.busy => "서버를 삭제하고 있습니다",
            _ => "서버를 삭제할까요?",
        }
    }

    fn run(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        self.busy = true;
        self.result = None;
        let (id, cleanup) = (self.id.clone(), self.cleanup);
        let model = self.model.downgrade();
        let answer = self
            .model
            .read(cx)
            .request(move |client| client.delete_server(&id, cleanup));
        cx.spawn_in(window, async move |this, cx| {
            let answer = answer.await;
            let failure = match &answer {
                Ok(done) if done.cleaned || !cleanup => None,
                Ok(done) => Some(done.message.clone()),
                Err(error) => Some(error.to_string()),
            };
            let shown = this.update_in(cx, |this, window, cx| {
                this.busy = false;
                if failure.is_none() {
                    window.close_dialog(cx);
                } else {
                    this.result = Some(answer);
                }
                cx.notify();
            });
            // The user did not wait for the server, but still has to hear about leftovers.
            if let (Err(_), Some(failure)) = (shown, failure) {
                let _ = model.update(cx, |_, cx| cx.emit(Notice(failure)));
            }
        })
        .detach();
        cx.notify();
    }
}

impl Render for Delete {
    fn render(&mut self, _: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        let column = v_flex().w_full().gap(px(8.));
        let close =
            |label| button("delete-close", label).on_click(|_, window, cx| window.close_dialog(cx));
        let buttons = h_flex().w_full().pt(px(8.)).gap(px(8.)).justify_end();
        if self.busy && self.cleanup {
            return column
                .child(paragraph(
                    "서버에 설치한 파일과 tmux 설정을 제거하고 있습니다. 1분 넘게 걸릴 수 있으며, 창을 닫아도 계속합니다.",
                ))
                .child(
                    buttons
                        .items_center()
                        .child(status_icon("cleaning", Phase::Connecting, px(16.), cx))
                        .child(muted("제거하는 중", cx).flex_1())
                        .child(close("닫기")),
                );
        }
        if let Some(Ok(done)) = &self.result {
            return column
                .child(paragraph(done.message.clone()))
                .child(buttons.child(close("닫기")));
        }
        column
            .child(paragraph(
                "연결을 끊고 목록에서 삭제합니다. 받은 이미지 파일은 서버에 그대로 남습니다.",
            ))
            .child(
                Checkbox::new("cleanup")
                    .label("서버에 설치한 파일과 tmux 설정도 제거")
                    .checked(self.cleanup)
                    .disabled(self.busy)
                    .py(px(4.))
                    .on_change(cx.listener(|this, on: &bool, _, cx| {
                        this.cleanup = *on;
                        cx.notify();
                    })),
            )
            .when_some(
                self.result
                    .as_ref()
                    .and_then(|result| result.as_ref().err()),
                |this, error| {
                    this.child(paragraph(error.to_string()).text_color(Palette::of(cx).red))
                },
            )
            .child(
                buttons.child(close("취소")).child(
                    button("delete-confirm", "삭제")
                        .danger()
                        .loading(self.busy)
                        .on_click(cx.listener(|this, _, window, cx| this.run(window, cx))),
                ),
            )
    }
}

#[cfg(test)]
mod tests {
    use super::ssh_target;

    #[test]
    fn the_register_command_uses_the_ssh_port() {
        assert_eq!(ssh_target("kim", "nas", 0), "kim@nas");
        assert_eq!(ssh_target("", "nas", 2222), "-p 2222 nas");
    }
}
