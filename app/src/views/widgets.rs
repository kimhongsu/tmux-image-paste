//! Small building blocks that keep spacing and type the same on every page.

use std::time::Duration;

use gpui_kit::{
    component::{
        ActiveTheme as _, Icon, IconName,
        button::{Button, ButtonVariants as _},
        h_flex, v_flex,
    },
    prelude::*,
    *,
};

use crate::{
    model::Phase,
    theme::{CONTROL, Palette, RADIUS, TEXT, TEXT_LARGE, TITLE},
};

/// The shape for a state. Only "connecting" moves.
pub fn status_icon(id: impl Into<ElementId>, phase: Phase, size: Pixels, cx: &App) -> AnyElement {
    let icon = svg()
        .path(phase.icon())
        .size(size)
        .flex_none()
        .text_color(Palette::of(cx).status(phase));
    if phase != Phase::Connecting || cx.reduce_motion() {
        return icon.into_any_element();
    }
    icon.with_animation(
        id,
        Animation::new(Duration::from_millis(1200)).repeat(),
        |icon, delta| icon.with_transformation(Transformation::rotate(percentage(delta))),
    )
    .into_any_element()
}

pub fn button(id: impl Into<ElementId>, label: impl Into<SharedString>) -> Button {
    Button::new(id)
        .label(label)
        .h(CONTROL)
        .px(px(12.))
        .font_weight(FontWeight::MEDIUM)
}

/// For actions inside a row or next to a message.
pub fn small_button(id: impl Into<ElementId>, label: impl Into<SharedString>) -> Button {
    button(id, label).h(px(28.)).px(px(8.))
}

pub fn icon_button(id: impl Into<ElementId>, icon: impl Into<Icon>, label: &'static str) -> Button {
    Button::new(id)
        .ghost()
        .icon(icon.into().size(px(16.)))
        .size(CONTROL)
        .tooltip(label)
        .accessibility_label(label)
}

pub fn page_title(text: impl Into<SharedString>) -> Div {
    div()
        .text_size(TITLE)
        .line_height(px(32.))
        .font_weight(FontWeight::SEMIBOLD)
        .child(text.into())
}

/// The bordered surface behind a list of rows. Rows bring their own padding.
pub fn panel(cx: &App) -> Div {
    let palette = Palette::of(cx);
    v_flex()
        .w_full()
        .flex_none()
        .bg(palette.surface)
        .border_1()
        .border_color(palette.border)
        .rounded(RADIUS)
        .overflow_hidden()
}

pub fn muted(text: impl Into<SharedString>, cx: &App) -> Div {
    div()
        .text_size(TEXT)
        .line_height(px(20.))
        .text_color(Palette::of(cx).muted)
        .child(text.into())
}

pub fn heading(text: impl Into<SharedString>) -> Div {
    div()
        .text_size(TEXT_LARGE)
        .line_height(px(24.))
        .font_weight(FontWeight::SEMIBOLD)
        .child(text.into())
}

/// A value to read or run, with a copy button that confirms.
#[derive(IntoElement)]
pub struct CodeBlock {
    id: SharedString,
    text: SharedString,
}

impl CodeBlock {
    pub fn new(id: impl Into<SharedString>, text: impl Into<SharedString>) -> Self {
        Self {
            id: id.into(),
            text: text.into(),
        }
    }
}

impl RenderOnce for CodeBlock {
    fn render(self, window: &mut Window, cx: &mut App) -> impl IntoElement {
        let palette = Palette::of(cx);
        let copied = window.use_keyed_state(self.id.clone(), cx, |_, _| false);
        let text = self.text.clone();
        h_flex()
            .w_full()
            .min_w_0()
            .items_start()
            .gap(px(8.))
            .p(px(8.))
            .pl(px(12.))
            .bg(palette.hover)
            .border_1()
            .border_color(palette.border)
            .rounded(RADIUS)
            .child(
                div()
                    .flex_1()
                    .min_w_0()
                    .py(px(4.))
                    .font_family(cx.theme().mono_font_family.clone())
                    .text_size(TEXT)
                    .line_height(px(20.))
                    .child(self.text),
            )
            .child({
                let done = *copied.read(cx);
                small_button(
                    SharedString::from(format!("{}-copy", self.id)),
                    if done { "복사됨" } else { "복사" },
                )
                .icon(
                    Icon::new(if done {
                        IconName::Check
                    } else {
                        IconName::Copy
                    })
                    .size(px(14.)),
                )
                .on_click(move |_, _, cx| {
                    copy_text(text.to_string(), cx);
                    copied.update(cx, |copied, cx| {
                        *copied = true;
                        cx.notify();
                        cx.spawn(async move |copied, cx| {
                            cx.background_executor().timer(Duration::from_secs(2)).await;
                            let _ = copied.update(cx, |copied, cx| {
                                *copied = false;
                                cx.notify();
                            });
                        })
                        .detach();
                    });
                })
            })
    }
}

/// UI checks run on a PC in use, so they write a file instead of the clipboard.
pub fn copy_text(text: String, cx: &App) {
    #[cfg(feature = "driver")]
    {
        let _ = cx;
        let _ = std::fs::write(crate::engine::home().join("copied.txt"), text);
    }
    #[cfg(not(feature = "driver"))]
    cx.write_to_clipboard(ClipboardItem::new_string(text));
}
