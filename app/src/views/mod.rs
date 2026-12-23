pub mod dialogs;
pub mod logs;
pub mod server_form;
pub mod servers;
pub mod settings;
pub mod shell;
pub mod widgets;

use gpui_kit::*;

actions!(
    app,
    [
        ShowServers,
        ShowSettings,
        ShowLogs,
        AddServer,
        GoBack,
        CloseWindow
    ]
);

/// Key context of the whole window.
pub const CONTEXT: &str = "TmuxImagePaste";

macro_rules! shortcut {
    ($key:literal) => {
        if cfg!(target_os = "macos") {
            concat!("cmd-", $key)
        } else {
            concat!("ctrl-", $key)
        }
    };
}

pub fn bind_keys(cx: &mut App) {
    cx.bind_keys([
        KeyBinding::new(shortcut!("1"), ShowServers, Some(CONTEXT)),
        KeyBinding::new(shortcut!("2"), ShowSettings, Some(CONTEXT)),
        KeyBinding::new(shortcut!(","), ShowSettings, Some(CONTEXT)),
        KeyBinding::new(shortcut!("3"), ShowLogs, Some(CONTEXT)),
        KeyBinding::new(shortcut!("n"), AddServer, Some(CONTEXT)),
        KeyBinding::new("escape", GoBack, Some(CONTEXT)),
        KeyBinding::new(shortcut!("w"), CloseWindow, Some(CONTEXT)),
    ]);
}
