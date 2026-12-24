//! What the window and the tray say, worked out from the engine's state without any UI.

use std::collections::{HashMap, HashSet, VecDeque};

use jiff::{Timestamp, tz::TimeZone};
use serde::Deserialize;
use serde_json::Value;

pub const MAX_SERVERS: usize = 10;
pub const MAX_LOG_LINES: usize = 5000;
pub const FIRST_PORT: u16 = 18339;

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq, Hash)]
#[serde(rename_all = "lowercase")]
pub enum Phase {
    #[default]
    Off,
    Connecting,
    Connected,
    Error,
}

impl Phase {
    pub fn label(self) -> &'static str {
        match self {
            Phase::Connected => "연결됨",
            Phase::Connecting => "연결 중",
            Phase::Error => "오류",
            Phase::Off => "꺼짐",
        }
    }

    /// A different outline for each state, so color is never the only signal.
    pub fn icon(self) -> &'static str {
        match self {
            Phase::Connected => "status/connected.svg",
            Phase::Connecting => "status/connecting.svg",
            Phase::Error => "status/error.svg",
            Phase::Off => "status/off.svg",
        }
    }
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
pub struct EngineState {
    pub overall: Phase,
    pub counts: Counts,
    pub components: Components,
    pub servers: Vec<Server>,
    pub settings: Settings,
}

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct Counts {
    pub connected: usize,
    pub connecting: usize,
    pub error: usize,
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
pub struct Components {
    pub clipboard: Component,
    pub keys: Component,
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
pub struct Component {
    pub ok: bool,
    #[serde(default)]
    pub code: String,
    #[serde(default)]
    pub message: String,
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
pub struct Server {
    pub id: String,
    pub user: String,
    pub host: String,
    pub ssh_port: u16,
    pub remote_port: u16,
    pub enabled: bool,
    #[serde(default)]
    pub last_connected: Option<String>,
    pub phase: Phase,
    #[serde(default)]
    pub error: Option<Fault>,
}

impl Server {
    pub fn target(&self) -> String {
        target(&self.user, &self.host)
    }
}

pub fn target(user: &str, host: &str) -> String {
    if user.is_empty() {
        host.to_string()
    } else {
        format!("{user}@{host}")
    }
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
pub struct Fault {
    pub code: String,
    #[serde(default)]
    pub message: String,
    #[serde(default)]
    pub detail: Value,
}

impl Fault {
    fn detail(&self, name: &str) -> Option<&str> {
        self.detail
            .get(name)
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|text| !text.is_empty())
    }
}

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum ThemeChoice {
    #[default]
    System,
    Light,
    Dark,
}

impl ThemeChoice {
    pub const ALL: [Self; 3] = [Self::System, Self::Light, Self::Dark];

    pub fn label(self) -> &'static str {
        match self {
            Self::System => "시스템",
            Self::Light => "라이트",
            Self::Dark => "다크",
        }
    }

    pub fn key(self) -> &'static str {
        match self {
            Self::System => "system",
            Self::Light => "light",
            Self::Dark => "dark",
        }
    }
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
pub struct Settings {
    pub autostart: bool,
    pub autoconnect: bool,
    pub theme: ThemeChoice,
    pub update_check: bool,
    pub local_port: u16,
}

/// The engine process as this window sees it.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub enum Engine {
    #[default]
    Starting,
    Running,
    Down(String),
}

pub fn overall(state: Option<&EngineState>, engine: &Engine) -> Phase {
    match (engine, state) {
        (Engine::Down(_), _) => Phase::Error,
        (Engine::Starting, _) | (_, None) => Phase::Connecting,
        (_, Some(state)) if !state.problems().is_empty() => Phase::Error,
        (_, Some(state)) => state.overall,
    }
}

pub fn overall_label(state: Option<&EngineState>, engine: &Engine) -> &'static str {
    match (engine, overall(state, engine)) {
        (Engine::Starting, _) => "준비 중",
        (_, Phase::Connected) => "정상",
        (_, phase) => phase.label(),
    }
}

/// "3대 연결됨, 1대 오류", or why there is nothing to count.
pub fn summary(state: Option<&EngineState>, engine: &Engine) -> String {
    let state = match (engine, state) {
        (Engine::Down(_), _) => return "엔진이 멈춤".into(),
        (Engine::Starting, _) | (_, None) => return "시작하는 중".into(),
        (_, Some(state)) => state,
    };
    let counts = state.counts;
    let parts: Vec<_> = [
        (counts.connected, "연결됨"),
        (counts.connecting, "연결 중"),
        (counts.error, "오류"),
    ]
    .into_iter()
    .filter(|(count, _)| *count > 0)
    .map(|(count, name)| format!("{count}대 {name}"))
    .collect();
    match (parts.is_empty(), state.servers.is_empty()) {
        (false, _) => parts.join(", "),
        (true, true) => "저장된 서버 없음".into(),
        (true, false) => "모두 꺼짐".into(),
    }
}

/// The shortcut that pastes an image. Wayland lets no program watch the keyboard.
pub const PASTE_KEY: &str = if cfg!(target_os = "macos") {
    "⌘V"
} else if cfg!(target_os = "linux") {
    "Ctrl+Shift+V"
} else {
    "Ctrl+V"
};

pub fn tray_text(state: Option<&EngineState>, engine: &Engine) -> String {
    let summary = summary(state, engine);
    let problem = state
        .filter(|_| *engine == Engine::Running)
        .and_then(|state| state.problems().into_iter().next());
    match problem {
        Some(problem) => format!("PC 문제: {}\n{summary}", problem.short),
        None => summary,
    }
}

/// What a button on a PC problem does.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Fix {
    Restart(&'static str),
    ChangePort,
    OpenAccessibility,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Problem {
    pub component: &'static str,
    pub short: &'static str,
    pub title: String,
    pub body: String,
    pub fix: Fix,
}

impl EngineState {
    /// Faults on this PC. They stop pasting whatever the servers say.
    pub fn problems(&self) -> Vec<Problem> {
        [
            ("clipboard", &self.components.clipboard),
            ("keys", &self.components.keys),
        ]
        .into_iter()
        .filter(|(_, component)| !component.ok)
        .map(|(name, component)| self.problem(name, component))
        .collect()
    }

    fn problem(&self, name: &'static str, component: &Component) -> Problem {
        let (short, title, body, fix) = match component.code.as_str() {
            "port_in_use" => (
                "터널 포트 사용 중",
                format!(
                    "PC 터널 포트 {}을 다른 프로그램이 쓰고 있습니다",
                    self.settings.local_port
                ),
                "설정에서 비어 있는 포트로 바꾸면 다시 연결합니다.".to_string(),
                Fix::ChangePort,
            ),
            "accessibility_required" => (
                "손쉬운 사용 권한 필요",
                "단축키를 감지하려면 손쉬운 사용 권한이 필요합니다".to_string(),
                "권한을 허용하면 자동으로 정상 상태로 바뀝니다.".to_string(),
                Fix::OpenAccessibility,
            ),
            _ if name == "keys" => (
                "단축키 도우미가 멈춤",
                "단축키 도우미가 멈췄습니다".to_string(),
                format!("다시 시작할 때까지 {PASTE_KEY} 대신 F12로 이미지를 붙여넣으세요."),
                Fix::Restart("keys"),
            ),
            _ => (
                "클립보드 서비스가 멈춤",
                "클립보드 서비스가 멈췄습니다".to_string(),
                "서버가 연결되어 있어도 이미지를 붙여넣을 수 없습니다.".to_string(),
                Fix::Restart("clipboard"),
            ),
        };
        Problem {
            component: name,
            short,
            title,
            body,
            fix,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum GuideAction {
    None,
    SshKey,
    TrustHost(String),
}

/// How to solve one server's error.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Guide {
    pub summary: String,
    pub steps: Vec<String>,
    /// A command to run or a value to look for, shown in a fixed-width box.
    pub code_block: Option<String>,
    pub action: GuideAction,
}

pub fn guide(server: &Server, servers: &[Server]) -> Option<Guide> {
    let fault = server.error.as_ref()?;
    let mut code_block = None;
    let mut action = GuideAction::None;
    let (summary, steps): (&str, Vec<String>) = match fault.code.as_str() {
        "auth_failed" => {
            action = GuideAction::SshKey;
            (
                "SSH key로 로그인할 수 없습니다",
                vec![
                    "이 앱은 비밀번호를 쓰지 않습니다. 서버에 공개 key를 한 번 등록해야 합니다."
                        .into(),
                ],
            )
        }
        "host_key_unknown" => match fault.detail("fingerprint") {
            Some(fingerprint) => {
                action = GuideAction::TrustHost(fingerprint.into());
                (
                    "처음 연결하는 서버입니다. fingerprint를 확인하세요",
                    vec![
                        "아래 fingerprint가 서버의 것과 같은지 확인한 뒤 등록하세요. 등록하면 바로 연결합니다."
                            .into(),
                    ],
                )
            }
            None => (
                "처음 연결하는 서버입니다. fingerprint를 확인하세요",
                vec![
                    "fingerprint를 받지 못했습니다. 터미널에서 ssh로 한 번 접속해 등록하세요."
                        .into(),
                ],
            ),
        },
        "host_key_changed" => {
            let host = match server.ssh_port {
                0 | 22 => server.host.clone(),
                port => format!("\"[{}]:{port}\"", server.host),
            };
            code_block = Some(format!("ssh-keygen -R {host}"));
            (
                "서버의 host key가 바뀌었습니다",
                vec![
                    "서버를 다시 설치했을 수도 있지만, 다른 컴퓨터가 서버인 척하는 공격일 수도 있습니다."
                        .into(),
                    "먼저 서버 관리자에게 host key를 바꿨는지 확인하세요."
                        .into(),
                    "정상적인 변경이 확실할 때만 아래 명령으로 이전 key를 지우고 다시 연결하세요."
                        .into(),
                ],
            )
        }
        "unreachable" => (
            "서버에 연결할 수 없습니다",
            vec![
                "서버가 켜져 있고 주소와 SSH 포트가 맞는지 확인하세요.".into(),
                "회사나 집 밖이라면 VPN이 연결되어 있는지 확인하세요.".into(),
                "터미널에서 ssh로 접속되는지 확인하세요.".into(),
            ],
        ),
        "unsupported_platform" => (
            "지원하지 않는 서버입니다",
            vec!["CPU가 x86-64 또는 ARM64인 Linux 서버만 지원합니다.".into()],
        ),
        "tmux_missing" => (
            "서버에 tmux가 없습니다",
            vec![
                "서버에 tmux를 설치한 뒤 다시 연결하세요. Ubuntu와 Debian에서는 아래 명령을 씁니다."
                    .into(),
            ],
        ),
        "f12_conflict" => {
            code_block = fault.detail("binding").map(str::to_string);
            (
                "tmux의 F12를 다른 기능이 쓰고 있습니다",
                vec![
                    "이 앱은 기존 tmux 설정을 덮어쓰지 않습니다.".into(),
                    "서버의 tmux 설정에서 F12 binding을 지우거나 다른 키로 옮긴 뒤 다시 연결하세요."
                        .into(),
                ],
            )
        }
        "duplicate_account" => {
            let twin = fault.detail("server").unwrap_or("다른 항목");
            let twin = servers
                .iter()
                .find(|other| other.id == twin)
                .map_or_else(|| twin.to_string(), Server::target);
            (
                "이미 저장된 서버와 같은 계정입니다",
                vec![format!(
                    "{twin}과 주소만 다르고 같은 서버의 같은 계정입니다. 둘 중 하나를 삭제하세요."
                )],
            )
        }
        "ports_exhausted" => (
            "서버에 비어 있는 터널 포트가 없습니다",
            vec![
                "서버 수정에서 다른 터널 포트를 지정하세요. 1024–65535에서 고를 수 있습니다."
                    .into(),
            ],
        ),
        "install_failed" => (
            "서버에 구성 요소를 설치하지 못했습니다",
            vec![
                "홈 폴더에 빈 공간과 쓰기 권한이 있는지 확인하세요.".into(),
                "자세한 원인은 로그에 있습니다.".into(),
            ],
        ),
        "unknown" => (
            "알 수 없는 오류가 생겼습니다",
            vec!["로그에서 자세한 원인을 확인한 뒤 다시 연결하세요.".into()],
        ),
        _ => (
            if fault.message.is_empty() {
                "알 수 없는 오류가 생겼습니다"
            } else {
                &fault.message
            },
            vec!["로그에서 자세한 원인을 확인한 뒤 다시 연결하세요.".into()],
        ),
    };
    if fault.code == "tmux_missing" {
        code_block = Some("sudo apt install tmux".into());
    }
    Some(Guide {
        summary: summary.into(),
        steps,
        code_block,
        action,
    })
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Field {
    User,
    Host,
    SshPort,
    RemotePort,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FieldError {
    pub field: Field,
    pub message: String,
}

impl FieldError {
    pub fn new(field: Field, message: impl Into<String>) -> Self {
        Self {
            field,
            message: message.into(),
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Target {
    pub user: Option<String>,
    pub host: String,
    pub port: Option<u16>,
}

/// Reads `host`, `user@host` or `user@host:22`.
pub fn parse_target(text: &str) -> Result<Target, FieldError> {
    let text = text.trim();
    let text = text.strip_prefix("ssh://").unwrap_or(text);
    let text = text.strip_prefix("ssh ").unwrap_or(text).trim();
    let (user, rest) = match text.rsplit_once('@') {
        Some((user, rest)) => (Some(user), rest),
        None => (None, text),
    };
    if rest.starts_with('[') || rest.matches(':').count() > 1 {
        return Err(FieldError::new(
            Field::Host,
            "IPv6 주소는 직접 쓸 수 없습니다. SSH alias로 등록해 주세요.",
        ));
    }
    if let Some(user) = user
        && (user.is_empty() || !valid_user(user))
    {
        return Err(bad_user());
    }
    let (host, port) = match rest.split_once(':') {
        Some((host, port)) => (host, Some(parse_port(port, 1, Field::SshPort)?)),
        None => (rest, None),
    };
    if host.is_empty() {
        return Err(FieldError::new(
            Field::Host,
            "서버 주소나 SSH alias를 입력하세요.",
        ));
    }
    if !valid_host(host) {
        return Err(FieldError::new(
            Field::Host,
            "영문, 숫자, 마침표, 밑줄, 하이픈만 쓸 수 있습니다.",
        ));
    }
    Ok(Target {
        user: user.map(str::to_string),
        host: host.to_string(),
        port,
    })
}

fn bad_user() -> FieldError {
    FieldError::new(Field::User, "사용자 이름에 쓸 수 없는 문자가 있습니다.")
}

fn valid_host(host: &str) -> bool {
    host.len() <= 255
        && host.starts_with(|c: char| c.is_ascii_alphanumeric())
        && host
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || "._-".contains(c))
}

fn valid_user(user: &str) -> bool {
    user.len() <= 64
        && user.starts_with(|c: char| c.is_ascii_alphanumeric() || c == '_')
        && user
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || "._+-".contains(c))
}

pub fn parse_port(text: &str, low: u16, field: Field) -> Result<u16, FieldError> {
    let text = text.trim();
    // u16 parsing alone would accept "+22".
    text.bytes()
        .all(|byte| byte.is_ascii_digit())
        .then(|| text.parse::<u16>().ok())
        .flatten()
        .filter(|port| *port >= low)
        .ok_or_else(|| FieldError::new(field, format!("{low}–65535 사이의 숫자를 입력하세요.")))
}

/// The form exactly as typed.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Draft {
    pub user: String,
    pub host: String,
    pub ssh_port: String,
    pub remote_port: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ServerInput {
    pub user: String,
    pub host: String,
    pub ssh_port: u16,
    pub remote_port: Option<u16>,
}

impl Draft {
    pub fn validate(&self) -> Result<ServerInput, Vec<FieldError>> {
        let mut errors = Vec::new();
        let mut user = self.user.trim().to_string();
        if !user.is_empty() && !valid_user(&user) {
            errors.push(bad_user());
        }
        let mut pasted_port = None;
        let host = match parse_target(&self.host) {
            Ok(target) => {
                user = target.user.unwrap_or(user);
                pasted_port = target.port;
                target.host
            }
            // Everything in the host box is reported there, where the user typed it.
            Err(error) => {
                errors.push(FieldError::new(Field::Host, error.message));
                String::new()
            }
        };
        let mut port = |text: &str, low, field| {
            if text.trim().is_empty() {
                return None;
            }
            parse_port(text, low, field)
                .map_err(|error| errors.push(error))
                .ok()
        };
        let ssh_port = port(&self.ssh_port, 1, Field::SshPort);
        let remote_port = port(&self.remote_port, 1024, Field::RemotePort);
        if errors.is_empty() {
            Ok(ServerInput {
                user,
                host,
                ssh_port: pasted_port.or(ssh_port).unwrap_or(0),
                remote_port,
            })
        } else {
            Err(errors)
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Alert {
    pub title: String,
    pub body: String,
}

/// Turns failures into notifications, once until the failure is over.
#[derive(Debug, Default)]
pub struct Alerts {
    open: HashSet<String>,
}

impl Alerts {
    pub fn update(&mut self, state: &EngineState) -> Vec<Alert> {
        let mut alerts = Vec::new();
        for server in &state.servers {
            match server.phase {
                Phase::Error if self.open.insert(server.id.clone()) => alerts.push(Alert {
                    title: format!("{} 연결 오류", server.host),
                    body: guide(server, &state.servers)
                        .map_or_else(|| "로그를 확인하세요.".into(), |guide| guide.summary),
                }),
                Phase::Connected | Phase::Off => {
                    self.open.remove(&server.id);
                }
                // A retry in progress is still the same failure.
                Phase::Error | Phase::Connecting => {}
            }
        }
        let problems = state.problems();
        for name in ["clipboard", "keys"] {
            match problems.iter().find(|problem| problem.component == name) {
                Some(problem) if self.open.insert(name.into()) => alerts.push(Alert {
                    title: problem.title.clone(),
                    body: problem.body.clone(),
                }),
                Some(_) => {}
                None => {
                    self.open.remove(name);
                }
            }
        }
        alerts
    }
}

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Level {
    #[default]
    Info,
    Warn,
    Error,
}

#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
pub struct LogLine {
    pub n: u64,
    pub ts: String,
    #[serde(default)]
    pub level: Level,
    #[serde(default)]
    pub server: String,
    pub text: String,
}

impl LogLine {
    pub fn format(&self, name: &impl Fn(&str) -> Option<String>, zone: &TimeZone) -> String {
        let time = self.ts.parse::<Timestamp>().map_or_else(
            |_| self.ts.clone(),
            |ts| {
                ts.to_zoned_datetime(zone.clone())
                    .strftime("%m-%d %H:%M:%S")
                    .to_string()
            },
        );
        let level = match self.level {
            Level::Info => "정보",
            Level::Warn => "경고",
            Level::Error => "오류",
        };
        let text = self.text.lines().collect::<Vec<_>>().join(" ");
        let server = match self.server.as_str() {
            "" => String::new(),
            id => name(id).unwrap_or_else(|| "삭제된 서버".into()),
        };
        // A server's own tab passes an empty name instead of repeating it on every line.
        if server.is_empty() {
            format!("{time}  {level}  {text}")
        } else {
            format!("{time}  {level}  {server}  {text}")
        }
    }
}

#[derive(Debug, Default)]
pub struct LogBuffer {
    lines: VecDeque<LogLine>,
    dropped: u64,
    seen_before: Option<String>,
    /// Position after the newest error of each server.
    errors: HashMap<String, u64>,
}

impl LogBuffer {
    pub fn push(&mut self, lines: Vec<LogLine>) {
        for line in lines {
            if self.is_repeat(&line) {
                continue;
            }
            if line.level == Level::Error {
                self.errors.insert(line.server.clone(), self.end() + 1);
            }
            self.lines.push_back(line);
            if self.lines.len() > MAX_LOG_LINES {
                self.lines.pop_front();
                self.dropped += 1;
            }
        }
    }

    /// The next engine numbers its lines from 1, so numbers stop identifying them.
    pub fn engine_restarted(&mut self) {
        self.seen_before = self.lines.back().map(|line| line.ts.clone());
    }

    fn is_repeat(&self, line: &LogLine) -> bool {
        let Some(last) = &self.seen_before else {
            return false;
        };
        line.ts < *last
            || line.ts == *last
                && self
                    .lines
                    .iter()
                    .rev()
                    .take_while(|old| old.ts == *last)
                    .any(|old| old.text == line.text && old.server == line.server)
    }

    /// How many lines have left the front so far.
    pub fn dropped(&self) -> u64 {
        self.dropped
    }

    /// Position after the newest line, counting dropped lines too.
    pub fn end(&self) -> u64 {
        self.dropped + self.lines.len() as u64
    }

    /// Lines at or after `position`, in the numbering of [`Self::end`].
    pub fn since(&self, position: u64) -> impl Iterator<Item = &LogLine> {
        self.lines
            .iter()
            .skip(position.saturating_sub(self.dropped) as usize)
    }

    /// Position after the newest error of a server, or of anything for the "all" tab.
    fn newest_error(&self, tab: &str) -> u64 {
        if tab == ALL_LOGS {
            self.errors.values().copied().max().unwrap_or_default()
        } else {
            self.errors.get(tab).copied().unwrap_or_default()
        }
    }
}

/// The tab with every line, and the only one with lines that belong to no server.
pub const ALL_LOGS: &str = "";

/// Which log tab is open and what the user has seen in the others.
#[derive(Debug, Default)]
pub struct LogTabs {
    /// A server id or [`ALL_LOGS`].
    active: String,
    seen: HashMap<String, u64>,
}

impl LogTabs {
    pub fn active(&self) -> &str {
        &self.active
    }

    /// Ignores servers that are gone, so a late click cannot open an empty tab.
    pub fn open(&mut self, id: &str, servers: &[Server]) {
        if id == ALL_LOGS || servers.iter().any(|server| server.id == id) {
            self.active = id.to_string();
        }
    }

    /// Closes the tabs of deleted servers.
    pub fn sync(&mut self, servers: &[Server]) {
        let known = |id: &str| id == ALL_LOGS || servers.iter().any(|server| server.id == id);
        self.seen.retain(|id, _| known(id));
        if !known(&self.active) {
            self.active = ALL_LOGS.into();
        }
    }

    /// The user is looking at the open tab. Returns whether that cleared its mark.
    pub fn view(&mut self, logs: &LogBuffer) -> bool {
        let marked = self.has_new_error(&self.active, logs);
        self.seen.insert(self.active.clone(), logs.end());
        marked
    }

    pub fn has_new_error(&self, id: &str, logs: &LogBuffer) -> bool {
        logs.newest_error(id) > self.seen.get(id).copied().unwrap_or_default()
    }
}

/// Host names for the tabs, with the user where two servers share a host.
pub fn log_tab_names(servers: &[Server]) -> Vec<String> {
    servers
        .iter()
        .map(|server| {
            let shared = servers
                .iter()
                .any(|other| other.id != server.id && other.host == server.host);
            if shared {
                server.target()
            } else {
                server.host.clone()
            }
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn state(phases: &[&str]) -> EngineState {
        let servers: Vec<_> = phases
            .iter()
            .enumerate()
            .map(|(ix, phase)| {
                json!({
                    "id": format!("0000000{ix}"), "user": "kim", "host": format!("host{ix}"),
                    "ssh_port": 0, "remote_port": 18339 + ix, "enabled": *phase != "off",
                    "last_connected": null, "phase": phase,
                    "error": (*phase == "error").then(|| json!({
                        "code": "unreachable", "message": "연결 실패", "detail": {}
                    })),
                })
            })
            .collect();
        let count = |name: &str| phases.iter().filter(|phase| **phase == name).count();
        let overall = ["error", "connecting", "connected"]
            .into_iter()
            .find(|name| count(name) > 0)
            .unwrap_or("off");
        serde_json::from_value(json!({
            "version": "0.3.0", "overall": overall,
            "counts": {
                "connected": count("connected"), "connecting": count("connecting"),
                "error": count("error"), "off": count("off"),
            },
            "components": {
                "clipboard": {"ok": true, "code": "", "message": ""},
                "keys": {"ok": true, "code": "", "message": ""},
            },
            "servers": servers,
            "settings": {
                "autostart": true, "autoconnect": true, "theme": "system",
                "update_check": true, "local_port": 18339,
            },
        }))
        .unwrap()
    }

    fn fault(code: &str, detail: serde_json::Value) -> Fault {
        Fault {
            code: code.into(),
            message: "엔진 설명".into(),
            detail,
        }
    }

    #[test]
    fn splits_a_pasted_target() {
        let target = parse_target(" minji@devserver:22 ").unwrap();
        assert_eq!(target.user.as_deref(), Some("minji"));
        assert_eq!(target.host, "devserver");
        assert_eq!(target.port, Some(22));

        let alias = parse_target("build-server").unwrap();
        assert_eq!((alias.user, alias.port), (None, None));
        assert_eq!(
            parse_target("ssh kim@nas").unwrap(),
            parse_target("kim@nas").unwrap()
        );
        assert_eq!(
            parse_target("ssh://kim@nas:2222").unwrap(),
            parse_target("kim@nas:2222").unwrap()
        );
    }

    #[test]
    fn rejects_ipv6_bad_ports_and_option_like_hosts() {
        for text in ["fe80::1", "[::1]:22", "kim@[fe80::1]"] {
            assert!(parse_target(text).unwrap_err().message.contains("IPv6"));
        }
        for text in ["nas:0", "nas:65536", "nas:ssh", "nas:", "nas:-1", "nas:+22"] {
            assert_eq!(
                parse_target(text).unwrap_err().field,
                Field::SshPort,
                "{text}"
            );
        }
        for text in ["", "-oProxyCommand=x", "a;b", "a b", "nas/etc", "한글"] {
            assert_eq!(parse_target(text).unwrap_err().field, Field::Host, "{text}");
        }
        for text in ["-l@nas", "a b@nas", "$(id)@nas", "@nas"] {
            assert_eq!(parse_target(text).unwrap_err().field, Field::User, "{text}");
        }
    }

    #[test]
    fn validates_each_form_field() {
        let form = |user: &str, host: &str, ssh: &str, tunnel: &str| Draft {
            user: user.into(),
            host: host.into(),
            ssh_port: ssh.into(),
            remote_port: tunnel.into(),
        };
        let valid = form("", "nas", "", "").validate().unwrap();
        assert_eq!((valid.ssh_port, valid.remote_port), (0, None));
        let valid = form("kim", "nas", "2222", "18400").validate().unwrap();
        assert_eq!((valid.ssh_port, valid.remote_port), (2222, Some(18400)));
        // The host box may still hold a whole target when the form is submitted.
        let valid = form("", "kim@nas:2222", "", "").validate().unwrap();
        assert_eq!(
            (valid.user.as_str(), valid.host.as_str(), valid.ssh_port),
            ("kim", "nas", 2222)
        );

        let errors = form("a b", "-x", "70000", "80").validate().unwrap_err();
        let fields: Vec<_> = errors.iter().map(|error| error.field).collect();
        assert_eq!(
            fields,
            [Field::User, Field::Host, Field::SshPort, Field::RemotePort]
        );
    }

    #[test]
    fn every_phase_differs_in_shape_and_text() {
        let phases = [
            Phase::Connected,
            Phase::Connecting,
            Phase::Error,
            Phase::Off,
        ];
        let labels: Vec<_> = phases.iter().map(|phase| phase.label()).collect();
        assert_eq!(labels, ["연결됨", "연결 중", "오류", "꺼짐"]);
        let icons: std::collections::HashSet<_> = phases.iter().map(|phase| phase.icon()).collect();
        assert_eq!(icons.len(), 4);
    }

    #[test]
    fn tray_text_lists_what_matters() {
        let text = |phases: &[&str]| tray_text(Some(&state(phases)), &Engine::Running);
        assert_eq!(
            text(&["connected", "connected", "connected", "error", "off"]),
            "3대 연결됨, 1대 오류"
        );
        assert_eq!(
            text(&["connecting", "connected"]),
            "1대 연결됨, 1대 연결 중"
        );
        assert_eq!(text(&["off", "off"]), "모두 꺼짐");
        assert_eq!(text(&[]), "저장된 서버 없음");
        assert_eq!(tray_text(None, &Engine::Starting), "시작하는 중");
        assert_eq!(
            tray_text(Some(&state(&["connected"])), &Engine::Down("x".into())),
            "엔진이 멈춤"
        );
    }

    #[test]
    fn a_broken_component_outranks_connected_servers() {
        let mut state = state(&["connected", "connected"]);
        state.components.keys = Component {
            ok: false,
            code: "keys_failed".into(),
            message: "도우미 종료".into(),
        };
        assert_eq!(overall(Some(&state), &Engine::Running), Phase::Error);
        assert_eq!(
            tray_text(Some(&state), &Engine::Running),
            "PC 문제: 단축키 도우미가 멈춤\n2대 연결됨"
        );
        let problems = state.problems();
        assert_eq!(problems.len(), 1);
        assert_eq!(problems[0].fix, Fix::Restart("keys"));
        assert!(problems[0].body.contains("F12"));
    }

    #[test]
    fn component_problems_offer_the_right_fix() {
        let fix = |code: &str| {
            let mut state = state(&[]);
            state.components.clipboard = Component {
                ok: false,
                code: code.into(),
                message: String::new(),
            };
            state.problems()[0].fix.clone()
        };
        assert_eq!(fix("port_in_use"), Fix::ChangePort);
        assert_eq!(fix("clipboard_failed"), Fix::Restart("clipboard"));
        assert_eq!(fix("accessibility_required"), Fix::OpenAccessibility);
        assert_eq!(fix("something_new"), Fix::Restart("clipboard"));
    }

    #[test]
    fn every_error_code_has_korean_guidance() {
        let mut state = state(&["error"]);
        let codes = [
            "auth_failed",
            "host_key_unknown",
            "host_key_changed",
            "unreachable",
            "unsupported_platform",
            "tmux_missing",
            "f12_conflict",
            "duplicate_account",
            "ports_exhausted",
            "install_failed",
            "unknown",
        ];
        let mut titles = std::collections::HashSet::new();
        for code in codes {
            state.servers[0].error = Some(fault(code, json!({})));
            let guide = guide(&state.servers[0], &state.servers).unwrap();
            assert!(
                !guide.summary.is_empty() && !guide.steps.is_empty(),
                "{code}"
            );
            titles.insert(guide.summary);
        }
        assert_eq!(titles.len(), codes.len());

        state.servers[0].error = Some(fault("brand_new_code", json!(null)));
        let guide = guide(&state.servers[0], &state.servers).unwrap();
        assert_eq!(guide.summary, "엔진 설명");
    }

    #[test]
    fn guidance_uses_the_error_detail() {
        let mut state = state(&["error", "connected"]);
        let with = |state: &mut EngineState, code: &str, detail| {
            state.servers[0].error = Some(fault(code, detail));
            guide(&state.servers[0], &state.servers).unwrap()
        };
        let f12 = with(
            &mut state,
            "f12_conflict",
            json!({"binding": "display-popup"}),
        );
        assert_eq!(f12.code_block.as_deref(), Some("display-popup"));
        let twin = with(
            &mut state,
            "duplicate_account",
            json!({"server": "00000001"}),
        );
        assert!(twin.steps[0].contains("kim@host1"), "{:?}", twin.steps);
        let twin = with(
            &mut state,
            "duplicate_account",
            json!({"server": "nas-alias"}),
        );
        assert!(twin.steps[0].contains("nas-alias"));
        let unknown = with(
            &mut state,
            "host_key_unknown",
            json!({"fingerprint": "SHA256:abc"}),
        );
        assert_eq!(unknown.action, GuideAction::TrustHost("SHA256:abc".into()));
        assert_eq!(
            with(&mut state, "auth_failed", json!({})).action,
            GuideAction::SshKey
        );

        state.servers[0].ssh_port = 2222;
        let changed = with(&mut state, "host_key_changed", json!({}));
        assert_eq!(changed.action, GuideAction::None);
        assert_eq!(
            changed.code_block.as_deref(),
            Some("ssh-keygen -R \"[host0]:2222\"")
        );
    }

    #[test]
    fn trusting_a_host_needs_a_fingerprint() {
        let mut state = state(&["error"]);
        state.servers[0].error = Some(fault("host_key_unknown", json!({})));
        let guide = guide(&state.servers[0], &state.servers).unwrap();
        assert_eq!(guide.action, GuideAction::None);
    }

    #[test]
    fn alerts_once_per_failure() {
        let mut alerts = Alerts::default();
        assert!(
            alerts
                .update(&state(&["connected", "connecting"]))
                .is_empty()
        );
        assert_eq!(alerts.update(&state(&["error", "connecting"])).len(), 1);
        // A retry goes through "connecting" and back to "error".
        assert!(
            alerts
                .update(&state(&["connecting", "connecting"]))
                .is_empty()
        );
        assert!(alerts.update(&state(&["error", "connecting"])).is_empty());
        assert!(
            alerts
                .update(&state(&["connected", "connecting"]))
                .is_empty()
        );
        let again = alerts.update(&state(&["error", "connecting"]));
        assert_eq!(again[0].title, "host0 연결 오류");

        let mut broken = state(&["connected"]);
        broken.components.keys.ok = false;
        broken.components.keys.code = "keys_failed".into();
        assert_eq!(alerts.update(&broken).len(), 1);
        assert!(alerts.update(&broken).is_empty());
    }

    fn line(n: u64, server: &str) -> LogLine {
        LogLine {
            n,
            ts: format!("2026-12-23T06:17:{:02}Z", n % 60),
            level: Level::Info,
            server: server.into(),
            text: format!("줄 {n}"),
        }
    }

    #[test]
    fn keeps_the_last_5000_log_lines() {
        let mut logs = LogBuffer::default();
        logs.push((1..=4000).map(|n| line(n, "")).collect());
        assert_eq!(logs.dropped(), 0);
        logs.push((4001..=6000).map(|n| line(n, "")).collect());
        assert_eq!(logs.since(0).count(), 5000);
        assert_eq!(logs.dropped(), 1000);
        assert_eq!(logs.since(0).next().unwrap().n, 1001);
        assert_eq!(logs.since(0).last().unwrap().n, 6000);
    }

    #[test]
    fn filters_logs_by_server() {
        let mut logs = LogBuffer::default();
        logs.push(vec![line(1, ""), line(2, "a"), line(3, "b"), line(4, "a")]);
        let numbers: Vec<_> = logs
            .since(0)
            .filter(|line| line.server == "a")
            .map(|line| line.n)
            .collect();
        assert_eq!(numbers, [2, 4]);
        assert_eq!(logs.since(0).count(), 4);
    }

    #[test]
    fn a_new_engine_does_not_repeat_old_lines() {
        let mut logs = LogBuffer::default();
        logs.push(vec![line(1, ""), line(2, "")]);
        logs.engine_restarted();
        // The new engine numbers from 1 again and replays what it read from disk.
        let mut fresh = line(3, "");
        fresh.n = 1;
        logs.push(vec![line(1, ""), line(2, ""), fresh]);
        let texts: Vec<_> = logs.since(0).map(|line| line.text.as_str()).collect();
        assert_eq!(texts, ["줄 1", "줄 2", "줄 3"]);
    }

    #[test]
    fn log_lines_read_as_text() {
        let names = |id: &str| (id == "a").then(|| "nas".to_string());
        let zone = jiff::tz::TimeZone::fixed(jiff::tz::offset(9));
        let mut entry = line(5, "a");
        entry.level = Level::Error;
        assert_eq!(
            entry.format(&names, &zone),
            "12-23 15:17:05  오류  nas  줄 5"
        );
        entry.server = String::new();
        entry.ts = "어제".into();
        entry.text = "첫 줄\n둘째 줄".into();
        assert_eq!(entry.format(&names, &zone), "어제  오류  첫 줄 둘째 줄");
        entry.server = "gone".into();
        assert_eq!(
            entry.format(&names, &zone),
            "어제  오류  삭제된 서버  첫 줄 둘째 줄"
        );
    }

    fn log(server: &str, level: Level, n: u64) -> LogLine {
        LogLine {
            n,
            ts: format!("{n:05}"),
            level,
            server: server.into(),
            text: format!("line {n}"),
        }
    }

    #[test]
    fn a_new_error_marks_its_tab_until_viewed() {
        let servers = state(&["error", "connected"]).servers;
        let (a, b) = (servers[0].id.as_str(), servers[1].id.as_str());
        let (mut logs, mut tabs) = (LogBuffer::default(), LogTabs::default());
        logs.push(vec![log(a, Level::Warn, 1), log("", Level::Info, 2)]);
        assert!(!tabs.has_new_error(a, &logs));

        logs.push(vec![log(a, Level::Error, 3)]);
        assert!(tabs.has_new_error(a, &logs) && tabs.has_new_error(ALL_LOGS, &logs));
        assert!(!tabs.has_new_error(b, &logs));
        // Reading "all" does not count as reading the server's own tab.
        assert!(tabs.view(&logs));
        assert!(!tabs.has_new_error(ALL_LOGS, &logs) && tabs.has_new_error(a, &logs));

        tabs.open(a, &servers);
        assert!(tabs.view(&logs) && !tabs.view(&logs));
        assert!(!tabs.has_new_error(a, &logs));
        tabs.open(b, &servers);
        logs.push(vec![log(a, Level::Error, 4)]);
        assert!(tabs.has_new_error(a, &logs));
        // An error of the app itself belongs to "all" only.
        tabs.open(ALL_LOGS, &servers);
        tabs.view(&logs);
        logs.push(vec![log("", Level::Error, 5)]);
        assert!(tabs.has_new_error(ALL_LOGS, &logs) && !tabs.has_new_error(b, &logs));
    }

    #[test]
    fn marks_survive_dropped_lines_and_an_engine_restart() {
        let servers = state(&["error"]).servers;
        let id = servers[0].id.as_str();
        let (mut logs, mut tabs) = (LogBuffer::default(), LogTabs::default());
        tabs.open(id, &servers);
        logs.push((1..=6000).map(|n| log(id, Level::Error, n)).collect());
        tabs.view(&logs);
        logs.engine_restarted();
        logs.push(vec![log(id, Level::Info, 6001)]);
        assert!(!tabs.has_new_error(id, &logs));
        logs.push(vec![log(id, Level::Error, 6002)]);
        assert!(tabs.has_new_error(id, &logs));
    }

    #[test]
    fn deleting_a_server_closes_its_tab() {
        let servers = state(&["error", "off"]).servers;
        let mut tabs = LogTabs::default();
        tabs.open(&servers[1].id, &servers);
        tabs.sync(&servers);
        assert_eq!(tabs.active(), servers[1].id);
        tabs.sync(&servers[..1]);
        assert_eq!(tabs.active(), ALL_LOGS);
        tabs.open(&servers[1].id, &servers[..1]);
        assert_eq!(tabs.active(), ALL_LOGS);
    }

    #[test]
    fn tab_names_tell_twins_apart() {
        let mut servers = state(&["off", "off", "off"]).servers;
        for (server, (user, host)) in
            servers
                .iter_mut()
                .zip([("kim", "nas"), ("lee", "nas"), ("kim", "gpu")])
        {
            server.user = user.into();
            server.host = host.into();
        }
        assert_eq!(log_tab_names(&servers), ["kim@nas", "lee@nas", "gpu"]);
    }
}
