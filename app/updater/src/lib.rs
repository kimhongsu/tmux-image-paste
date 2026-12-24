//! Signed updates: check, download, verify, install.

use std::collections::{BTreeMap, HashMap};
use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::{Mutex, PoisonError};
use std::time::Duration;

use base64::{Engine as _, engine::general_purpose::STANDARD};
use ed25519_dalek::{Signature, VerifyingKey};
use semver::Version;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use ureq::http::{Uri, header::LOCATION};

#[derive(Debug, Clone)]
pub struct Release {
    pub version: Version,
    pub notes_url: String,
}

#[derive(Debug, Clone)]
pub enum Status {
    UpToDate,
    Ready(Release, PathBuf),
    Failed(String),
}

#[derive(Debug, Clone)]
pub struct Config {
    pub latest_url: String,
    pub public_key: [u8; 32],
    pub current: Version,
    pub platform: String,
    pub dir: PathBuf,
}

#[derive(Deserialize)]
struct Manifest {
    #[serde(deserialize_with = "version_from_text")]
    version: Version,
    notes_url: String,
    files: HashMap<String, Asset>,
}

#[derive(Deserialize)]
struct Asset {
    url: String,
    sha256: String,
    size: u64,
}

const PREFIX: &str = "tmux-image-paste-update-";
const MAX_INFO_SIZE: u64 = 1 << 20;
const MAX_REDIRECTS: usize = 5;

/// Hashes of files verified by this process, checked again before installing.
static VERIFIED: Mutex<BTreeMap<PathBuf, [u8; 32]>> = Mutex::new(BTreeMap::new());

/// Blocks until the newest release is downloaded and verified.
pub fn check_and_download(config: &Config) -> Status {
    // Overlapping automatic and manual checks must not share a temporary file.
    static RUNNING: Mutex<()> = Mutex::new(());
    let _guard = RUNNING.lock().unwrap_or_else(PoisonError::into_inner);
    match check(config) {
        Ok(Some((release, file))) => Status::Ready(release, file),
        Ok(None) => Status::UpToDate,
        Err(reason) => Status::Failed(reason),
    }
}

fn check(config: &Config) -> Result<Option<(Release, PathBuf)>, String> {
    let agent = agent();
    let latest = fetch_small(&agent, &config.latest_url)?;
    let signature = fetch_small(&agent, &format!("{}.sig", config.latest_url))?;
    let mut manifest = verify(&latest, &signature, &config.public_key)?;
    if manifest.version.cmp_precedence(&config.current).is_le() {
        clean(&config.dir, None);
        return Ok(None);
    }
    require_allowed(&manifest.notes_url)?;
    let asset = manifest
        .files
        .remove(&config.platform)
        .ok_or("이 운영체제용 설치 파일이 없습니다")?;
    let hash = parse_hash(&asset.sha256).ok_or("업데이트 정보의 SHA-256 형식이 잘못되었습니다")?;

    let name = format!(
        "{PREFIX}{}-{}.{}",
        manifest.version,
        config.platform,
        extension(&config.platform)
    );
    let file = config.dir.join(name);
    if hash_file(&file).ok() != Some(hash) {
        fs::create_dir_all(&config.dir).map_err(save_error)?;
        let part = file.with_added_extension("part");
        let result = download(&agent, &asset, &hash, &part)
            .and_then(|()| fs::rename(&part, &file).map_err(save_error));
        if let Err(reason) = result {
            let _ = fs::remove_file(&part);
            return Err(reason);
        }
    }
    clean(&config.dir, Some(&file));
    remember(&file, hash);
    let release = Release {
        version: manifest.version,
        notes_url: manifest.notes_url,
    };
    Ok(Some((release, file)))
}

/// Checks the signature over the exact bytes before parsing them.
fn verify(latest: &[u8], signature: &[u8], public_key: &[u8; 32]) -> Result<Manifest, String> {
    let invalid = "업데이트 정보의 서명이 올바르지 않습니다";
    let signature = STANDARD
        .decode(signature.trim_ascii())
        .ok()
        .and_then(|bytes| Signature::from_slice(&bytes).ok())
        .ok_or(invalid)?;
    VerifyingKey::from_bytes(public_key)
        .and_then(|key| key.verify_strict(latest, &signature))
        .map_err(|_| invalid)?;
    serde_json::from_slice(latest)
        .map_err(|error| format!("업데이트 정보를 해석하지 못했습니다: {error}"))
}

fn version_from_text<'de, D: serde::Deserializer<'de>>(value: D) -> Result<Version, D::Error> {
    let text = String::deserialize(value)?;
    Version::parse(&text).map_err(serde::de::Error::custom)
}

fn agent() -> ureq::Agent {
    let seconds = |n| Some(Duration::from_secs(n));
    ureq::Agent::config_builder()
        .user_agent("tmux-image-paste")
        .https_only(!cfg!(test))
        // Redirects are followed by `fetch`, which checks every address.
        .max_redirects(0)
        .http_status_as_error(false)
        .timeout_connect(seconds(20))
        .timeout_recv_response(seconds(30))
        .timeout_per_read(seconds(30))
        .timeout_global(seconds(3600))
        .build()
        .new_agent()
}

fn is_https(url: &str) -> bool {
    url.parse::<Uri>()
        .is_ok_and(|uri| uri.scheme_str() == Some("https") && uri.host().is_some())
}

fn require_allowed(url: &str) -> Result<(), String> {
    if is_https(url) || (cfg!(test) && url.starts_with("http://127.0.0.1:")) {
        return Ok(());
    }
    Err("HTTPS가 아닌 주소는 사용할 수 없습니다".into())
}

fn fetch(agent: &ureq::Agent, url: &str) -> Result<impl Read + use<>, String> {
    let mut url = url.to_string();
    for _ in 0..=MAX_REDIRECTS {
        require_allowed(&url)?;
        let response = agent
            .get(&url)
            .call()
            .map_err(|error| format!("업데이트 서버에 연결하지 못했습니다: {error}"))?;
        match response.status().as_u16() {
            200 => return Ok(response.into_body().into_reader()),
            301 | 302 | 303 | 307 | 308 => {
                let target = response
                    .headers()
                    .get(LOCATION)
                    .and_then(|value| value.to_str().ok())
                    .ok_or("업데이트 서버가 잘못된 주소로 연결했습니다")?;
                url = if target.starts_with('/') && !target.starts_with("//") {
                    let origin = url.splitn(4, '/').take(3).collect::<Vec<_>>().join("/");
                    origin + target
                } else {
                    target.to_string()
                };
            }
            status => {
                return Err(format!(
                    "업데이트 서버가 오류를 반환했습니다: HTTP {status}"
                ));
            }
        }
    }
    Err("업데이트 서버가 주소를 너무 많이 바꾸었습니다".into())
}

fn fetch_small(agent: &ureq::Agent, url: &str) -> Result<Vec<u8>, String> {
    let mut bytes = Vec::new();
    fetch(agent, url)?
        .take(MAX_INFO_SIZE + 1)
        .read_to_end(&mut bytes)
        .map_err(download_error)?;
    if bytes.len() as u64 > MAX_INFO_SIZE {
        return Err("업데이트 정보의 크기가 너무 큽니다".into());
    }
    Ok(bytes)
}

fn download(
    agent: &ureq::Agent,
    asset: &Asset,
    hash: &[u8; 32],
    part: &Path,
) -> Result<(), String> {
    let mut body = fetch(agent, &asset.url)?;
    let mut file = File::create(part).map_err(save_error)?;
    let mut hasher = Sha256::new();
    let mut left = asset.size;
    let mut buffer = vec![0; 64 * 1024];
    loop {
        let count = body.read(&mut buffer).map_err(download_error)?;
        if count == 0 {
            break;
        }
        left = left
            .checked_sub(count as u64)
            .ok_or("받은 파일의 크기가 업데이트 정보와 다릅니다")?;
        hasher.update(&buffer[..count]);
        file.write_all(&buffer[..count]).map_err(save_error)?;
    }
    if left > 0 {
        return Err("다운로드가 중간에 끊겼습니다".into());
    }
    if <[u8; 32]>::from(hasher.finalize()) != *hash {
        return Err("받은 파일의 SHA-256이 업데이트 정보와 다릅니다".into());
    }
    file.sync_all().map_err(save_error)
}

fn download_error(error: io::Error) -> String {
    format!("다운로드하지 못했습니다: {error}")
}

fn save_error(error: io::Error) -> String {
    format!("업데이트 파일을 저장하지 못했습니다: {error}")
}

fn extension(platform: &str) -> &'static str {
    if platform.starts_with("linux-arch-") {
        return "pkg.tar.zst";
    }
    match platform.split('-').next() {
        Some("windows") => "exe",
        Some("macos") => "dmg",
        _ => "deb",
    }
}

fn parse_hash(text: &str) -> Option<[u8; 32]> {
    if text.len() != 64 || !text.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        return None;
    }
    let mut hash = [0; 32];
    for (index, byte) in hash.iter_mut().enumerate() {
        *byte = u8::from_str_radix(&text[index * 2..index * 2 + 2], 16).ok()?;
    }
    Some(hash)
}

fn to_hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn hash_file(path: &Path) -> io::Result<[u8; 32]> {
    let mut file = File::open(path)?;
    let mut hasher = Sha256::new();
    let mut buffer = vec![0; 64 * 1024];
    loop {
        match file.read(&mut buffer)? {
            0 => return Ok(hasher.finalize().into()),
            count => hasher.update(&buffer[..count]),
        }
    }
}

/// Removes earlier downloads. Only names made by this crate are touched.
fn clean(dir: &Path, keep: Option<&Path>) {
    for entry in fs::read_dir(dir).into_iter().flatten().flatten() {
        let ours = entry.file_name().to_string_lossy().starts_with(PREFIX);
        if ours && Some(entry.path().as_path()) != keep {
            let _ = fs::remove_file(entry.path());
        }
    }
}

fn remember(file: &Path, hash: [u8; 32]) {
    let mut verified = VERIFIED.lock().unwrap_or_else(PoisonError::into_inner);
    verified.insert(file.to_path_buf(), hash);
}

/// The hash of a file that this process verified and that has not changed since.
fn verified_hash(file: &Path) -> io::Result<[u8; 32]> {
    let verified = VERIFIED
        .lock()
        .unwrap_or_else(PoisonError::into_inner)
        .get(file)
        .copied();
    let hash = verified.ok_or_else(|| {
        io::Error::new(
            io::ErrorKind::PermissionDenied,
            "확인하지 않은 파일은 설치할 수 없습니다",
        )
    })?;
    if hash_file(file)? != hash {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "설치 파일이 확인한 뒤에 바뀌었습니다",
        ));
    }
    Ok(hash)
}

fn existing_app(app_exe: &Path) -> io::Result<PathBuf> {
    let app_exe = std::path::absolute(app_exe)?;
    if app_exe.is_file() {
        return Ok(app_exe);
    }
    Err(io::Error::new(
        io::ErrorKind::NotFound,
        "다시 실행할 앱을 찾을 수 없습니다",
    ))
}

/// Starts a helper that waits for this process to exit, runs the installer
/// silently and opens `app_exe` again. The caller must exit after `Ok`.
///
/// `file` must come from `check_and_download` in this process.
#[cfg(windows)]
pub fn install_and_relaunch(file: &Path, app_exe: &Path) -> io::Result<()> {
    use std::os::windows::process::CommandExt;
    use std::process::{Command, Stdio};

    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    const CREATE_BREAKAWAY_FROM_JOB: u32 = 0x0100_0000;

    let hash = verified_hash(file)?;
    let file = std::path::absolute(file)?;
    let app_exe = existing_app(app_exe)?;
    let not_found = |text| io::Error::new(io::ErrorKind::NotFound, text);
    let windows = std::env::var_os("SystemRoot")
        .ok_or_else(|| not_found("Windows 폴더를 찾을 수 없습니다"))?;
    let powershell = Path::new(&windows).join(r"System32\WindowsPowerShell\v1.0\powershell.exe");

    let start = |flags| {
        // Paths travel in the environment, so they need no quoting.
        Command::new(&powershell)
            .args(["-NoProfile", "-NonInteractive", "-Command", HELPER])
            .env("TIP_UPDATE_FILE", &file)
            .env("TIP_UPDATE_SHA256", to_hex(&hash))
            .env("TIP_UPDATE_APP", &app_exe)
            .env("TIP_UPDATE_PID", std::process::id().to_string())
            // Not the install folder, which the installer has to replace.
            .current_dir(file.parent().unwrap_or(&file))
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(flags)
            .spawn()
    };
    // A job object may end its members with the app; some forbid leaving.
    start(CREATE_NO_WINDOW | CREATE_BREAKAWAY_FROM_JOB).or_else(|_| start(CREATE_NO_WINDOW))?;
    Ok(())
}

/// Starts a helper that waits for this process to exit, installs the update
/// and opens the app again. The caller must exit after `Ok`.
///
/// `file` must come from `check_and_download` in this process.
#[cfg(unix)]
pub fn install_and_relaunch(file: &Path, app_exe: &Path) -> io::Result<()> {
    use std::os::unix::process::CommandExt;
    use std::process::{Command, Stdio};

    let hash = verified_hash(file)?;
    let file = std::path::absolute(file)?;
    let app_exe = existing_app(app_exe)?;
    #[cfg(target_os = "macos")]
    let app = replaceable_bundle(&app_exe).ok_or_else(|| {
        let _ = Command::new("/usr/bin/open").arg(&file).spawn();
        io::Error::new(
            io::ErrorKind::ReadOnlyFilesystem,
            "앱이 있는 폴더를 바꿀 수 없어 설치 파일을 열었습니다. 앱을 종료한 뒤 새 앱을 Applications 폴더로 옮기세요",
        )
    })?;
    #[cfg(not(target_os = "macos"))]
    let app = app_exe;
    Command::new("/bin/sh")
        .args(["-c", HELPER, "tmux-image-paste-update"])
        .args([&file, Path::new(&to_hex(&hash)), &app])
        .arg(std::process::id().to_string())
        .current_dir("/")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        // Signals meant for the app must not end the helper.
        .process_group(0)
        .spawn()?;
    Ok(())
}

/// The app bundle around `program`, unless this user cannot replace it. That is so when the
/// app runs from the disk image or from the hidden copy that macOS makes of quarantined apps.
#[cfg(target_os = "macos")]
fn replaceable_bundle(program: &Path) -> Option<PathBuf> {
    let bundle = program.ancestors().nth(3)?;
    let inside = bundle.extension().is_some_and(|name| name == "app");
    if !inside
        || bundle
            .components()
            .any(|part| part.as_os_str() == "AppTranslocation")
    {
        return None;
    }
    let probe = bundle.with_file_name(format!(".tmux-image-paste-{}", std::process::id()));
    fs::create_dir(&probe).ok()?;
    fs::remove_dir(&probe).ok()?;
    Some(bundle.into())
}

/// Arguments: the disk image, its hash, the app bundle, the process to wait for. The image is
/// checked in a private copy, and the old app comes back if the new one cannot take its place.
#[cfg(target_os = "macos")]
const HELPER: &str = r#"
file=$1 hash=$2 app=$3 caller=$4 n=0
PATH=/usr/bin:/bin:/usr/sbin:/sbin
while kill -0 "$caller" 2>/dev/null && [ $n -lt 300 ]; do sleep 0.1; n=$((n+1)); done
work=$(mktemp -d "$(dirname "$app")/.tmux-image-paste.XXXXXX") && {
    if cp "$file" "$work/update.dmg" &&
        [ "$(shasum -a 256 < "$work/update.dmg" | cut -c1-64)" = "$hash" ] &&
        hdiutil attach -quiet -nobrowse -readonly -mountpoint "$work/image" "$work/update.dmg"
    then
        ditto "$work"/image/*.app "$work/new.app" && copied=1
        hdiutil detach -quiet "$work/image" || hdiutil detach -quiet -force "$work/image"
        if [ "$copied" ] && codesign --verify --deep "$work/new.app" && mv "$app" "$work/old.app"
        then
            mv "$work/new.app" "$app" || mv "$work/old.app" "$app"
        fi
    fi
    # Never delete the only copy of the app.
    [ -d "$app" ] && rm -rf "$work"
}
open "$app"
"#;

/// Arguments: the package, its hash, the program, the process to wait for. Only root can write
/// to the copy that is checked and installed. The app opens again even when the user declines.
/// A `.pkg.tar.zst` (the Arch Linux build) goes to pacman, anything else to apt.
#[cfg(all(unix, not(target_os = "macos")))]
const HELPER: &str = r#"
file=$1 hash=$2 app=$3 caller=$4 n=0
while kill -0 "$caller" 2>/dev/null && [ $n -lt 300 ]; do sleep 0.1; n=$((n+1)); done
pkexec /bin/sh -c '
    set -e
    work=$(mktemp -d)
    trap "rm -rf \"$work\"" EXIT
    case "$1" in
    *.pkg.tar.zst) package="$work/update.pkg.tar.zst" ;;
    *) package="$work/update.deb" ;;
    esac
    cp "$1" "$package"
    chmod 755 "$work"
    chmod 644 "$package"
    [ "$(sha256sum < "$package" | cut -c1-64)" = "$2" ]
    case "$package" in
    *.pkg.tar.zst) pacman -U --noconfirm "$package" ;;
    *) DEBIAN_FRONTEND=noninteractive apt-get install -y -o DPkg::Lock::Timeout=120 "$package" ;;
    esac
' sh "$file" "$hash"
exec "$app"
"#;

/// Holds the file open without write sharing from the hash check until the
/// installer ends. The app is opened again even when the installer is not run.
/// Uses .NET directly: cmdlet modules can fail to load under a PowerShell 7
/// `PSModulePath`.
#[cfg(windows)]
const HELPER: &str = r"
$ErrorActionPreference = 'Stop'
$file = $env:TIP_UPDATE_FILE
$hash = $env:TIP_UPDATE_SHA256
$app = $env:TIP_UPDATE_APP
$caller = [int]$env:TIP_UPDATE_PID
$env:TIP_UPDATE_FILE = $env:TIP_UPDATE_SHA256 = $env:TIP_UPDATE_APP = $env:TIP_UPDATE_PID = $null
try { $null = [Diagnostics.Process]::GetProcessById($caller).WaitForExit(30000) } catch {}
try {
    $lock = [IO.File]::Open($file, 'Open', 'Read', 'Read')
    try {
        $actual = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($lock))
        if ($actual.Replace('-', '') -eq $hash) {
            $info = [Diagnostics.ProcessStartInfo]::new($file, '/S')
            $info.UseShellExecute = $false
            $null = [Diagnostics.Process]::Start($info).WaitForExit(600000)
        }
    } finally { $lock.Dispose() }
} catch {}
$info = [Diagnostics.ProcessStartInfo]::new($app)
$info.UseShellExecute = $false
$info.WorkingDirectory = [IO.Path]::GetDirectoryName($app)
$null = [Diagnostics.Process]::Start($info)
";

#[cfg(test)]
mod tests;
