//! Opens the user manual in the default browser.

use std::path::{Path, PathBuf};

use gpui_kit::App;

const ONLINE: &str = "https://github.com/kimhongsu/tmux-image-paste/blob/korean/docs/manual.md";

/// The copy that is installed next to the program.
fn installed(program: &Path) -> Option<PathBuf> {
    let page = crate::engine::resources(program)
        .join("manual")
        .join("index.html");
    page.is_file().then_some(page)
}

pub fn open(cx: &App) {
    match std::env::current_exe().ok().as_deref().and_then(installed) {
        Some(page) => cx.open_with_system(&page),
        None => cx.open_url(ONLINE),
    }
}

#[cfg(test)]
mod tests {
    use super::installed;

    #[test]
    fn finds_only_an_installed_manual() {
        let folder = std::env::temp_dir().join(format!("tip-manual-{}", std::process::id()));
        let program = folder.join("app.exe");
        assert_eq!(installed(&program), None);
        let page = folder.join("manual").join("index.html");
        std::fs::create_dir_all(page.parent().unwrap()).unwrap();
        std::fs::write(&page, "").unwrap();
        assert_eq!(installed(&program), Some(page));
        std::fs::remove_dir_all(folder).unwrap();
    }
}
