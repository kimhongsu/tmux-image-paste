# tmux Image Paste (한국어판)

**PC에서 복사한 이미지를 SSH로 접속한 원격 tmux의 Claude Code, Codex 등에 바로 붙여넣는 프로그램입니다.**

[panghuli-studio/tmux-image-paste](https://github.com/panghuli-studio/tmux-image-paste)를 fork해 다음을 바꿨습니다.

- Windows에서 원격 설치가 실패하던 줄바꿈(CRLF) 문제 수정
- Windows 설정에서 앱을 제거할 수 없던 문제 수정
- 원격 서버가 PC 클립보드의 텍스트를 읽고 쓰는 기능 제거
- 화면과 메시지, 이 문서를 한국어로 변경

Windows 설치 파일은 [이 fork의 Releases](https://github.com/kimhongsu/tmux-image-paste/releases)에서 받으세요. 원본의 Release에는 위 수정이 없습니다. Mac과 Linux용은 직접 build해야 합니다.

| PC | 이미지 붙여넣기 |
| --- | --- |
| Windows 10/11 x64 | `Ctrl+V` 또는 `Ctrl+Shift+V` |
| macOS 13+ | `⌘V` |
| Ubuntu 22.04+ x64 | X11: `Ctrl+Shift+V`, Wayland: tmux prefix 키 다음 `v` |

모든 환경에서 tmux 안의 `F12`로도 붙여넣을 수 있습니다. 이미지는 입력창에 경로로 들어갈 뿐, AI에게 자동으로 전송되지 않습니다.

## 준비

- **SSH key 로그인:** 이 앱은 비밀번호를 묻거나 저장하지 않습니다. 아래 명령이 비밀번호 없이 성공해야 합니다.

  ```powershell
  ssh -o BatchMode=yes user@example.com "tmux -V"
  ```

- **원격 서버:** Linux x86_64/arm64, Bash, tmux가 필요합니다. 관리자 권한은 필요 없습니다.
- **Windows:** 시스템 OpenSSH 클라이언트가 필요합니다.

## 설치와 사용

1. 설치 파일을 실행하고 **tmux Image Paste**를 엽니다. Windows 설치 파일은 서명되지 않아 경고가 나올 수 있습니다.
2. SSH 서버에 alias(예: `my-vps`)나 `user@example.com`을 입력하고 **연결 및 설치**를 누릅니다. SSH 포트를 비워 두면 SSH 설정을 따릅니다.
3. Mac에서는 처음에 **권한 설정 열기**를 눌러 **tmux Image Paste Keys**를 허용합니다.
4. 이미지를 복사하고, 설정한 서버의 tmux 창에서 위 단축키를 누릅니다.

설정 창을 닫아도 백그라운드 서비스는 계속 실행되고, 로그인할 때 자동으로 시작됩니다.

## 보안: 알고 써야 할 점

- 터널은 양쪽 모두 `127.0.0.1:18339`에서만 열리고 SSH로 암호화됩니다. 외부 이미지 서버를 쓰지 않습니다.
- **앱이 실행되는 동안 원격 계정은 PC 클립보드의 이미지를 읽을 수 있습니다.** 신뢰하는 서버에만 연결하세요. 원격 서버의 root 관리자도 token을 읽을 수 있습니다.
- 클립보드 텍스트는 원격에서 읽거나 쓸 수 없습니다. 원본에 있던 이 기능은 build할 때 `patches/`의 patch로 제거합니다. 클립보드에 있는 것이 텍스트인지 이미지인지는 알 수 있습니다.
- 접근 token은 원격의 `~/.local/share/tmux-image-paste/` 아래에 본인만 읽을 수 있게 저장됩니다.
- 이미지는 한 장에 20 MiB까지이며, 원격의 `$XDG_RUNTIME_DIR/claude-images` 또는 `/tmp/claude-images-<uid>`에 저장됩니다. 자동으로 지우지 않습니다.

## 제한 사항

- PC 한 대에서 SSH 서버 하나만 설정할 수 있습니다.
- 단축키는 활성 창이 터미널인지만 확인하고, 어느 서버의 탭인지는 구분하지 않습니다. 로컬 터미널 탭에서도 이미지가 복사된 상태라면 `Ctrl+V`가 `F12`로 바뀝니다.
- Excel 셀처럼 텍스트와 이미지가 함께 복사된 내용은 이미지로 처리됩니다.
- 관리자 권한으로 실행한 Windows 터미널에서는 단축키가 동작하지 않습니다.
- 원격 tmux의 `F12`에 이미 다른 기능이 있으면 설치를 중단합니다.

## 중지, 로그, 제거

설정 창의 **중지**는 백그라운드 서비스와 자동 실행을 끕니다. 앱을 제거하기 전에 먼저 누르세요.

- Windows 설정과 로그: `%LOCALAPPDATA%\tmux-image-paste\`
- Mac/Linux 설정과 로그: `~/.local/share/tmux-image-paste/`
- 로그 파일: `background.log`

원격 서버에서는 직접 지웁니다. tmux 설정 파일(`~/.tmux.conf` 또는 `~/.config/tmux/tmux.conf`, Oh my tmux!는 뒤에 `.local`이 붙은 파일)에서 아래 줄을 삭제하고 폴더를 지우세요.

```bash
# tmux 설정에서 삭제할 줄: source-file ~/.local/share/tmux-image-paste/tmux.conf
tmux unbind-key -n F12
tmux unbind-key v
rm -r ~/.local/share/tmux-image-paste
```

설치 전 tmux 설정은 같은 폴더의 `tmux.conf.before`에 백업되어 있으니, 필요하면 폴더를 지우기 전에 옮겨 두세요.

## 동작 원리

```mermaid
sequenceDiagram
    participant Local as PC 단축키 도우미
    participant Tmux as 원격 tmux
    participant Clip as PC 클립보드 서비스
    participant Agent as Claude Code / Codex
    Local->>Tmux: 이미지 붙여넣기를 F12로 변환
    Tmux->>Clip: SSH 터널로 이미지 요청
    Clip-->>Tmux: 이미지 데이터
    Tmux->>Tmux: 원격 파일로 저장
    Tmux->>Agent: 파일 경로 붙여넣기
```

이미지 전송에는 [cc-clip](https://github.com/ShunmeiCho/cc-clip), Mac 이미지 추출에는 [pngpaste](https://github.com/jcsalterego/pngpaste)를 씁니다. 두 소스는 `scripts/build.py`에 특정 commit으로 고정되어 있습니다.

## Build

Python 3.10–3.14(Tk 포함), Go 1.25.13+, Git, Poetry 2.5.2가 필요합니다. Windows는 NSIS, Mac은 Xcode 명령줄 도구, Linux `.deb`는 `dpkg-deb`도 필요합니다.

```bash
poetry sync --with dev,package
poetry run python -m unittest discover -s tests -v
poetry run python scripts/package.py
```

결과물은 `dist/release/`에 생깁니다. Windows에서는 테스트에 `-p test_desktop.py`를 붙이세요. `test_manage.py`는 Windows를 지원하지 않습니다. Build한 뒤에는 `-p test_clipboard_service.py`로 텍스트 접근이 막혔는지 확인하세요.

## License

MIT입니다. 포함된 구성 요소는 [THIRD_PARTY.md](THIRD_PARTY.md)(중국어)를 보세요. 원저작자를 후원하려면 [GitHub Sponsors](https://github.com/sponsors/panghuli-studio)를 이용하세요.
