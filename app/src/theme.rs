//! Colors, type and spacing. Surfaces are neutral; color belongs to status and the main button.

use std::{borrow::Cow, sync::OnceLock};

use gpui_kit::{
    assets::{Assets, icon_assets},
    component::{Theme, ThemeMode},
    *,
};

use crate::model::{Phase, ThemeChoice};

/// The three text sizes.
pub const TEXT: Pixels = px(13.);
pub const TEXT_LARGE: Pixels = px(15.);
pub const TITLE: Pixels = px(20.);

pub const RADIUS: Pixels = px(8.);
pub const CONTROL: Pixels = px(32.);

static LOADED: OnceLock<bool> = OnceLock::new();

#[derive(Clone, Copy)]
pub struct Palette {
    pub window: Hsla,
    pub sidebar: Hsla,
    pub surface: Hsla,
    pub hover: Hsla,
    pub selected: Hsla,
    pub border: Hsla,
    pub text: Hsla,
    pub muted: Hsla,
    pub ring: Hsla,
    pub primary: Hsla,
    pub primary_hover: Hsla,
    pub primary_active: Hsla,
    pub green: Hsla,
    pub amber: Hsla,
    pub red: Hsla,
    pub gray: Hsla,
    pub switch_off: Hsla,
    pub red_surface: Hsla,
    pub red_border: Hsla,
}

impl Palette {
    pub fn of(cx: &App) -> Self {
        Self::new(Theme::global(cx).is_dark())
    }

    fn new(dark: bool) -> Self {
        let color = |hex: u32| Hsla::from(rgb(hex));
        if dark {
            Self {
                window: color(0x1f1f1f),
                sidebar: color(0x181818),
                surface: color(0x272727),
                hover: color(0x2f2f2f),
                selected: color(0x313131),
                border: color(0x3a3a3a),
                text: color(0xf2f2f2),
                muted: color(0xababab),
                ring: color(0x7ea2ff),
                primary: color(0x3863d3),
                primary_hover: color(0x3f6bdc),
                primary_active: color(0x3058c0),
                green: color(0x46c07c),
                amber: color(0xf0b132),
                red: color(0xff7d74),
                gray: color(0x979797),
                switch_off: color(0x808080),
                red_surface: color(0x382422),
                red_border: color(0x66403c),
            }
        } else {
            Self {
                window: color(0xfafafa),
                sidebar: color(0xf0f0f0),
                surface: color(0xffffff),
                hover: color(0xf6f6f6),
                selected: color(0xe1e1e1),
                border: color(0xdedede),
                text: color(0x1a1a1a),
                muted: color(0x5e5e5e),
                ring: color(0x2a56c6),
                primary: color(0x2a56c6),
                primary_hover: color(0x2149b0),
                primary_active: color(0x1b3f9b),
                green: color(0x16803f),
                amber: color(0xa35c00),
                red: color(0xc62828),
                gray: color(0x707070),
                switch_off: color(0x8f8f8f),
                red_surface: color(0xfdf0ef),
                red_border: color(0xf0c5c2),
            }
        }
    }

    pub fn status(&self, phase: Phase) -> Hsla {
        match phase {
            Phase::Connected => self.green,
            Phase::Connecting => self.amber,
            Phase::Error => self.red,
            Phase::Off => self.gray,
        }
    }
}

pub fn load_fonts(cx: &App) {
    let fonts = vec![
        Cow::Borrowed(include_bytes!("../assets/fonts/Pretendard-Regular.otf").as_slice()),
        Cow::Borrowed(include_bytes!("../assets/fonts/Pretendard-Medium.otf").as_slice()),
        Cow::Borrowed(include_bytes!("../assets/fonts/Pretendard-SemiBold.otf").as_slice()),
    ];
    // Naming a family that did not load would crash GPUI, so remember the result.
    let _ = LOADED.set(cx.text_system().add_fonts(fonts).is_ok());
}

pub fn apply(choice: ThemeChoice, window: &mut Window, cx: &mut App) {
    let mode = match choice {
        ThemeChoice::System => window.appearance().into(),
        ThemeChoice::Light => ThemeMode::Light,
        ThemeChoice::Dark => ThemeMode::Dark,
    };
    Theme::change(mode, Some(window), cx);
    let palette = Palette::new(mode.is_dark());
    Theme::update(cx, |theme| {
        if LOADED.get() == Some(&true) {
            theme.font_family = "Pretendard".into();
        }
        // Components size their text at 0.875 rem, which makes it 13 px.
        theme.font_size = TEXT / 0.875;
        theme.mono_font_size = TEXT;
        theme.radius = RADIUS;
        theme.radius_lg = RADIUS;
        theme.shadow = false;

        theme.background = palette.window;
        theme.foreground = palette.text;
        theme.border = palette.border;
        theme.input = if mode.is_dark() {
            palette.gray
        } else {
            rgb(0x8c8c8c).into()
        };
        theme.muted = palette.hover;
        theme.muted_foreground = palette.muted;
        theme.popover = palette.surface;
        theme.popover_foreground = palette.text;
        theme.accent = palette.hover;
        theme.accent_foreground = palette.text;
        theme.ring = palette.ring;
        theme.caret = palette.text;
        theme.selection = palette.primary.opacity(0.3);
        theme.title_bar = palette.window;
        theme.title_bar_border = palette.window;
        theme.overlay = black().opacity(if mode.is_dark() { 0.5 } else { 0.25 });

        theme.primary = palette.primary;
        theme.primary_hover = palette.primary_hover;
        theme.primary_active = palette.primary_active;
        theme.primary_foreground = white();
        theme.button_primary = palette.primary;
        theme.button_primary_hover = palette.primary_hover;
        theme.button_primary_active = palette.primary_active;
        theme.button_primary_foreground = white();
        theme.button = palette.surface;
        theme.button_hover = palette.hover;
        theme.button_active = palette.selected;
        theme.button_foreground = palette.text;
        theme.secondary = palette.hover;
        theme.secondary_hover = palette.hover;
        theme.secondary_active = palette.selected;
        theme.secondary_foreground = palette.text;
        // Status keeps the color to itself: a switch that is on is as dark as text.
        theme.switch = palette.switch_off;
        theme.switch_thumb = palette.surface;
        // Text and icons need a lighter red on dark surfaces; white on a button does not.
        theme.danger = palette.red;
        theme.button_danger = rgb(0xc62828).into();
        theme.button_danger_hover = rgb(0xb02020).into();
        theme.button_danger_active = rgb(0x981a1a).into();
        theme.button_danger_foreground = white();
    });
}

icon_assets!(
    MenuIcons,
    [Server, ScrollText, ShieldAlert, ArrowDownToLine,]
);

pub struct AppAssets;

impl AssetSource for AppAssets {
    fn load(&self, path: &str) -> Result<Option<Cow<'static, [u8]>>> {
        let status = match path {
            "status/connected.svg" => include_bytes!("../assets/icons/connected.svg").as_slice(),
            "status/connecting.svg" => include_bytes!("../assets/icons/connecting.svg").as_slice(),
            "status/error.svg" => include_bytes!("../assets/icons/error.svg").as_slice(),
            "status/off.svg" => include_bytes!("../assets/icons/off.svg").as_slice(),
            _ => {
                return match MenuIcons.load(path)? {
                    Some(icon) => Ok(Some(icon)),
                    None => Assets.load(path),
                };
            }
        };
        Ok(Some(Cow::Borrowed(status)))
    }

    fn list(&self, path: &str) -> Result<Vec<SharedString>> {
        Assets.list(path)
    }
}

#[cfg(test)]
mod tests {
    use gpui_kit::{Hsla, Rgba, white};

    use super::Palette;

    fn luminance(color: Hsla) -> f32 {
        let color = Rgba::from(color);
        let linear = |c: f32| {
            if c <= 0.04045 {
                c / 12.92
            } else {
                ((c + 0.055) / 1.055).powf(2.4)
            }
        };
        0.2126 * linear(color.r) + 0.7152 * linear(color.g) + 0.0722 * linear(color.b)
    }

    fn contrast(a: Hsla, b: Hsla) -> f32 {
        let (a, b) = (luminance(a), luminance(b));
        (a.max(b) + 0.05) / (a.min(b) + 0.05)
    }

    #[test]
    fn text_meets_wcag_aa() {
        for dark in [false, true] {
            let p = Palette::new(dark);
            for back in [p.window, p.sidebar, p.surface, p.hover, p.selected] {
                for (name, front) in [("text", p.text), ("muted", p.muted)] {
                    let ratio = contrast(front, back);
                    assert!(ratio >= 4.5, "dark={dark} {name}: {ratio}");
                }
            }
            for back in [p.window, p.surface, p.hover] {
                for (name, front) in [
                    ("green", p.green),
                    ("amber", p.amber),
                    ("red", p.red),
                    ("gray", p.gray),
                ] {
                    let ratio = contrast(front, back);
                    assert!(ratio >= 4.5, "dark={dark} {name}: {ratio}");
                }
            }
            for back in [p.primary, p.primary_hover, p.primary_active] {
                assert!(contrast(white(), back) >= 4.5, "dark={dark}");
            }
            assert!(contrast(p.red, p.red_surface) >= 4.5);
            assert!(contrast(p.text, p.red_surface) >= 4.5);
        }
    }
}
