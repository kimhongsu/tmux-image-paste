#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod api;
mod app;
mod engine;
mod instance;
mod manual;
mod model;
mod theme;
mod tray;
mod update;
mod views;

use futures::{StreamExt as _, channel::mpsc};
use gpui_kit::{component::TitleBar, *};

use app::AppModel;
use instance::Request;
use model::Alert;
use tray::{Action, Tray};
use views::shell::Shell;

const APP_NAME: &str = "tmux Image Paste";
/// How long `--quit` waits. A little longer than a running app takes at most to end.
const QUIT_WAIT: std::time::Duration = std::time::Duration::from_secs(20);
const APP_ID: &str = "kimhongsu.tmux-image-paste";

#[derive(Default)]
struct MainWindow {
    handle: Option<AnyWindowHandle>,
    /// Opening takes a moment, and a double click on the tray asks twice.
    opening: bool,
}

impl Global for MainWindow {}

fn main() {
    let has = |option: &str| std::env::args().skip(1).any(|argument| argument == option);
    // The installer runs this before it replaces files.
    if has("--quit") {
        let gone = instance::quit_running(&engine::home(), QUIT_WAIT);
        std::process::exit(i32::from(!gone));
    }
    #[cfg(target_os = "linux")]
    use_opengl_without_gpu();
    let in_tray = has("--tray");
    let Some(instance) = instance::Instance::claim(&engine::home(), !in_tray) else {
        return;
    };
    let (sender, mut actions) = mpsc::unbounded();
    let application = gpui_kit::application()
        .with_assets(theme::AppAssets)
        // Closing the window leaves the app in the tray.
        .with_quit_mode(QuitMode::Explicit);
    // A Mac activates the running app instead of starting another one.
    let reopened = sender.clone();
    application.on_reopen(move |_| {
        let _ = reopened.unbounded_send(Action::Show);
    });
    application.run(move |cx| {
        gpui_kit::init(cx);
        component::set_locale("ko");
        theme::load_fonts(cx);
        views::bind_keys(cx);
        cx.set_global(MainWindow::default());

        let model = cx.new(AppModel::new);
        let calls = sender.clone();
        instance.listen(move |request| {
            let _ = calls.unbounded_send(match request {
                Request::Show => Action::Show,
                Request::Quit => Action::Quit,
            });
        });

        match Tray::new(model.read(cx).look(), sender) {
            Ok(mut tray) => {
                cx.observe(&model, move |model, cx| tray.show(model.read(cx).look()))
                    .detach();
            }
            // Without a tray icon the window is the only way in.
            Err(_) => show_window(&model, cx),
        }
        notify_about_failures(&model, cx);
        let quitting = model.clone();
        cx.on_action(move |_: &views::QuitApp, cx| {
            quitting.update(cx, |model, cx| model.quit(cx));
        });
        #[cfg(target_os = "macos")]
        set_up_mac(cx);

        if !in_tray {
            show_window(&model, cx);
        }
        cx.spawn(async move |cx| {
            while let Some(action) = actions.next().await {
                cx.update(|cx| run(action, &model, cx));
            }
        })
        .detach();
    });
}

/// Without a GPU, Vulkan falls back to Mesa's software driver, and the one in Ubuntu 22.04
/// (23.2) draws the whole window black. Software OpenGL draws it correctly.
#[cfg(target_os = "linux")]
fn use_opengl_without_gpu() {
    const DRIVER_LISTS: [&str; 2] = ["VK_DRIVER_FILES", "VK_ICD_FILENAMES"];
    let has_gpu = std::fs::read_dir("/dev/dri").is_ok_and(|devices| {
        devices
            .flatten()
            .any(|device| device.file_name().to_string_lossy().starts_with("renderD"))
    });
    if has_gpu
        || DRIVER_LISTS
            .iter()
            .any(|name| std::env::var_os(name).is_some())
    {
        return;
    }
    for name in DRIVER_LISTS {
        // SAFETY: `main` calls this before it starts any thread.
        unsafe { std::env::set_var(name, "/nonexistent") };
    }
}

/// The Dock icon and the menu bar are there only while the window is.
#[cfg(target_os = "macos")]
fn set_up_mac(cx: &mut App) {
    cx.set_activation_policy(ActivationPolicy::Accessory);
    cx.on_window_closed(|cx, _| {
        if cx.windows().is_empty() {
            cx.set_activation_policy(ActivationPolicy::Accessory);
        }
    })
    .detach();
    cx.set_menus([Menu::new(APP_NAME).items([
        MenuItem::action("창 닫기", views::CloseWindow),
        MenuItem::separator(),
        MenuItem::action("종료", views::QuitApp),
    ])]);
}

fn run(action: Action, model: &Entity<AppModel>, cx: &mut App) {
    match action {
        Action::Show => show_window(model, cx),
        Action::ConnectAll => model.update(cx, |model, cx| model.set_all_connected(true, cx)),
        Action::DisconnectAll => model.update(cx, |model, cx| model.set_all_connected(false, cx)),
        Action::Install => model.update(cx, |model, cx| model.install_update(cx)),
        Action::Manual => manual::open(cx),
        Action::Quit => model.update(cx, |model, cx| model.quit(cx)),
    }
}

fn show_window(model: &Entity<AppModel>, cx: &mut App) {
    let main = cx.global::<MainWindow>();
    if main.opening {
        return;
    }
    if let Some(handle) = main.handle
        && handle
            .update(cx, |_, window, _| window.activate_window())
            .is_ok()
    {
        return;
    }
    #[cfg(target_os = "macos")]
    cx.set_activation_policy(ActivationPolicy::Regular);
    let options = WindowOptions {
        window_bounds: Some(WindowBounds::centered(None, size(px(880.), px(600.)), cx)),
        window_min_size: Some(size(px(720.), px(480.))),
        titlebar: Some(TitlebarOptions {
            title: Some(APP_NAME.into()),
            ..TitleBar::title_bar_options()
        }),
        app_id: Some(APP_ID.into()),
        // UI checks run while someone else uses the PC.
        focus: !cfg!(feature = "driver"),
        ..TitleBar::window_options()
    };
    let model = model.clone();
    cx.global_mut::<MainWindow>().opening = true;
    let window = gpui_kit::open_window(options, cx, {
        let model = model.clone();
        move |window, cx| cx.new(|cx| Shell::new(model, window, cx))
    });
    cx.spawn(async move |cx| {
        let window = window.await;
        if let Err(error) = &window {
            eprintln!("창을 열지 못했습니다: {error:#}");
            // Without a tray icon nobody could notice or end this process.
            if !tray::is_shown() {
                cx.update(|cx| model.update(cx, |model, cx| model.quit(cx)));
            }
        }
        cx.update(|cx| {
            cx.set_global(MainWindow {
                handle: window.ok().map(|(handle, _)| handle),
                opening: false,
            });
        });
    })
    .detach();
}

/// A system notification for each new failure, unless the window already shows it.
fn notify_about_failures(model: &Entity<AppModel>, cx: &mut App) {
    // Notifications register the app in the registry, which a test run must not touch.
    if engine::isolated_home().is_some() {
        return;
    }
    cx.set_app_identity(APP_ID, APP_NAME);
    cx.on_system_notification_response({
        let model = model.clone();
        move |_, cx| show_window(&model, cx)
    });
    cx.subscribe(model, |_, alert: &Alert, cx| {
        if cx.active_window().is_none() {
            cx.show_system_notification(SystemNotification {
                tag: alert.title.clone().into(),
                title: alert.title.clone().into(),
                body: alert.body.clone().into(),
                actions: Vec::new(),
            });
        }
    })
    .detach();
}
