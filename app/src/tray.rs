//! The tray icon: overall state as color, shape and text, plus the menu.

use std::sync::Arc;

use futures::channel::mpsc::UnboundedSender;
use tray_icon::{
    Icon, MouseButton, MouseButtonState, TrayIcon, TrayIconBuilder, TrayIconEvent,
    menu::{Menu, MenuEvent, MenuItem, PredefinedMenuItem},
};

use crate::model::Phase;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Action {
    Show,
    ConnectAll,
    DisconnectAll,
    Install,
    Manual,
    Quit,
}

const ACTIONS: [(&str, Action); 6] = [
    ("show", Action::Show),
    ("connect", Action::ConnectAll),
    ("disconnect", Action::DisconnectAll),
    ("install", Action::Install),
    ("manual", Action::Manual),
    ("quit", Action::Quit),
];

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Look {
    pub phase: Phase,
    pub text: String,
    /// The engine can take commands and at least one server is stored.
    pub can_connect: bool,
    pub update: Option<String>,
}

pub struct Tray {
    icon: TrayIcon,
    menu: Menu,
    connect: MenuItem,
    disconnect: MenuItem,
    install: MenuItem,
    look: Look,
}

impl Tray {
    pub fn new(look: Look, actions: UnboundedSender<Action>) -> Result<Self, String> {
        let item = |id: &str, text: &str, enabled| MenuItem::with_id(id, text, enabled, None);
        let menu = Menu::new();
        let connect = item("connect", "모두 연결", look.can_connect);
        let disconnect = item("disconnect", "모두 끊기", look.can_connect);
        menu.append_items(&[
            &item("show", "창 열기", true),
            &PredefinedMenuItem::separator(),
            &connect,
            &disconnect,
            &PredefinedMenuItem::separator(),
            &item("manual", "사용 설명서", true),
            &item("quit", "종료", true),
        ])
        .map_err(|error| error.to_string())?;
        let icon = TrayIconBuilder::new()
            .with_menu(Box::new(menu.clone()))
            .with_menu_on_left_click(false)
            .with_tooltip(tooltip(&look.text))
            .with_icon(icon(look.phase))
            .build()
            .map_err(|error| error.to_string())?;

        let clicks = actions.clone();
        TrayIconEvent::set_event_handler(Some(move |event| {
            if matches!(
                event,
                TrayIconEvent::Click {
                    button: MouseButton::Left,
                    button_state: MouseButtonState::Up,
                    ..
                }
            ) {
                let _ = clicks.unbounded_send(Action::Show);
            }
        }));
        MenuEvent::set_event_handler(Some(Arc::new(move |event: MenuEvent| {
            if let Some((_, action)) = ACTIONS.iter().find(|(id, _)| event.id.0 == *id) {
                let _ = actions.unbounded_send(*action);
            }
        })));
        let install = item("install", "", true);
        let mut tray = Self {
            icon,
            menu,
            connect,
            disconnect,
            install,
            look: Look {
                update: None,
                ..look.clone()
            },
        };
        tray.show(look);
        Ok(tray)
    }

    pub fn show(&mut self, look: Look) {
        if look == self.look {
            return;
        }
        if look.phase != self.look.phase {
            let _ = self.icon.set_icon(Some(icon(look.phase)));
        }
        if look.text != self.look.text {
            let _ = self.icon.set_tooltip(Some(tooltip(&look.text)));
        }
        self.connect.set_enabled(look.can_connect);
        self.disconnect.set_enabled(look.can_connect);
        if look.update != self.look.update {
            match &look.update {
                Some(version) => {
                    self.install
                        .set_text(format!("다시 시작하여 {version} 설치"));
                    if self.look.update.is_none() {
                        let _ = self.menu.insert(&self.install, 1);
                    }
                }
                None => {
                    let _ = self.menu.remove(&self.install);
                }
            }
        }
        self.look = look;
    }
}

/// Windows cuts tooltips at 127 UTF-16 units; cutting here keeps whole characters.
fn tooltip(text: &str) -> String {
    text.chars().take(120).collect()
}

fn icon(phase: Phase) -> Icon {
    #[cfg(windows)]
    let size = {
        use windows_sys::Win32::UI::WindowsAndMessaging::{GetSystemMetrics, SM_CXSMICON};
        unsafe { GetSystemMetrics(SM_CXSMICON) }.clamp(16, 64) as u32
    };
    #[cfg(not(windows))]
    let size = 32;
    Icon::from_rgba(draw(phase, size), size, size).expect("the buffer matches the size")
}

/// Draws the same shapes as the window's status icons. The colors have to work on both a
/// light and a dark taskbar.
fn draw(phase: Phase, size: u32) -> Vec<u8> {
    const SAMPLES: u32 = 4;
    let (color, mark) = match phase {
        Phase::Connected => ([0x22, 0xa5, 0x59], [0; 3]),
        Phase::Connecting => ([0xe0, 0x98, 0x12], [0; 3]),
        Phase::Error => ([0xdc, 0x3a, 0x3a], [0xff; 3]),
        Phase::Off => ([0x8c, 0x8c, 0x8c], [0; 3]),
    };
    let mut pixels = Vec::with_capacity((size * size * 4) as usize);
    for y in 0..size {
        for x in 0..size {
            let (mut body, mut inner) = (0, 0);
            for sample in 0..SAMPLES * SAMPLES {
                let offset = |n: u32| (n as f32 + 0.5) / SAMPLES as f32;
                // Coordinates run from -8 to 8, as in the 16 px SVG icons.
                let scale = 16.0 / size as f32;
                let px = (x as f32 + offset(sample % SAMPLES)) * scale - 8.0;
                let py = (y as f32 + offset(sample / SAMPLES)) * scale - 8.0;
                let distance = px.hypot(py);
                match phase {
                    Phase::Connected => body += u32::from(distance <= 6.5),
                    Phase::Connecting => {
                        body += u32::from((4.0..=7.0).contains(&distance) && !(px < 0. && py < 0.));
                    }
                    Phase::Off => body += u32::from((4.9..=7.0).contains(&distance)),
                    Phase::Error => {
                        let bar = px.abs() <= 1.15 && (-4.4..=1.2).contains(&py);
                        let dot = px.hypot(py - 3.6) <= 1.35;
                        inner += u32::from(bar || dot);
                        body += u32::from(distance <= 7.5);
                    }
                }
            }
            let total = SAMPLES * SAMPLES;
            let mix = |a: u8, b: u8| {
                ((u32::from(a) * (total - inner) + u32::from(b) * inner) / total) as u8
            };
            pixels.extend([
                mix(color[0], mark[0]),
                mix(color[1], mark[1]),
                mix(color[2], mark[2]),
                (body * 255 / total) as u8,
            ]);
        }
    }
    pixels
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn icons_differ_without_color() {
        let shape = |phase| -> Vec<u8> {
            draw(phase, 16)
                .chunks(4)
                // White marks count as part of the outline too.
                .map(|pixel| if pixel[2] > 200 { 0 } else { pixel[3] })
                .collect()
        };
        let phases = [
            Phase::Connected,
            Phase::Connecting,
            Phase::Error,
            Phase::Off,
        ];
        for (ix, a) in phases.iter().enumerate() {
            for b in &phases[ix + 1..] {
                let different = shape(*a)
                    .iter()
                    .zip(shape(*b))
                    .filter(|(a, b)| a.abs_diff(*b) > 128)
                    .count();
                assert!(
                    different >= 8,
                    "{a:?} and {b:?} differ in {different} pixels"
                );
            }
        }
    }

    #[test]
    fn long_tooltips_keep_whole_characters() {
        assert_eq!(tooltip(&"가".repeat(200)).chars().count(), 120);
    }
}
