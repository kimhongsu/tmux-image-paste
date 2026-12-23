# Desktop App Implementation Plan (단계 1–2: 엔진과 Windows 앱)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 여러 SSH 서버에 동시에 연결하는 엔진과, tray에 상주하며 상태, 설정, 로그, 자동 업데이트를 제공하는 Windows용 gpui 앱을 만든다.

**Architecture:** Rust 화면(`app/`)이 loopback HTTP API로 Python 엔진(`desktop/engine/`)을 조작한다. 엔진은 `cc-clip serve` 1개, 단축키 도우미 1개, 서버마다 ssh 터널 1개를 관리한다. 서버 쪽은 PC마다 폴더를 나누고, `F12` script가 키를 누른 PC를 골라 이미지를 가져온다.

**Tech Stack:** Python 3.10+ 표준 라이브러리, Rust stable(MSVC), `gpui-kit` =1.1.0, `tray-icon` =0.28.0, cc-clip `c7e25a1` + patch, PyInstaller, NSIS

**Spec:** `docs/superpowers/specs/2026-12-23-desktop-app-design.md`

단계 3(Mac, Linux)은 이 계획이 끝난 뒤 별도 계획으로 작성한다.

## Global Constraints

- 사용자에게 보이는 글은 한국어. SSH key, tmux, tray, token 같은 기술 용어는 영어 그대로 쓴다. `desktop`, `scripts`, `src`, `packaging`, `app`에 한자를 넣지 않는다.
- 버전은 `0.3.0`. `desktop/core.py`, `pyproject.toml`, `app/Cargo.toml`이 같아야 한다.
- 비밀번호를 묻거나 저장하지 않는다. 모든 ssh는 `BatchMode=yes`. host key 확인을 끄지 않는다.
- token을 명령줄 인자, 로그, 화면에 노출하지 않는다.
- 서버로 보내는 script는 stdin을 bytes로 보내 LF를 유지한다. 서버용 파일은 `.gitattributes`에서 `eol=lf`.
- HTTP는 `127.0.0.1`에서만 열고 `Authorization: Bearer <token>`을 요구한다.
- 서버 최대 10개. 이미지 한도 50 MiB, 전송 제한 30초. 로그 5 MB × 3개, 화면 5,000줄.
- Python 엔진은 새 runtime 의존성을 추가하지 않는다.
- 테스트는 사용자의 clipboard, 실제 `%LOCALAPPDATA%\tmux-image-paste`, registry, 실제 SSH 서버를 건드리지 않는다.

## Review Focus

1. 부팅 직후 네트워크나 `ssh-agent`가 준비되지 않음 → 전에 연결했던 서버는 스스로 회복한다. (Task 3)
2. PC 두 대에서 거의 동시에 붙여넣기 → 다른 PC의 이미지를 넣지 않고, 정할 수 없으면 이유를 표시한다. (Task 1)
3. 엔진이 강제 종료되어 `control.json`이 남음 → 화면이 죽은 엔진으로 착각하지 않고 새로 시작한다. (Task 3, 4)
4. 설정 파일이 비었거나 깨짐 → 앱이 시작되고, 깨진 파일은 보관하며, 이유를 로그에 남긴다. (Task 2)
5. host가 `-oProxyCommand=...`처럼 옵션 모양이거나 shell 문자를 포함 → 거부한다. (Task 2)

---

## 공통 규격 A: 엔진 API

`%LOCALAPPDATA%\tmux-image-paste\control.json` = `{"port": int, "token": str, "pid": int, "version": str}`. 엔진이 시작할 때 쓰고 끝날 때 지운다. 모든 본문은 UTF-8 JSON.

`GET /state`

```json
{
  "version": "0.3.0",
  "overall": "off|connecting|connected|error",
  "counts": {"connected": 3, "connecting": 0, "error": 1, "off": 1},
  "components": {
    "clipboard": {"ok": true, "code": "", "message": ""},
    "keys": {"ok": true, "code": "", "message": ""}
  },
  "servers": [{
    "id": "8 hex", "user": "kimhongsu", "host": "5700g-kubuntu", "ssh_port": 0,
    "remote_port": 18339, "enabled": true, "last_connected": "2026-12-23T06:17:00Z",
    "phase": "off|connecting|connected|error",
    "error": {"code": "auth_failed", "message": "...", "detail": {}}
  }],
  "settings": {"autostart": true, "autoconnect": true, "theme": "system|light|dark", "update_check": true, "local_port": 18339}
}
```

`error`는 없으면 `null`. `ssh_port` 0은 SSH 설정을 따른다는 뜻. `last_connected`는 없으면 `null`. `overall`은 component가 하나라도 `ok: false`면 `error`, 아니면 `enabled` 서버 기준으로 error > connecting > connected > off.

| 요청 | 본문 | 성공 응답 |
| --- | --- | --- |
| `POST /servers` | `{user, host, ssh_port, connect: bool}` | 201, server 객체 |
| `PATCH /servers/{id}` | `{user?, host?, ssh_port?, remote_port?}` | 200, server 객체 |
| `DELETE /servers/{id}?cleanup=0\|1` | | 200, `{"cleaned": bool, "message": str}` |
| `POST /servers/{id}/connect`, `/disconnect` | | 202, `{}` |
| `POST /servers/{id}/trust-host` | `{fingerprint}` | 202, `{}` |
| `POST /test` | `{user, host, ssh_port}` | 200, `{"checks": [{"name": "ssh\|platform\|tmux\|f12", "ok": bool\|null, "code": str, "message": str}]}`. `null`은 앞 단계가 실패해 확인하지 않음 |
| `POST /connect-all`, `/disconnect-all` | | 202, `{}` |
| `PATCH /settings` | settings의 일부 | 200, settings 객체 |
| `POST /components/{clipboard\|keys}/restart` | | 202, `{}` |
| `GET /ssh-key` | | 200, `{"exists": bool, "create_command": str, "register_command": str}`. `register_command`의 `{target}`은 화면이 `user@host`로 바꾼다 |
| `GET /logs?server={id\|}&after={n}` | | 200, `{"next": int, "lines": [{"n": int, "ts": "ISO8601", "level": "info\|warn\|error", "server": "id 또는 빈 문자열", "text": str}]}` |
| `POST /quit` | | 200, `{}` 후 종료 |

실패 응답은 4xx/5xx와 `{"code", "message"}`. API 코드: `invalid_host`, `invalid_user`, `invalid_port`, `duplicate`, `limit_reached`, `not_found`, `unauthorized`, `invalid_request`.

서버 오류 코드: `auth_failed`, `host_key_unknown`(`detail.fingerprint`), `host_key_changed`, `unreachable`, `unsupported_platform`, `tmux_missing`, `f12_conflict`(`detail.binding`), `duplicate_account`(`detail.server`), `ports_exhausted`, `install_failed`, `unknown`.

component 코드: `keys_failed`, `clipboard_failed`, `port_in_use`, `accessibility_required`.

## 공통 규격 B: 서버 쪽 구조와 `desktop/remote.py`

```text
~/.local/share/tmux-image-paste/
  cc-clip  tmux-image-paste  tmux.conf  version  tmux.conf.before
  clients/<client_id>/port  session.token  name  ip
```

`client_id`는 32 hex. `ip`는 등록할 때의 `${SSH_CONNECTION%% *}`.

```python
REMOTE = ".local/share/tmux-image-paste"
REMOTE_PATH: str
def probe_script() -> str            # stdout: key=value 줄. os, arch, tmux, machine_id, uid, version, f12
def parse_probe(text: str) -> dict[str, str]     # 모르는 줄(로그인 배너)은 무시
def prepare_script() -> str          # 업로드용 폴더 생성, stdout: upload=<절대 경로>
def install_script(version: str, upload: str) -> str   # flock, 낮은 버전으로 덮어쓰지 않음, tmux 설정 추가
def register_script(client_id: str, name: str, port: int, token: str) -> str
def check_script(client_id: str) -> str          # token으로 인증된 터널 확인. 정상이면 종료 코드 0
def uninstall_script(client_id: str) -> str      # stdout: removed=client 또는 removed=all
```

모든 script는 `ssh ... sh -s`의 stdin으로 실행한다. token은 script 본문에만 있고 인자에는 없다.

**누른 시각:** 단축키 도우미는 `F12`를 보내기 **전에** `<base_dir>/last-paste` 파일의 mtime을 갱신한다. 터미널에서 직접 누른 `F12`도 기록한다. 엔진은 `cc-clip serve`에 `CC_CLIP_PASTE_STAMP=<경로>`를 넘긴다. patch로 추가하는 `GET /paste/recent`(token 필요)는 `{"age_ms": int|null}`을 답하고, `cc-clip paste-age --port P`는 ms를 출력한다(기록이 없으면 `none`, 둘 다 종료 코드 0).

---

### Task 1: 서버 script와 cc-clip patch

**Files:** Create `desktop/remote.py`, `patches/cc-clip-paste-age.patch`, `tests/test_remote.py`, `tests/test_paste_select.py`. Modify `src/tmux-image-paste`, `src/tmux.conf`, `tests/test_clipboard_service.py`. Delete `tests/test_remote_install.py`(내용은 `test_remote.py`로 이동).

**Interfaces:** Produces 공통 규격 B 전체. `tmux.conf`는 `tmux-image-paste "#{socket_path}" "#{pane_id}" F12 "#{client_pid}"`를 호출한다.

- [ ] `tests/test_paste_select.py`: 가짜 `cc-clip`과 가짜 `tmux`로 다음을 확인하는 실패 테스트 작성
  - 등록된 PC 1개 → age와 관계없이 그 PC에서 paste
  - 2개, age 120과 `none` → 120인 PC
  - 2개, age 120과 9000 → 120인 PC (한도 3000)
  - 2개, age 120과 300 → 둘 다 한도 안이므로 IP로 판단. IP도 못 정하면 paste하지 않고 `display-message`
  - 2개, 모두 `none`, client IP가 하나와만 일치 → 그 PC
  - 2개 중 하나의 터널이 끊김 → 남은 하나가 3초 안에 눌렀거나 IP가 일치할 때만 paste
- [ ] `tests/test_remote.py`: 임시 HOME에서 install, 낮은 버전 거부, client 2개 등록, 하나 제거 시 공유 파일 유지, 마지막 제거 시 tmux 설정 줄 삭제, 기존 `port`와 `state/` 정리, plain/Oh my tmux! 설정, Nix PATH, 배너가 섞인 probe 해석
- [ ] 실패 확인 후 구현. `/paste/recent`는 token이 틀리면 401
- [ ] `python -m unittest discover -s tests -p "test_remote.py"`, `test_paste_select.py`, build 후 `test_clipboard_service.py` 통과

### Task 2: 엔진 저장소, 검증, 로그

**Files:** Create `desktop/engine/__init__.py`, `store.py`, `logs.py`, `tests/test_engine_store.py`, `tests/test_engine_logs.py`

**Interfaces:** Produces

```python
class ApiError(Exception): code: str; message: str; status: int
@dataclass class Server: id, user, host, ssh_port, remote_port, enabled, last_connected, account   # account = "machine_id:uid" 또는 ""
class Store:
    def __init__(self, base: Path)      # config.json 읽기, v1 이전, 손상 시 config.broken-<시각>.json 보관
    client_id: str; client_name: str; settings: dict; servers: list[Server]
    def add(user, host, ssh_port) -> Server;  def update(id, **changes) -> Server;  def remove(id) -> Server;  def save() -> None
class LogBook:
    def __init__(self, base: Path);  def write(level, text, server="") -> None;  def read(server="", after=0) -> dict;  def redact(secret: str) -> None
```

- [ ] 실패 테스트: v1 설정 `{"host": "kimhongsu@5700g-kubuntu", "port": 18339, "remote_port": 18339, "ssh_port": 0}` 이전과 `config.v1.json` 보관, 11번째 추가는 `limit_reached`, 중복은 `duplicate`, `-oProxyCommand=x`와 `a;b`는 `invalid_host`, 같은 host의 두 번째 사용자는 `remote_port` 18340, 빈 파일과 깨진 JSON에서 시작, 저장은 임시 파일 후 교체
- [ ] 실패 테스트: 40자 이상 hex와 등록한 비밀 값 가림, 5 MB에서 회전해 3개 유지, `after` 이후만 반환, 서버별 필터
- [ ] 구현 후 통과 확인

### Task 3: 엔진 연결 관리와 API

**Files:** Create `desktop/engine/ssh.py`, `worker.py`, `components.py`, `api.py`, `main.py`, `tests/fake_ssh.py`, `tests/test_engine.py`. Modify `desktop/hooks.py`(`last-paste` 기록), `desktop/main.py`(`--engine` 추가), `desktop/core.py`(자동 시작 대상을 화면 프로그램으로 변경, `VERSION`). Delete `desktop/background.py`, `desktop/gui.py`.

**Interfaces:** Consumes Task 1의 `desktop/remote.py`, Task 2의 `Store`, `LogBook`. Produces 공통 규격 A. 실행 방법: `<engine exe> --engine --ui-exe <화면 exe 경로>`. 환경 변수 `TMUX_IMAGE_PASTE_HOME`이 있으면 `base_dir()`로 쓴다(테스트용).

- [ ] `tests/fake_ssh.py`로 다음 실패 테스트 작성: 10대 동시 연결, 1대 실패가 다른 9대에 영향 없음, 재시도 간격 5, 10, 20, 40, 60초, 처음 연결의 `auth_failed`는 멈춤, `last_connected`가 있으면 60초마다 재시도, `host_key_changed`는 멈춤, 원격 포트 충돌 시 다음 번호, 삭제 후 token 교체와 재전달, 같은 `account` 중복은 `duplicate_account`
- [ ] 실패 테스트: 연결된 서버가 없으면 단축키 도우미가 꺼짐, 도우미가 1분에 3번 죽으면 `keys_failed`이고 터널은 유지, 로컬 포트 사용 중이면 `port_in_use`
- [ ] 실패 테스트: token 없는 API 요청은 401, 엔진 중복 실행은 기존 엔진을 두고 종료 코드 0, `POST /quit` 후 하위 프로세스가 남지 않음, 엔진이 강제 종료되어도 하위 프로세스가 남지 않음(Windows는 Job Object)
- [ ] 구현 후 통과 확인

### Task 4: 화면

**Files:** Create `app/Cargo.toml`, `app/src/{main,api,model,engine,tray,theme}.rs`, `app/src/views/{shell,servers,server_form,settings,logs}.rs`, `app/assets/`, `app/tests/mock_engine.py`

**Interfaces:** Consumes 공통 규격 A와 Task 5의 `updater` crate. 실행 옵션 `--tray`(창 없이 시작). 엔진 실행 파일은 화면 exe 옆의 `engine/tmux-image-paste-engine.exe`, 개발 중에는 `TMUX_IMAGE_PASTE_ENGINE`으로 지정.

- [ ] `model.rs` 단위 테스트: `user@host:22` 분리, IPv6와 잘못된 포트 거부, 상태별 색/모양/글자, tray 문구 "3대 연결됨, 1대 오류", 오류 코드별 안내, 로그 5,000줄 제한, 남은 `control.json`의 엔진이 응답하지 않으면 새로 시작
- [ ] `mock_engine.py`로 모든 상태가 섞인 자료 제공
- [ ] 화면 구현: 스펙 5장의 서버, 추가/수정, 설정, 로그, tray, PC 문제 배너, 업데이트 안내
- [ ] 라이트/다크 각 화면의 screenshot 확인. 720×480에서 잘리지 않음
- [ ] `cargo test`, `cargo clippy -- -D warnings`, `cargo fmt --check` 통과

### Task 5: 업데이트

**Files:** Create `app/updater/`(독립 crate `updater`), `scripts/sign_release.py`, `tests/test_sign_release.py`

**Interfaces:** Produces

```rust
pub struct Release { pub version: semver::Version, pub notes_url: String }
pub enum Status { UpToDate, Ready(Release, PathBuf), Failed(String) }
pub struct Config { pub latest_url: String, pub public_key: [u8; 32], pub current: semver::Version, pub platform: String, pub dir: PathBuf }
pub fn check_and_download(config: &Config) -> Status      // blocking
pub fn install_and_relaunch(file: &Path, app_exe: &Path) -> std::io::Result<()>   // Windows: NSIS /S
```

Release 파일: `latest.json` = `{"version", "notes_url", "files": {"windows-x86_64": {"url", "sha256", "size"}}}`와 `latest.json.sig`(Ed25519 64 bytes의 base64). 주소는 `https://github.com/kimhongsu/tmux-image-paste/releases/latest/download/latest.json`. `sign_release.py`는 key 생성(`keygen`)과 서명(`sign`)을 제공하고, 비밀 key 파일이 repo 안이면 거부한다.

- [ ] 실패 테스트(로컬 HTTP 서버): 정상, 틀린 서명, 틀린 hash, 낮은 버전과 같은 버전, 다운로드 중단, 선언보다 큰 파일, HTTPS가 아닌 주소 거부(테스트 전용 예외는 `cfg(test)`)
- [ ] 구현. `sign_release.py`가 만든 서명을 Rust가 검증하는 교차 테스트 포함

### Task 6: 통합과 Windows packaging

**Files:** Modify `scripts/build.py`, `scripts/package.py`, `packaging/windows.nsi`, `.github/workflows/package.yml`, `pyproject.toml`, `README.md`, `THIRD_PARTY.md`, `docs/changes.md`, `docs/internals.md`

- [ ] 설치 폴더: `tmux Image Paste.exe`(화면), `engine/`(PyInstaller), 제거 시 엔진과 화면 종료
- [ ] `/S` 설치가 실행 중인 앱을 종료하고 파일을 교체, v0.2.1의 자동 시작 항목과 파일 정리
- [ ] 화면 + 실제 엔진 + 서버의 임시 폴더로 전체 과정 시험
- [ ] 전체 테스트 통과, 사용자의 `Ctrl+V` 확인 후 배포
