//! The log as real text: select, copy, filter, and follow the newest line.

use std::collections::{HashMap, VecDeque};

use gpui_kit::{
    component::{
        ActiveTheme as _, Disableable as _, Icon, IconName, h_flex,
        input::{Editor, EditorState, TextDecoration, TextDecorationCollection},
        tab::{Tab, TabBar},
        tooltip::Tooltip,
        v_flex,
    },
    prelude::*,
    *,
};
use jiff::tz::TimeZone;

use super::{
    shell::icon,
    widgets::{button, copy_text, icon_button, muted, page_title, small_button, status_icon},
};
use crate::{
    app::AppModel,
    engine,
    model::{ALL_LOGS, Level, LogLine, log_tab_names},
    theme::{Palette, RADIUS, TEXT},
};

/// The text of one tab. It keeps its own scroll position, selection and following.
struct LogPane {
    model: Entity<AppModel>,
    editor: Entity<EditorState>,
    colors: TextDecorationCollection,
    /// A server id or [`ALL_LOGS`].
    tab: String,
    /// Position in the buffer up to which lines are shown.
    shown: u64,
    /// Position and byte length of each shown line, to cut the oldest from the text.
    lines: VecDeque<(u64, usize)>,
    /// Server names and theme that the shown text was made with.
    made_with: (Vec<(String, String)>, bool),
    zone: TimeZone,
    /// The view stays at the newest line until the user scrolls up.
    follow: bool,
    settling: Option<Settling>,
    position: f64,
    window_size: Size<Pixels>,
    _scrolled: Subscription,
}

#[derive(Default)]
struct Settling {
    frames: u32,
    /// Frames without a change of the height.
    still: u32,
    height: f64,
}

impl LogPane {
    fn new(
        model: Entity<AppModel>,
        tab: String,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) -> Self {
        let editor = cx.new(|cx| {
            EditorState::new(window, cx)
                .line_number(false)
                .folding(false)
                .indent_guides(false)
                .soft_wrap(true)
                .scroll_beyond_last_line(Some(0))
        });
        let colors = editor.update(cx, |editor, cx| {
            editor.create_decorations_collection(Vec::new(), cx)
        });
        let scrolled = cx.observe(&editor, |this, _, cx| this.on_scroll(cx));
        Self {
            model,
            editor,
            colors,
            tab,
            shown: 0,
            lines: VecDeque::new(),
            made_with: (Vec::new(), false),
            zone: TimeZone::system(),
            follow: true,
            settling: None,
            position: 0.,
            window_size: Size::default(),
            _scrolled: scrolled,
        }
    }

    fn names(&self, cx: &App) -> Vec<(String, String)> {
        let servers = self.model.read(cx).servers();
        if self.tab != ALL_LOGS {
            return vec![(self.tab.clone(), String::new())];
        }
        let ids = servers.iter().map(|server| server.id.clone());
        ids.zip(log_tab_names(servers)).collect()
    }

    fn rebuild(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        self.shown = 0;
        self.lines.clear();
        self.colors.clear(cx);
        self.editor
            .update(cx, |editor, cx| editor.set_value("", window, cx));
        self.follow = true;
        self.append(window, cx);
        cx.notify();
    }

    /// Shows what arrived since the last call.
    fn sync(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let made_with = (self.names(cx), cx.theme().is_dark());
        if made_with != self.made_with {
            self.made_with = made_with;
            self.rebuild(window, cx);
        } else if self.shown < self.model.read(cx).logs.end() {
            self.append(window, cx);
        }
    }

    fn append(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let palette = Palette::of(cx);
        let names = &self.made_with.0;
        let name = |id: &str| {
            names
                .iter()
                .find(|(known, _)| known == id)
                .map(|(_, name)| name.clone())
        };
        let logs = &self.model.read(cx).logs;
        let dropped = logs.dropped();

        let mut cut = 0;
        while let Some((position, length)) = self.lines.front()
            && *position < dropped
        {
            cut += length + 1;
            self.lines.pop_front();
        }
        let length = self.editor.read(cx).text().len();
        // The newest line has no line break after it.
        let cut = cut.min(length);
        let start = length - cut;
        let mut text = String::new();
        let mut colors = Vec::new();
        for (position, line) in (self.shown.max(dropped)..).zip(logs.since(self.shown)) {
            if self.tab != ALL_LOGS && line.server != self.tab {
                continue;
            }
            if start + text.len() > 0 {
                text.push('\n');
            }
            let begin = text.len();
            text.push_str(&line.format(&name, &self.zone));
            self.lines.push_back((position, text.len() - begin));
            if let Some(range) = level_range(line, &text[begin..]) {
                let color = if line.level == Level::Error {
                    palette.red
                } else {
                    palette.amber
                };
                colors.push(TextDecoration::new(
                    start + begin + range.start..start + begin + range.end,
                    HighlightStyle {
                        color: Some(color),
                        font_weight: Some(FontWeight::SEMIBOLD),
                        ..Default::default()
                    },
                ));
            }
        }
        self.shown = logs.end();
        if cut == 0 && text.is_empty() {
            return;
        }

        let follow = self.follow;
        self.editor.update(cx, |editor, cx| {
            // Editing moves the caret and the view, so put both back afterwards.
            let selection = editor.selected_range();
            let reversed = editor.is_selection_reversed();
            let mut scroll = editor.scroll_y_f64();
            if cut > 0 {
                let rows = editor.display_map().wrap_row_count();
                editor.set_selected_range(0..cut, cx);
                editor.replace("", window, cx);
                let removed = rows.saturating_sub(editor.display_map().wrap_row_count());
                let row = editor.line_height().map_or(0., |height| height.as_f32());
                scroll = (scroll + removed as f64 * f64::from(row)).min(0.);
            }
            if !text.is_empty() {
                let end = editor.text().len();
                editor.set_selected_range(end..end, cx);
                editor.insert(text, window, cx);
            }
            editor.set_selected_range_with_direction(
                selection.start.saturating_sub(cut)..selection.end.saturating_sub(cut),
                reversed,
                cx,
            );
            editor.set_scroll_y_f64(if follow { f64::MIN / 4. } else { scroll }, cx);
        });
        self.colors.append(colors, cx);
        if follow {
            self.settle(window, cx);
        }
        cx.notify();
    }

    /// Holds the view at the end while long lines are wrapped, which takes many frames for a
    /// full log and moves the end, or the view, without a notice.
    fn settle(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let running = self.settling.is_some();
        self.settling = Some(Settling::default());
        if !running {
            self.settle_frame(window, cx);
        }
    }

    fn settle_frame(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let height = self.editor.read(cx).content_height_f64();
        let Some(settling) = &mut self.settling else {
            return;
        };
        settling.frames += 1;
        settling.still = if settling.height == height {
            settling.still + 1
        } else {
            0
        };
        settling.height = height;
        if settling.still > SETTLE_FRAMES {
            self.settling = None;
            return;
        }
        self.scroll_to_end(cx);
        // Without a change there would be no next frame.
        cx.notify();
        cx.on_next_frame(window, |this, window, cx| this.settle_frame(window, cx));
    }

    fn on_scroll(&mut self, cx: &mut Context<Self>) {
        let editor = self.editor.read(cx);
        let position = editor.scroll_y_f64();
        let row = editor.line_height().map_or(20., |height| height.as_f32());
        let at_end = self.is_at_end(cx);
        // Wrapping moves the end by a row or two at a time, a wheel or a key by more. Only
        // the first frames after a resize jump further.
        let by_user = self.settling.as_ref().is_none_or(|settling| {
            settling.frames > SETTLE_FRAMES && position > self.position + 2.5 * f64::from(row)
        });
        self.position = position;
        if by_user {
            self.follow = at_end;
            if !at_end {
                self.settling = None;
            }
        }
        cx.notify();
    }

    /// The editor sees a wheel turn only after the pinned view, so stop pinning before it.
    fn wheel_listener(&self, cx: &mut Context<Self>) -> impl IntoElement {
        let pane = cx.entity();
        canvas(
            |_, _, _| {},
            move |bounds, (), window, _| {
                window.on_mouse_event(move |event: &ScrollEvent, phase, _, cx| {
                    let up = event.delta.pixel_delta(px(20.)).y > px(0.);
                    if phase.capture() && up && bounds.contains(&event.position) {
                        pane.update(cx, |pane, _| pane.settling = None);
                    }
                });
            },
        )
        .absolute()
        .inset_0()
    }

    fn is_at_end(&self, cx: &App) -> bool {
        let editor = self.editor.read(cx);
        let line = editor.line_height().map_or(20., |height| height.as_f32());
        let view = f64::from(editor.input_bounds().size.height.as_f32());
        view - editor.scroll_y_f64() + 1.5 * f64::from(line) >= editor.content_height_f64()
    }

    fn scroll_to_end(&mut self, cx: &mut Context<Self>) {
        self.follow = true;
        let editor = self.editor.read(cx);
        // Barely past the end, for the rows that the next frame adds. The view stops at the
        // end, but a wheel turn before that frame counts from here.
        let row = editor.line_height().map_or(20., |height| height.as_f32());
        let view = editor.input_bounds().size.height.as_f32() - 2. * row;
        let end = (f64::from(view) - editor.content_height_f64()).min(0.);
        self.editor
            .update(cx, |editor, cx| editor.set_scroll_y_f64(end, cx));
    }
}

impl Render for LogPane {
    fn render(&mut self, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        // Another width wraps the lines anew.
        if self.window_size != window.viewport_size() {
            self.window_size = window.viewport_size();
            if self.follow {
                self.settle(window, cx);
            }
        }
        let palette = Palette::of(cx);
        let at_end = self.follow;
        let count = self.lines.len();
        div()
            .relative()
            .size_full()
            .bg(palette.surface)
            .border_1()
            .border_color(palette.border)
            .rounded(RADIUS)
            .overflow_hidden()
            .child(
                Editor::new(&self.editor)
                    .readonly(true)
                    .appearance(false)
                    .aria_label("로그")
                    .h(relative(1.))
                    .size_full()
                    .p(px(8.))
                    .font_family(cx.theme().mono_font_family.clone())
                    .text_size(TEXT),
            )
            .child(self.wheel_listener(cx))
            .when(count == 0, |this| {
                this.child(
                    div()
                        .absolute()
                        .inset_0()
                        .flex()
                        .items_center()
                        .justify_center()
                        .child(muted("표시할 로그가 없습니다", cx)),
                )
            })
            .when(!at_end, |this| {
                this.child(
                    div().absolute().bottom(px(12.)).right(px(20.)).child(
                        small_button("log-end", "맨 아래로")
                            .icon(icon("arrow-down-to-line").size(px(14.)))
                            .on_click(cx.listener(|this, _, window, cx| this.settle(window, cx))),
                    ),
                )
            })
    }
}

/// Frames without growth after which the text counts as wrapped.
const SETTLE_FRAMES: u32 = 5;

pub struct LogsView {
    model: Entity<AppModel>,
    panes: HashMap<String, Entity<LogPane>>,
    /// The open tab, to notice when it changes.
    open: String,
    visible: bool,
    scroll: ScrollHandle,
    /// How far the tabs scrolled at most in the last frame.
    overflow: Pixels,
    _model_changed: Subscription,
    _pane_changed: Option<Subscription>,
}

impl LogsView {
    pub fn new(model: Entity<AppModel>, window: &mut Window, cx: &mut Context<Self>) -> Self {
        let changed = cx.observe_in(&model, window, |this, _, window, cx| {
            this.sync(window, cx);
            cx.notify();
        });
        Self {
            model,
            panes: HashMap::new(),
            open: ALL_LOGS.into(),
            visible: false,
            scroll: ScrollHandle::new(),
            overflow: px(0.),
            _model_changed: changed,
            _pane_changed: None,
        }
    }

    pub fn set_visible(&mut self, visible: bool, window: &mut Window, cx: &mut Context<Self>) {
        self.visible = visible;
        self.sync(window, cx);
    }

    /// Only the tab on screen is kept up to date; the others catch up when they open.
    fn sync(&mut self, window: &mut Window, cx: &mut Context<Self>) {
        let model = self.model.read(cx);
        self.panes
            .retain(|id, _| id == ALL_LOGS || model.server(id).is_some());
        if !self.visible {
            return;
        }
        let open = model.log_tabs.active().to_string();
        if open != self.open || self._pane_changed.is_none() {
            self.open = open;
            let pane = self.pane(window, cx);
            self._pane_changed = Some(cx.observe(&pane, |_, _, cx| cx.notify()));
            self.reveal_open_tab(cx);
        }
        let pane = self.pane(window, cx);
        pane.update(cx, |pane, cx| pane.sync(window, cx));
        self.model.update(cx, |model, cx| model.view_logs(cx));
    }

    fn reveal_open_tab(&self, cx: &App) {
        let servers = self.model.read(cx).servers();
        let position = servers.iter().position(|server| server.id == self.open);
        self.scroll.scroll_to_item(position.map_or(0, |ix| ix + 1));
    }

    fn pane(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Entity<LogPane> {
        let (model, id) = (self.model.clone(), self.open.clone());
        self.panes
            .entry(id.clone())
            .or_insert_with(|| cx.new(|cx| LogPane::new(model, id, window, cx)))
            .clone()
    }

    fn tab_bar(&self, cx: &mut Context<Self>) -> impl IntoElement {
        let palette = Palette::of(cx);
        let model = self.model.read(cx);
        let mark = |id: &str| model.log_tabs.has_new_error(id, &model.logs);
        // Always takes its place, so that a new mark does not move the tabs.
        let dot = |shown: bool| {
            div()
                .size(px(6.))
                .ml(px(6.))
                .rounded_full()
                .when(shown, |dot| dot.bg(palette.red))
        };
        let spoken = |name: String, new_error: bool| {
            if new_error {
                format!("{name}, 새 오류 있음")
            } else {
                name
            }
        };
        let mut ids = vec![ALL_LOGS.to_string()];
        let new_error = mark(ALL_LOGS);
        let mut tabs = vec![
            Tab::new()
                .label("전체")
                .aria_label(spoken("전체".into(), new_error))
                .suffix(dot(new_error)),
        ];
        for (server, name) in model.servers().iter().zip(log_tab_names(model.servers())) {
            let (phase, new_error) = (model.phase(server), mark(&server.id));
            let icon_id = SharedString::from(format!("log-status-{}", server.id));
            let tooltip = SharedString::from(format!("{name} ({})", phase.label()));
            tabs.push(
                Tab::new()
                    .label(name.clone())
                    .aria_label(spoken(format!("{name}, {}", phase.label()), new_error))
                    .prefix(
                        div()
                            .mr(px(6.))
                            .child(status_icon(icon_id, phase, px(14.), cx)),
                    )
                    .suffix(dot(new_error))
                    .tooltip(move |window, cx| Tooltip::new(tooltip.clone()).build(window, cx)),
            );
            ids.push(server.id.clone());
        }
        let active = ids.iter().position(|id| *id == self.open).unwrap_or(0);
        let overflows = self.scroll.max_offset().x > px(0.);
        TabBar::new("log-tabs")
            .underline()
            .max_width(px(168.))
            .track_scroll(&self.scroll)
            .menu(overflows)
            .selected_index(active)
            .children(tabs)
            .on_click(cx.listener(move |this, ix: &usize, _, cx| {
                if let Some(id) = ids.get(*ix) {
                    this.model
                        .update(cx, |model, cx| model.open_log_tab(id, cx));
                }
            }))
    }

    fn copy(&self, all: bool, cx: &App) {
        if let Some(pane) = self.panes.get(&self.open) {
            let editor = pane.read(cx).editor.read(cx);
            let text = if all {
                editor.value()
            } else {
                editor.selected_value()
            };
            copy_text(text.to_string(), cx);
        }
    }
}

impl Render for LogsView {
    fn render(&mut self, _: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        // A resize or a new mark can push the open tab out of view.
        let overflow = self.scroll.max_offset().x;
        if overflow != self.overflow {
            self.overflow = overflow;
            self.reveal_open_tab(cx);
            cx.notify();
        }
        let pane = self.panes.get(&self.open).cloned();
        let (count, at_end, selected) = pane.as_ref().map_or((0, true, false), |pane| {
            let pane = pane.read(cx);
            let selection = pane.editor.read(cx).selected_range();
            (pane.lines.len(), pane.follow, !selection.is_empty())
        });

        let header = h_flex()
            .flex_none()
            .px(px(24.))
            .pb(px(8.))
            .gap(px(8.))
            .child(page_title("로그"))
            .child(div().flex_1())
            .child(
                icon_button("log-folder", IconName::FolderOpen, "로그 폴더 열기")
                    .on_click(|_, _, cx| cx.open_with_system(&engine::home())),
            )
            .child(
                button("copy-selection", "선택 복사")
                    .disabled(!selected)
                    .on_click(cx.listener(|this, _, _, cx| this.copy(false, cx))),
            )
            .child(
                button("copy-all", "전체 복사")
                    .icon(Icon::new(IconName::Copy).size(px(14.)))
                    .disabled(count == 0)
                    .on_click(cx.listener(|this, _, _, cx| this.copy(true, cx))),
            );
        let footer = h_flex()
            .flex_none()
            .px(px(24.))
            .py(px(8.))
            .child(muted(format!("{}줄", thousands(count)), cx).flex_1())
            .child(muted(
                if at_end {
                    "새 로그를 따라가는 중"
                } else {
                    "맨 아래로 내리면 새 로그를 따라갑니다"
                },
                cx,
            ));
        v_flex()
            .size_full()
            .child(header)
            .child(
                div()
                    .flex_none()
                    .w_full()
                    .px(px(24.))
                    .pb(px(12.))
                    .child(self.tab_bar(cx)),
            )
            .child(div().flex_1().min_h_0().px(px(24.)).children(pane))
            .child(footer)
    }
}

/// Where the level word stands in a formatted line, for lines worth a color.
fn level_range(line: &LogLine, text: &str) -> Option<std::ops::Range<usize>> {
    let word = match line.level {
        Level::Info => return None,
        Level::Warn => "  경고  ",
        Level::Error => "  오류  ",
    };
    let start = text.find(word)? + 2;
    Some(start..start + word.len() - 4)
}

/// The view holds at most 5,000 lines, so one comma is enough.
fn thousands(count: usize) -> String {
    if count < 1000 {
        count.to_string()
    } else {
        format!("{},{:03}", count / 1000, count % 1000)
    }
}

#[cfg(test)]
mod tests {
    use jiff::tz::TimeZone;

    use super::{level_range, thousands};
    use crate::model::{Level, LogLine};

    #[test]
    fn finds_the_level_word() {
        let line = LogLine {
            n: 1,
            ts: "x".into(),
            level: Level::Error,
            server: String::new(),
            text: "연결  오류  발생".into(),
        };
        let text = line.format(&|_| None, &TimeZone::UTC);
        assert_eq!(level_range(&line, &text), Some(3..9));
        assert_eq!(thousands(5000), "5,000");
        assert_eq!(thousands(999), "999");
    }
}
