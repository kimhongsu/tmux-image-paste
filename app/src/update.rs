//! Runs the `updater` crate: when to check, and what the settings page says about it.

use std::path::PathBuf;

use updater::{Config, Status};

/// The Ed25519 public key that signs releases, as printed by `scripts/sign_release.py keygen`:
/// `&[0x01, 0x02, ...]`. While it is empty, the app never checks for updates.
pub const UPDATE_PUBLIC_KEY: &[u8] = &[
    0xd1, 0xe8, 0x3d, 0x23, 0x4f, 0x89, 0xd0, 0xa2, 0xdf, 0x51, 0x1c, 0xb8, 0xaf, 0x71, 0x46, 0x60,
    0x50, 0x45, 0xb8, 0xb0, 0xe6, 0xf0, 0xe4, 0x8c, 0x2c, 0x12, 0xff, 0x06, 0xf8, 0x50, 0xb4, 0x65,
];

const LATEST_URL: &str =
    "https://github.com/kimhongsu/tmux-image-paste/releases/latest/download/latest.json";

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub enum Update {
    /// This build has no public key, so nothing could be verified.
    Disabled,
    #[default]
    Idle,
    Checking,
    UpToDate,
    Ready {
        version: String,
        notes_url: String,
        file: PathBuf,
    },
    Failed(String),
    Installing,
}

impl Update {
    /// A check while one runs, or after a file is ready, would do nothing useful.
    pub fn can_check(&self) -> bool {
        matches!(self, Self::Idle | Self::UpToDate | Self::Failed(_))
    }

    pub fn ready_version(&self) -> Option<&str> {
        match self {
            Self::Ready { version, .. } => Some(version),
            _ => None,
        }
    }

    pub fn text(&self) -> String {
        match self {
            Self::Disabled => {
                "이 버전에는 업데이트 서명을 확인할 공개 key가 없어 업데이트를 확인하지 않습니다."
                    .into()
            }
            Self::Idle => "아직 확인하지 않았습니다.".into(),
            Self::Checking => "새 버전을 확인하고 있습니다.".into(),
            Self::UpToDate => "최신 버전입니다.".into(),
            Self::Ready { version, .. } => {
                format!("v{version}을 받았습니다. 다시 시작하면 설치합니다.")
            }
            Self::Failed(reason) => format!("확인하지 못했습니다. {reason}"),
            Self::Installing => "엔진을 끝내고 설치를 시작합니다.".into(),
        }
    }
}

pub fn initial() -> Update {
    // Lets UI checks see these states; nothing can be installed from them.
    #[cfg(feature = "driver")]
    match std::env::var("TMUX_IMAGE_PASTE_FAKE_UPDATE").as_deref() {
        Ok("latest") => return Update::UpToDate,
        Ok(_) => {
            return Update::Ready {
                version: "0.3.1".into(),
                notes_url: "https://example.com".into(),
                file: PathBuf::new(),
            };
        }
        Err(_) => {}
    }
    if config().is_some() {
        Update::Idle
    } else {
        Update::Disabled
    }
}

/// The key of this build's file in latest.json. The Arch Linux package is built with
/// `TMUX_IMAGE_PASTE_PACKAGE=arch` (scripts/package.py) and updates from its own file.
fn platform() -> String {
    let os = match option_env!("TMUX_IMAGE_PASTE_PACKAGE") {
        Some("arch") => "linux-arch",
        _ => std::env::consts::OS,
    };
    format!("{os}-{}", std::env::consts::ARCH)
}

fn config() -> Option<Config> {
    Some(Config {
        latest_url: LATEST_URL.into(),
        public_key: UPDATE_PUBLIC_KEY.try_into().ok()?,
        current: semver::Version::parse(env!("CARGO_PKG_VERSION")).ok()?,
        platform: platform(),
        dir: crate::engine::home().join("updates"),
    })
}

/// Blocks on the network and the disk.
pub fn check() -> Update {
    let Some(config) = config() else {
        return Update::Disabled;
    };
    match updater::check_and_download(&config) {
        Status::UpToDate => Update::UpToDate,
        Status::Ready(release, file) => Update::Ready {
            version: release.version.to_string(),
            notes_url: release.notes_url,
            file,
        },
        Status::Failed(reason) => Update::Failed(reason),
    }
}

/// Hands over to a helper that waits for this process to exit. Stop the engine first.
pub fn install(file: &std::path::Path) -> Result<(), String> {
    let app = std::env::current_exe().map_err(|error| error.to_string())?;
    updater::install_and_relaunch(file, &app).map_err(|error| error.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn no_key_means_no_check() {
        if UPDATE_PUBLIC_KEY.is_empty() {
            assert_eq!(initial(), Update::Disabled);
            assert_eq!(check(), Update::Disabled);
            assert!(!Update::Disabled.can_check());
            assert!(Update::Disabled.text().contains("공개 key가 없어"));
        } else {
            assert_eq!(UPDATE_PUBLIC_KEY.len(), 32);
            assert_eq!(initial(), Update::Idle);
        }
    }

    #[test]
    fn the_platform_name_matches_the_release_file() {
        if cfg!(all(windows, target_arch = "x86_64")) {
            assert_eq!(platform(), "windows-x86_64");
        }
        if cfg!(all(windows, target_arch = "aarch64")) {
            assert_eq!(platform(), "windows-aarch64");
        }
        if cfg!(all(target_os = "linux", target_arch = "x86_64")) {
            let arch = option_env!("TMUX_IMAGE_PASTE_PACKAGE") == Some("arch");
            assert_eq!(
                platform(),
                if arch {
                    "linux-arch-x86_64"
                } else {
                    "linux-x86_64"
                }
            );
        }
    }
}
