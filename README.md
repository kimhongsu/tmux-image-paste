<img src="docs/images/icon.png" width="128" alt="사진이 꽂힌 클립보드 아이콘">

# tmux Image Paste (한국어판)

**PC에서 복사한 이미지를 SSH로 접속한 원격 tmux의 Claude Code, Codex 등에 바로 붙여넣는 프로그램입니다.**

[panghuli-studio/tmux-image-paste](https://github.com/panghuli-studio/tmux-image-paste)를 fork해 다음을 바꿨습니다.

- Windows에서 원격 설치가 실패하던 줄바꿈(CRLF) 문제 수정
- Windows 설정에서 앱을 제거할 수 없던 문제 수정
- 원격 서버가 PC 클립보드의 텍스트를 읽고 쓰는 기능 제거
- 화면을 gpui로 새로 만들고, 서버 10대 동시 연결, tray 상주, 로그 탭, 자동 업데이트 추가
- 같은 서버 계정에 PC 여러 대를 동시에 연결
- 화면과 메시지, 이 문서를 한국어로 변경

설치 파일은 [이 fork의 Releases](https://github.com/kimhongsu/tmux-image-paste/releases)에서 받으세요. 원본의 Release에는 위 수정이 없습니다.

| PC | 이미지 붙여넣기 |
| --- | --- |
| Windows 10/11 x64 | `Ctrl+V` 또는 `Ctrl+Shift+V` |
| macOS 13+ | `⌘V` |
| Ubuntu 22.04+ x64 | X11: `Ctrl+Shift+V`, Wayland: tmux prefix 키 다음 `v` |
| Arch Linux x64 | Ubuntu와 같음 |

모든 환경에서 tmux 안의 `F12`로도 붙여넣을 수 있습니다. 이미지는 입력창에 경로로 들어갈 뿐, AI에게 자동으로 전송되지 않습니다.

## 준비

- **SSH key 로그인:** 이 앱은 비밀번호를 묻거나 저장하지 않습니다. 아래 명령이 비밀번호 없이 성공해야 합니다.

  ```powershell
  ssh -o BatchMode=yes user@example.com "tmux -V"
  ```

- **원격 서버:** Linux x86_64/arm64, Bash, tmux가 필요합니다. 관리자 권한은 필요 없습니다.
- **PC:** OpenSSH client가 필요합니다. Windows와 macOS에는 기본으로 들어 있습니다.

## 설치와 사용

자세한 사용 방법과 문제 해결은 [사용 설명서](docs/manual.md)를 보세요. 설명서는 앱에도 포함되어 있습니다.

1. 설치 파일을 실행하고 **tmux Image Paste**를 엽니다. 코드 서명이 없어 경고가 나올 수 있습니다. 여는 방법은 [설명서](docs/manual.md#설치와-업데이트)에 있습니다.
2. **서버** 화면에서 서버를 추가합니다. 주소에는 `example.com`이나 SSH alias(예: `my-vps`)를 입력합니다. SSH 포트를 비워 두면 SSH 설정을 따릅니다.
3. 연결되면 상태가 녹색으로 바뀝니다. 필요한 구성 요소는 서버에 자동으로 설치됩니다.
4. 이미지를 복사하고, 서버의 tmux 창에서 위 단축키를 누릅니다.

창을 닫아도 tray에서 계속 실행됩니다. tray 아이콘을 누르면 창이 다시 열립니다. **설정** 화면에서 컴퓨터를 켤 때 시작, 자동 연결, 테마, 업데이트 확인을 바꿀 수 있습니다.

| 표시 | 뜻 |
| --- | --- |
| 녹색 | 연결됨 |
| 주황색 | 연결 중이거나 다시 시도하는 중 |
| 빨간색 | 오류. 화면에 원인과 해결 방법이 표시됩니다 |
| 회색 | 꺼짐 |

v0.2에서 올리면 기존 서버 설정을 그대로 가져옵니다.

## 보안: 알고 써야 할 점

- 터널은 양쪽 모두 `127.0.0.1`에서만 열리고 SSH로 암호화됩니다. 외부 이미지 서버를 쓰지 않습니다.
- **앱이 실행되는 동안 원격 계정은 PC 클립보드의 이미지를 읽을 수 있습니다.** 신뢰하는 서버에만 연결하세요. 원격 서버의 root 관리자도 token을 읽을 수 있습니다.
- 클립보드 텍스트는 원격에서 읽거나 쓸 수 없습니다. 원본에 있던 이 기능은 build할 때 `patches/`의 patch로 제거합니다. 클립보드에 있는 것이 텍스트인지 이미지인지는 알 수 있습니다.
- 접근 token은 원격의 `~/.local/share/tmux-image-paste/` 아래에 본인만 읽을 수 있게 저장됩니다. 앱에서 서버를 삭제하면 token을 새로 만들어 그 서버의 접근을 끊습니다.
- 처음 연결하는 서버의 host key는 fingerprint를 보여 주고, 승인한 뒤에만 등록합니다.
- 업데이트는 Ed25519 서명, 버전, 크기, SHA-256을 모두 확인한 파일만 설치합니다.
- 이미지는 한 장에 50 MiB까지이며, 원격의 `$XDG_RUNTIME_DIR/claude-images` 또는 `/tmp/claude-images-<uid>`에 저장됩니다. 자동으로 지우지 않습니다.

## 제한 사항

- 서버는 10개까지 저장할 수 있습니다.
- 같은 서버 계정을 쓰는 PC는 모두 v0.3.0 이상이어야 합니다. v0.2 앱은 v0.3.0이 설치한 서버 파일과 함께 쓸 수 없습니다.
- PC 두 대에서 거의 동시에 붙여넣거나 누른 PC를 확인할 수 없으면, 다른 PC의 이미지가 들어가지 않도록 붙여넣지 않고 이유를 표시합니다.
- 단축키는 활성 창이 터미널인지만 확인하고, 어느 서버의 탭인지는 구분하지 않습니다. 로컬 터미널 탭에서도 이미지가 복사된 상태라면 `Ctrl+V`가 `F12`로 바뀝니다.
- Excel 셀처럼 텍스트와 이미지가 함께 복사된 내용은 이미지로 처리됩니다.
- 관리자 권한으로 실행한 Windows 터미널에서는 단축키가 동작하지 않습니다.
- 원격 tmux의 `F12`에 이미 다른 기능이 있으면 설치를 중단합니다.

## 종료, 로그, 제거

- **종료:** tray 메뉴에서 종료합니다. 모든 연결이 끊깁니다.
- **로그:** **로그** 화면에서 텍스트를 선택하거나 전체를 복사할 수 있습니다. token은 가려집니다.
- **설정과 로그 파일:** Windows는 `%LOCALAPPDATA%\tmux-image-paste\`, macOS와 Linux는 `~/.local/share/tmux-image-paste/`

앱을 제거하기 전에 **서버** 화면에서 서버를 삭제하면 서버에 설치한 파일과 tmux 설정도 함께 정리할 수 있습니다. 다른 PC가 같은 계정을 쓰고 있으면 이 PC의 정보만 지웁니다.

앱을 이미 제거했다면 서버에서 직접 지웁니다. tmux 설정 파일(`~/.tmux.conf` 또는 `~/.config/tmux/tmux.conf`, Oh my tmux!는 뒤에 `.local`이 붙은 파일)에서 아래 줄을 삭제하고 폴더를 지우세요.

```bash
# tmux 설정에서 삭제할 줄: source-file ~/.local/share/tmux-image-paste/tmux.conf
tmux unbind-key -n F12
tmux unbind-key v
rm -r ~/.local/share/tmux-image-paste
```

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

Python 3.11–3.14, Go 1.25.13+, Rust(stable), Git, Poetry 2.5.2가 필요합니다. 설치 파일은 해당 OS에서만 만들 수 있습니다.

- **Windows:** Visual Studio Build Tools(C++), NSIS
- **macOS:** Xcode Command Line Tools
- **Ubuntu, Debian:** `scripts/linux_build_packages.sh`가 설치하는 package
- **Arch Linux:** `scripts/arch_build_packages.sh`가 설치하는 package. Arch에서는 `.deb` 대신 pacman package(`.pkg.tar.zst`)를 만듭니다. 다른 형식이 필요하면 `--linux-format deb` 또는 `arch`를 줍니다

```bash
poetry sync --with dev,package
poetry run python -m unittest discover -s tests -v
poetry run python scripts/package.py
```

결과물은 `dist/release/`에 생깁니다. 화면 테스트는 `app/`에서 `cargo test`로 실행합니다. `test_manage.py`는 Windows를 지원하지 않아 실패합니다. Build한 뒤에는 `-p test_clipboard_service.py`로 텍스트 접근이 막혔는지 확인하세요.

## License

MIT입니다. 포함된 구성 요소는 [THIRD_PARTY.md](THIRD_PARTY.md)를 보세요. 원저작자를 후원하려면 [GitHub Sponsors](https://github.com/sponsors/panghuli-studio)를 이용하세요.
