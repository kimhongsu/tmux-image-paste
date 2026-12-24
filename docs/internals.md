# 코드 분석 노트

v0.3.0 기준으로 코드를 읽고 확인한 내용입니다. 변경 이유는 [changes.md](changes.md)를 보세요.

## 구성

| 위치 | 역할 |
| --- | --- |
| `app/` | gpui 화면. tray, 서버/설정/로그 화면, 엔진 실행, 업데이트 안내 |
| `app/updater/` | 서명된 업데이트의 확인, 다운로드, 설치 |
| `desktop/engine/` | 엔진. 서버별 연결, 공용 구성 요소 감시, 설정, 로그, 화면용 API |
| `desktop/remote.py` | 서버에서 실행하는 확인, 설치, 등록, 제거 script |
| `desktop/core.py` | 경로, 버전, 자동 실행 등록 |
| `desktop/hooks.py` | OS별 단축키 감지(Windows hook, Linux X11) |
| `src/tmux-image-paste`, `src/tmux.conf` | 원격에 설치되는 script와 key binding |
| `src/PasteBridge.swift` | macOS 단축키 도우미. macOS를 지원하지 않아 build하지 않음 |
| `cc-clip` (외부) | PC에서는 클립보드 서비스(`serve`), 원격에서는 이미지 수신(`paste`) |
| `scripts/package.py`, `scripts/build.py` | 외부 소스 build와 PyInstaller/NSIS packaging. Linux는 `.deb`, Arch Linux는 makepkg로 `.pkg.tar.zst` |
| `scripts/render_icon.py` | 앱과 tray 아이콘을 3D로 그림. numpy와 Pillow 필요 |
| `scripts/sign_release.py` | 업데이트 서명 key 생성과 `latest.json` 서명 |
| `scripts/manage.py`, `scripts/runtime.py` | macOS용 이전 CLI 설치 방식. Windows 앱은 쓰지 않음 |

## Windows에서 이미지 한 장이 전달되는 과정

1. `WH_KEYBOARD_LL` hook이 `Ctrl+V` 또는 `Ctrl+Shift+V`를 감지합니다.
2. 클립보드에 bitmap/DIB가 있고 활성 창의 실행 파일이 터미널 목록에 있으면 원래 입력을 막고 `SendInput`으로 `F12`를 보냅니다. 아니면 그대로 통과시킵니다.
3. 원격 tmux의 `F12` binding이 `tmux-image-paste`를 실행합니다.
4. script가 등록된 PC 중 키를 누른 PC를 고르고, `cc-clip paste`로 그 PC의 터널 포트에 요청합니다. 이 포트는 `ssh -R`로 PC의 클립보드 서비스에 연결되어 있습니다.
5. 이미지를 권한 0600인 파일로 저장하고, 그 경로를 `tmux paste-buffer -p`(bracketed paste)로 원래 pane에 넣습니다. Enter는 보내지 않습니다.
6. 이미지가 없으면(`cc-clip` 종료 코드 10) `F12`를 pane에 그대로 전달합니다.

## 연결과 인증

- 앱은 `BatchMode=yes`로 SSH를 실행하므로 비밀번호나 passphrase를 물을 수 없습니다. SSH key 로그인이나 `ssh-agent`가 필요합니다.
- 클립보드 서비스는 loopback 주소가 아니면 시작을 거부합니다.
- 요청에는 임의로 만든 32-byte token이 필요합니다. 유효 기간은 30일이고, 사용하면 자동으로 연장됩니다.
- token은 터널을 연결할 때마다 SSH stdin으로 원격에 복사됩니다. 명령줄 인자에는 노출되지 않습니다.
- 화면과 엔진은 임의의 loopback 포트에서 HTTP로 통신하고 별도 token을 씁니다. 포트와 token은 `control.json`에 있습니다.
- 서버마다 thread와 SSH 터널이 하나씩 있습니다. 실패하면 5, 10, 20, 40, 60초 뒤에 다시 연결합니다.
- 전에 연결한 적이 있는 서버는 로그인에 실패해도 60초마다 다시 시도합니다. 부팅 직후 `ssh-agent`가 준비되지 않았을 수 있기 때문입니다.
- Windows에서는 Job Object를 써서 엔진이 강제 종료되어도 하위 프로세스가 남지 않습니다.

## 키를 누른 PC를 찾는 방법

1. PC의 단축키 도우미가 `F12`를 보내기 직전에 `last-paste` 파일의 수정 시각을 바꿉니다.
2. 등록된 PC가 둘 이상이면 script가 모든 PC에 `GET /paste/recent`로 마지막 키 입력 후 지난 시간을 동시에 묻습니다. PC와 서버의 시계가 달라도 영향이 없습니다.
3. 3초 안에 누른 PC가 하나면 그 PC를 고릅니다.
4. 아니면 tmux client의 `SSH_CONNECTION`에 있는 IP를 등록할 때의 IP와 비교합니다. 다른 tmux나 screen 안에서 물려받은 값은 믿지 않습니다.
5. 그래도 하나로 정할 수 없으면 붙여넣지 않고 이유를 표시합니다.

## 저장 위치

| 위치 | 내용 |
| --- | --- |
| PC `%LOCALAPPDATA%\tmux-image-paste\` | `config.json`, `client-id`, `control.json`, `last-paste`, 로그, token |
| PC `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` | `TmuxImagePaste` 자동 실행 |
| 원격 `~/.local/share/tmux-image-paste/` | `cc-clip`, script, `tmux.conf.before`. PC별 `clients/<PC ID>/`에 포트, token, 이름, IP |
| 원격 tmux 설정 | `source-file` 한 줄. Oh my tmux!에서는 `.local` 파일에 추가 |
| 원격 `$XDG_RUNTIME_DIR/claude-images` 또는 `/tmp/claude-images-<uid>` | 받은 이미지. 자동 삭제 없음 |

## 보안 점검 (2026-12-23)

**범위:** 앱 코드, 고정된 `cc-clip` commit `c7e25a1`. `cc-clip`은 네트워크, 명령 실행, 자동 실행, 난독화 패턴을 전체 검색하고 앱이 쓰는 경로를 읽었습니다. 모든 줄을 읽은 전수 검사는 아닙니다.

- 백도어, SSH key 추가, crontab 등록, 비밀번호 수집, 난독화 코드를 찾지 못했습니다.
- `cc-clip`의 외부 통신은 `update`와 `connect` 명령의 GitHub 다운로드뿐입니다. 앱이 쓰는 `serve`와 `paste`는 이를 호출하지 않습니다.
- `serve`를 25초 동안 관찰했을 때 loopback 대기 외의 연결은 없었습니다.
- Go 의존성은 `jezek/xgb`와 `golang.org/x/sys` 두 개이며 `go mod verify`를 통과했습니다.

**남는 위험**

- 터널이 열려 있는 동안 원격 계정과 원격 root는 PC 클립보드의 이미지를 읽을 수 있습니다.
- 클립보드의 종류(텍스트, 이미지, 비어 있음)도 알 수 있습니다. 텍스트 내용은 알 수 없습니다.
- 알림 요청(`/notify`, `/register-nonce`)은 남아 있습니다. Windows에는 기본 알림 처리기가 없어 표시되지 않습니다.
- Windows 설치 파일에는 코드 서명이 없습니다.

## 알려진 제한

- Excel 셀처럼 텍스트와 이미지가 함께 있는 클립보드는 이미지로 처리됩니다. hook이 이미지 형식의 유무만 확인하기 때문입니다.
- 로컬 터미널 탭에서도 이미지가 복사된 상태라면 `Ctrl+V`가 `F12`로 바뀝니다. hook은 탭이 어느 서버에 연결됐는지 알 수 없습니다.
- macOS는 지원하지 않습니다. 소스(`app/`, `desktop/`)의 macOS 분기와 `src/PasteBridge.swift`는 남아 있지만, `scripts/build.py`와 `scripts/package.py`는 macOS에서 멈추고 CI도 macOS를 검사하지 않습니다.
- Linux에서는 창을 닫을 때 D-Bus의 `org.kde.StatusNotifierWatcher`를 확인합니다. 없으면 tray가 없는 것으로 보고 최소화합니다.
- Linux PC에 그래픽카드가 없으면(`/dev/dri/renderD*` 없음) Vulkan 대신 OpenGL로 그립니다. Ubuntu 22.04의 소프트웨어 Vulkan driver(Mesa 23.2)는 창 전체를 검게 그립니다. `tests/smoke.py`가 창이 보이는지 확인합니다.
- 관리자 권한 터미널에는 Windows의 권한 격리 때문에 입력을 보낼 수 없습니다.
- Linux에서 직접 누른 `F12`는 누른 시각이 기록되지 않습니다. PC가 여러 대면 IP로 판단합니다.
- HTTPS를 검사하는 네트워크에서는 업데이트 확인이 실패할 수 있습니다. 앱에 포함된 인증 기관만 신뢰하기 때문입니다.
- 실제 Windows PC에서 원격 서버까지 이어지는 전체 과정은 자동 테스트에 포함되어 있지 않습니다.

## 개발할 때 주의할 점

- 원격에 보내는 파일을 추가하면 `.gitattributes`에 `eol=lf`도 추가하세요.
- `cc-clip` commit을 바꾸면 `patches/`의 patch가 적용되는지 확인하고 `test_clipboard_service.py`를 실행하세요. 적용에 실패하면 build가 중단됩니다.
- `scripts/package.py --skip-build`는 기존 `dist/cc-clip`을 그대로 씁니다. patch를 바꾼 뒤에는 쓰지 마세요.
- 버전은 `desktop/core.py`의 `VERSION`, `pyproject.toml`, `app/Cargo.toml` 세 곳을 함께 바꿉니다. 다르면 packaging이 중단됩니다.
- `test_manage.py`는 Windows에서 실패합니다. 원본 CI도 Windows에서는 제외합니다.
