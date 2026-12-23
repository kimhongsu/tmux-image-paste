//! Blocking client for the engine's loopback HTTP API. Call it off the UI thread.

use std::{fmt, io, time::Duration};

use serde::{Deserialize, de::DeserializeOwned};
use serde_json::{Value, json};
use ureq::http::{Method, Request};

use crate::model::{EngineState, LogLine, Server, ServerInput, Settings};

const QUICK: Duration = Duration::from_secs(5);
/// A test or a cleanup runs several ssh commands on the server.
const REMOTE: Duration = Duration::from_secs(120);
/// Stopping the connection, a probe and the removal script each have their own limit.
const CLEANUP: Duration = Duration::from_secs(200);

#[derive(Clone)]
pub struct Client {
    port: u16,
    token: String,
    agent: ureq::Agent,
}

// The token must never reach a log or a panic message.
impl fmt::Debug for Client {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Client(127.0.0.1:{})", self.port)
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ApiError {
    /// Nobody listens on the port.
    Refused,
    Timeout,
    Unauthorized,
    /// The engine understood the request and said no.
    Rejected {
        code: String,
        message: String,
    },
    Protocol(String),
}

impl ApiError {
    pub fn code(&self) -> &str {
        match self {
            Self::Rejected { code, .. } => code,
            _ => "",
        }
    }
}

impl fmt::Display for ApiError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Refused => f.write_str("엔진이 실행 중이 아닙니다."),
            Self::Timeout => f.write_str("엔진이 제때 응답하지 않았습니다."),
            Self::Unauthorized => f.write_str("엔진이 요청을 거부했습니다. 앱을 다시 시작하세요."),
            Self::Rejected { message, .. } => f.write_str(message),
            Self::Protocol(reason) => write!(f, "엔진의 응답을 읽지 못했습니다. ({reason})"),
        }
    }
}

type Result<T> = std::result::Result<T, ApiError>;

#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
pub struct Check {
    pub name: String,
    /// `None` when an earlier step failed, so this one never ran.
    pub ok: Option<bool>,
    #[serde(default)]
    pub code: String,
    #[serde(default)]
    pub message: String,
    #[serde(default)]
    pub detail: serde_json::Value,
}

#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
pub struct SshKey {
    pub exists: bool,
    pub create_command: String,
    pub register_command: String,
}

#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
pub struct Deleted {
    pub cleaned: bool,
    #[serde(default)]
    pub message: String,
}

#[derive(Debug, Deserialize)]
pub struct Logs {
    pub next: u64,
    pub lines: Vec<LogLine>,
}

#[derive(Deserialize)]
struct Checks {
    checks: Vec<Check>,
}

#[derive(Deserialize)]
struct Rejection {
    code: String,
    #[serde(default)]
    message: String,
}

impl Client {
    pub fn new(port: u16, token: &str) -> Self {
        let agent = ureq::Agent::config_builder()
            .http_status_as_error(false)
            // HTTP_PROXY must not send the token to another computer.
            .proxy(None)
            .max_redirects(0)
            .max_idle_connections(0)
            .build()
            .new_agent();
        Self {
            port,
            token: token.to_string(),
            agent,
        }
    }

    pub fn state(&self) -> Result<EngineState> {
        self.get("/state")
    }

    pub fn logs(&self, after: u64) -> Result<Logs> {
        self.get(&format!("/logs?server=&after={after}"))
    }

    pub fn ssh_key(&self) -> Result<SshKey> {
        self.get("/ssh-key")
    }

    pub fn add_server(&self, input: &ServerInput, connect: bool) -> Result<Server> {
        self.post(
            "/servers",
            json!({
                "user": input.user, "host": input.host,
                "ssh_port": input.ssh_port, "connect": connect,
            }),
        )
    }

    pub fn update_server(&self, id: &str, input: &ServerInput) -> Result<Server> {
        let mut body = json!({
            "user": input.user, "host": input.host, "ssh_port": input.ssh_port,
        });
        if let Some(port) = input.remote_port {
            body["remote_port"] = port.into();
        }
        self.send(Method::PATCH, &format!("/servers/{id}"), Some(body), QUICK)
    }

    pub fn delete_server(&self, id: &str, cleanup: bool) -> Result<Deleted> {
        let path = format!("/servers/{id}?cleanup={}", u8::from(cleanup));
        self.send(Method::DELETE, &path, None, CLEANUP)
    }

    pub fn set_connected(&self, id: &str, connect: bool) -> Result<()> {
        let action = if connect { "connect" } else { "disconnect" };
        self.command(&format!("/servers/{id}/{action}"), json!({}))
    }

    pub fn set_all_connected(&self, connect: bool) -> Result<()> {
        self.command(
            if connect {
                "/connect-all"
            } else {
                "/disconnect-all"
            },
            json!({}),
        )
    }

    pub fn trust_host(&self, id: &str, fingerprint: &str) -> Result<()> {
        self.command(
            &format!("/servers/{id}/trust-host"),
            json!({"fingerprint": fingerprint}),
        )
    }

    pub fn test(&self, input: &ServerInput) -> Result<Vec<Check>> {
        let body = json!({
            "user": input.user, "host": input.host, "ssh_port": input.ssh_port,
        });
        self.send::<Checks>(Method::POST, "/test", Some(body), REMOTE)
            .map(|answer| answer.checks)
    }

    pub fn change_settings(&self, changes: Value) -> Result<Settings> {
        self.send(Method::PATCH, "/settings", Some(changes), QUICK)
    }

    pub fn restart_component(&self, name: &str) -> Result<()> {
        self.command(&format!("/components/{name}/restart"), json!({}))
    }

    pub fn quit(&self) -> Result<()> {
        self.command("/quit", json!({}))
    }

    fn get<T: DeserializeOwned>(&self, path: &str) -> Result<T> {
        self.send(Method::GET, path, None, QUICK)
    }

    fn post<T: DeserializeOwned>(&self, path: &str, body: Value) -> Result<T> {
        self.send(Method::POST, path, Some(body), QUICK)
    }

    fn command(&self, path: &str, body: Value) -> Result<()> {
        self.post::<Value>(path, body).map(drop)
    }

    fn send<T: DeserializeOwned>(
        &self,
        method: Method,
        path: &str,
        body: Option<Value>,
        limit: Duration,
    ) -> Result<T> {
        let request = Request::builder()
            .method(method)
            .uri(format!("http://127.0.0.1:{}{path}", self.port))
            .header("Authorization", format!("Bearer {}", self.token));
        let invalid = |error: ureq::http::Error| ApiError::Protocol(error.to_string());
        let answer = match body {
            Some(body) => {
                let request = request
                    .header("Content-Type", "application/json; charset=utf-8")
                    .body(body.to_string())
                    .map_err(invalid)?;
                self.run(request, limit)
            }
            None => self.run(request.body(()).map_err(invalid)?, limit),
        };
        let mut answer = answer.map_err(transport_error)?;
        let status = answer.status().as_u16();
        let text = answer
            .body_mut()
            .read_to_string()
            .map_err(transport_error)?;
        match status {
            200..=299 => serde_json::from_str(&text)
                // The parser quotes no input, so this cannot leak what the engine sent.
                .map_err(|error| ApiError::Protocol(error.to_string())),
            401 => Err(ApiError::Unauthorized),
            _ => Err(serde_json::from_str::<Rejection>(&text).map_or_else(
                |_| ApiError::Protocol(format!("HTTP {status}")),
                |rejection| ApiError::Rejected {
                    message: if rejection.message.is_empty() {
                        format!("요청을 처리하지 못했습니다. ({})", rejection.code)
                    } else {
                        rejection.message
                    },
                    code: rejection.code,
                },
            )),
        }
    }

    fn run(
        &self,
        request: Request<impl ureq::AsSendBody>,
        limit: Duration,
    ) -> std::result::Result<ureq::http::Response<ureq::Body>, ureq::Error> {
        let request = self
            .agent
            .configure_request(request)
            .timeout_global(Some(limit))
            .build();
        self.agent.run(request)
    }
}

fn transport_error(error: ureq::Error) -> ApiError {
    match error {
        ureq::Error::Timeout(_) => ApiError::Timeout,
        ureq::Error::ConnectionFailed => ApiError::Refused,
        ureq::Error::Io(error) => match error.kind() {
            io::ErrorKind::TimedOut | io::ErrorKind::WouldBlock => ApiError::Timeout,
            _ => ApiError::Refused,
        },
        error => ApiError::Protocol(error.to_string()),
    }
}

/// A scripted engine on a real loopback socket.
#[cfg(test)]
pub mod fake {
    use std::{
        io::{Read, Write},
        net::TcpListener,
        sync::{Arc, Mutex, mpsc},
        thread,
    };

    pub const TOKEN: &str = "secret-token";
    pub const STATE: &str = r#"{"version":"0.3.0","overall":"off","counts":{},
        "components":{"clipboard":{"ok":true},"keys":{"ok":true}},"servers":[],
        "settings":{"autostart":true,"autoconnect":true,"theme":"dark","update_check":true,
        "local_port":18339}}"#;

    pub struct Engine {
        pub port: u16,
        pub requests: Arc<Mutex<Vec<String>>>,
        stop: mpsc::Sender<()>,
    }

    impl Engine {
        /// `answer` maps "METHOD /path" to a status and a body.
        pub fn start(answer: impl Fn(&str) -> (u16, String) + Send + 'static) -> Self {
            let listener = TcpListener::bind("127.0.0.1:0").unwrap();
            let port = listener.local_addr().unwrap().port();
            let requests = Arc::new(Mutex::new(Vec::new()));
            let (stop, stopped) = mpsc::channel();
            let seen = requests.clone();
            thread::spawn(move || {
                for stream in listener.incoming() {
                    if stopped.try_recv() != Err(mpsc::TryRecvError::Empty) {
                        return;
                    }
                    let mut stream = stream.unwrap();
                    let request = read_request(&mut stream);
                    let line = request.lines().next().unwrap_or_default().to_string();
                    let line = line.trim_end_matches(" HTTP/1.1");
                    let (status, body) = if request
                        .contains(&format!("authorization: Bearer {TOKEN}"))
                        || request.contains(&format!("Authorization: Bearer {TOKEN}"))
                    {
                        answer(line)
                    } else {
                        (401, r#"{"code":"unauthorized","message":""}"#.into())
                    };
                    seen.lock().unwrap().push(request);
                    let _ = write!(
                        stream,
                        "HTTP/1.1 {status} X\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                        body.len()
                    );
                }
            });
            Self {
                port,
                requests,
                stop,
            }
        }

        pub fn stop(&self) {
            let _ = self.stop.send(());
            let _ = std::net::TcpStream::connect(("127.0.0.1", self.port));
        }
    }

    fn read_request(stream: &mut impl Read) -> String {
        let mut data = Vec::new();
        let mut buffer = [0; 4096];
        loop {
            let text = String::from_utf8_lossy(&data).into_owned();
            if let Some((head, body)) = text.split_once("\r\n\r\n") {
                let length = head
                    .lines()
                    .filter_map(|line| line.split_once(": "))
                    .find(|(name, _)| name.eq_ignore_ascii_case("content-length"))
                    .map_or(0, |(_, value)| value.parse().unwrap());
                if body.len() >= length {
                    return text;
                }
            }
            match stream.read(&mut buffer) {
                Ok(0) | Err(_) => return text,
                Ok(count) => data.extend_from_slice(&buffer[..count]),
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{fake::TOKEN, *};
    use crate::model::ThemeChoice;

    fn input() -> ServerInput {
        ServerInput {
            user: "kim".into(),
            host: "nas".into(),
            ssh_port: 0,
            remote_port: None,
        }
    }

    #[test]
    fn sends_the_token_and_reads_the_state() {
        let engine = fake::Engine::start(|line| {
            assert_eq!(line, "GET /state");
            (200, fake::STATE.into())
        });
        let state = Client::new(engine.port, TOKEN).state().unwrap();
        assert_eq!(state.settings.theme, ThemeChoice::Dark);
        engine.stop();
    }

    #[test]
    fn a_wrong_token_is_unauthorized() {
        let engine = fake::Engine::start(|_| (200, fake::STATE.into()));
        assert_eq!(
            Client::new(engine.port, "other").state(),
            Err(ApiError::Unauthorized)
        );
        engine.stop();
    }

    #[test]
    fn sends_exactly_the_agreed_requests() {
        let server = r#"{"id":"0a","user":"kim","host":"nas","ssh_port":0,"remote_port":18339,
            "enabled":true,"last_connected":null,"phase":"off","error":null}"#;
        let engine = fake::Engine::start(move |line| match line {
            "POST /servers" => (201, server.into()),
            "PATCH /servers/0a" => (200, server.into()),
            "DELETE /servers/0a?cleanup=1" => (200, r#"{"cleaned":true,"message":""}"#.into()),
            "POST /test" => (
                200,
                r#"{"checks":[{"name":"ssh","ok":true,"code":"","message":""},
                    {"name":"tmux","ok":null,"code":"","message":""}]}"#
                    .into(),
            ),
            "POST /servers/0a/connect"
            | "POST /servers/0a/disconnect"
            | "POST /servers/0a/trust-host"
            | "POST /connect-all"
            | "POST /disconnect-all"
            | "POST /components/keys/restart"
            | "POST /quit" => (202, "{}".into()),
            _ => (404, r#"{"code":"not_found","message":"없음"}"#.into()),
        });
        let client = Client::new(engine.port, TOKEN);
        client.add_server(&input(), true).unwrap();
        let mut changed = input();
        changed.remote_port = Some(18400);
        client.update_server("0a", &changed).unwrap();
        assert!(client.delete_server("0a", true).unwrap().cleaned);
        assert_eq!(client.test(&input()).unwrap()[1].ok, None);
        client.set_connected("0a", true).unwrap();
        client.set_connected("0a", false).unwrap();
        client.trust_host("0a", "SHA256:x").unwrap();
        client.set_all_connected(true).unwrap();
        client.set_all_connected(false).unwrap();
        client.restart_component("keys").unwrap();
        client.quit().unwrap();

        let requests = engine.requests.lock().unwrap();
        let body = |ix: usize| -> Value {
            serde_json::from_str(requests[ix].split_once("\r\n\r\n").unwrap().1).unwrap()
        };
        assert_eq!(
            body(0),
            json!({"user": "kim", "host": "nas", "ssh_port": 0, "connect": true})
        );
        assert_eq!(body(1)["remote_port"], 18400);
        assert_eq!(body(6), json!({"fingerprint": "SHA256:x"}));
        engine.stop();
    }

    #[test]
    fn keeps_the_error_code_for_the_form() {
        let engine = fake::Engine::start(|_| {
            (
                409,
                r#"{"code":"duplicate","message":"이미 있습니다"}"#.into(),
            )
        });
        let error = Client::new(engine.port, TOKEN)
            .add_server(&input(), true)
            .unwrap_err();
        assert_eq!(error.code(), "duplicate");
        assert_eq!(error.to_string(), "이미 있습니다");
        engine.stop();
    }

    #[test]
    fn a_closed_port_is_refused() {
        let port = std::net::TcpListener::bind("127.0.0.1:0")
            .unwrap()
            .local_addr()
            .unwrap()
            .port();
        assert_eq!(Client::new(port, TOKEN).state(), Err(ApiError::Refused));
    }

    #[test]
    fn never_prints_the_token() {
        let client = Client::new(1, TOKEN);
        assert!(!format!("{client:?}").contains(TOKEN));
    }
}
