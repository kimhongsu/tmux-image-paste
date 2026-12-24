# 이 fork의 변경 내역

원본은 [panghuli-studio/tmux-image-paste](https://github.com/panghuli-studio/tmux-image-paste) v0.1.1(commit `89185b0`)입니다. 버전은 [Semantic Versioning](https://semver.org/lang/ko/)을 따릅니다.

## v0.4.1 (2026-12-24)

### 추가

- **Arch Linux:** pacman으로 설치하는 `.pkg.tar.zst`를 만듭니다. Arch용으로 만든 앱은 `latest.json`의 `linux-arch-x86_64` 파일을 받아 `pacman -U`로 업데이트합니다.
- **Windows ARM64:** Snapdragon 같은 ARM PC용 `windows-arm64-setup.exe`를 만듭니다. x64판을 에뮬레이션으로 돌리지 않습니다.

### 변경

- 설명서에 Linux Wayland의 붙여넣기 키(`F12`, tmux prefix 키 다음 `v`)와 `Ctrl+V`가 동작하지 않는 이유를 적었습니다.

### 제외

- **macOS:** 설치 파일을 만들지 않고 CI에서도 검사하지 않습니다. GitHub의 Intel Mac 러너를 몇 시간씩 기다려야 했습니다. 소스의 macOS 코드는 남겨 두었습니다. v0.4.0 macOS 앱은 업데이트를 확인하면 "이 운영체제용 설치 파일이 없습니다"가 나옵니다.

## v0.4.0 (2026-12-24)

### 추가

- **Mac과 Linux:** Windows와 같은 화면을 씁니다. macOS 13 이상(Apple Silicon, Intel)용 `.dmg`와 Ubuntu 22.04 이상(x64)용 `.deb`를 만듭니다.
- **그래픽카드가 없는 Linux PC:** Vulkan 대신 OpenGL로 그립니다. Ubuntu 22.04의 소프트웨어 Vulkan driver가 창을 검게 그리는 문제를 피합니다.
- **종료 단축키:** `Ctrl+Q`, macOS는 `⌘Q`.

### 변경

- macOS도 `⌘V`와 `F12`를 누른 시각을 기록합니다. 같은 서버 계정에 PC가 여러 대일 때 누른 PC를 더 정확하게 찾습니다.
- macOS에서 자동 시작을 바꿔도 실행 중인 앱이 종료되지 않습니다.

## v0.3.0 (2026-12-23)

설정 형식과 서버의 폴더 구조가 바뀌어 minor를 올렸습니다. PC의 v0.2 설정은 자동으로 옮기고 원본을 `config.v1.json`으로 남깁니다. **같은 서버 계정을 쓰는 PC는 모두 v0.3.0 이상으로 올려야 합니다.**

### 추가

- **새 화면:** Rust와 gpui로 다시 만들었습니다. 서버, 설정, 로그 화면이 있고 라이트/다크 테마를 지원합니다.
- **여러 서버:** 10개까지 저장하고 모두 동시에 연결합니다. 한 서버의 오류는 다른 서버에 영향을 주지 않습니다.
- **PC 여러 대:** 같은 서버 계정에 동시에 연결할 수 있습니다. PC마다 폴더, 포트, token을 따로 쓰고, 키를 누른 PC의 이미지를 가져옵니다.
- **tray와 아이콘:** 창을 닫아도 계속 실행됩니다. 새 3D 클립보드 아이콘에 전체 상태를 겹쳐 보여 줍니다.
- **사용 설명서:** 앱과 시작 메뉴에서 열 수 있습니다. 인터넷 연결이 필요 없습니다.
- **로그 화면:** 전체와 서버별 탭으로 나뉩니다. 텍스트를 선택해 복사할 수 있습니다. token은 가려집니다.
- **자동 업데이트:** 서명된 새 버전을 내려받아 확인하고, 사용자가 누르면 설치합니다.
- **연결 시험과 host key 승인:** 문제의 원인을 단계별로 보여 줍니다.

### 변경

- 이미지 한도를 20 MiB에서 50 MiB로 올렸습니다.
- 연결된 서버가 없으면 단축키 감지를 끕니다.
- 실패하면 5, 10, 20, 40, 60초 간격으로 다시 연결하고, 절전 모드에서 깨어나면 바로 확인합니다.
- 서버를 삭제하면 token을 새로 만들어 그 서버의 접근을 끊습니다.
- 제거 프로그램은 설치한 파일만 지웁니다. 이전에는 설치 폴더 전체를 지웠습니다.
- `THIRD_PARTY.md`를 한국어로 바꿨습니다.

### 제거

- Windows용 zip. 설치 파일만 제공합니다.
- Tk 화면(`desktop/gui.py`)과 단일 서버용 background 서비스(`desktop/background.py`).
- Mac, Linux 설치 파일은 새 화면이 준비될 때까지 만들지 않습니다.

## v0.2.1

### 수정: Nix나 Homebrew로 설치한 tmux를 찾지 못함

SSH로 명령을 바로 실행하면 `.zshrc`나 `.bashrc`를 읽지 않아 PATH에 tmux가 없을 수 있습니다. 설치할 때 Nix와 Linuxbrew 등의 일반적인 경로를 PATH 뒤에 추가합니다.

### 수정: Oh my tmux! 설정 손상

- 이전에는 수정하면 안 되는 `.tmux.conf`의 끝에 `source-file` 줄을 추가했습니다. 이 파일의 끝부분은 shell script로도 실행되므로 오류가 날 수 있습니다.
- 이제 사용자용 파일인 `tmux.conf.local`(또는 `.tmux.conf.local`)의 첫 줄 바로 뒤에 추가합니다. 이 위치는 shell에서 heredoc 안쪽이라 실행되지 않습니다.
- `test_remote.py`가 두 문제를 확인합니다. v0.3.0 전에는 `test_remote_install.py`였습니다.

## v0.2.0 (2026-12-23)

버그 수정뿐 아니라 기존 기능(원격의 클립보드 텍스트 접근)을 없앴습니다. 0.x 버전에서는 호환되지 않는 변경에 minor를 올리는 관례에 따라 0.1.1에서 0.2.0으로 올렸습니다.

### 수정: Windows에서 원격 설치 실패

원인은 서로 다른 CRLF 문제 두 가지였습니다. 하나만 고치면 여전히 동작하지 않습니다.

1. **stdin 변환** (`desktop/core.py`의 `run()`)
   - `subprocess.run(text=True, input=...)`은 Windows에서 `\n`을 `\r\n`으로 바꿉니다.
   - 원격 `sh -s`로 보낸 설치 script가 첫 줄 `set -eu\r`에서 `set: Illegal option -`로 중단됐습니다. token도 같은 방식으로 변환됐습니다.
   - 입력을 UTF-8 bytes로 보내도록 바꿨습니다. 출력은 UTF-8로 읽되, 해석할 수 없는 문자가 있어도 예외를 내지 않습니다.
2. **checkout 변환** (`.gitattributes`)
   - `core.autocrlf=true`인 Windows에서 build하면 원격용 Bash script가 CRLF로 패키지에 들어갔습니다. 원본 v0.1.1의 Windows zip에서도 24줄 모두 CRLF였습니다.
   - Linux가 `#!/bin/bash\r`을 찾지 못해 실행할 수 없습니다.
   - `src/tmux-image-paste`와 `src/tmux.conf`를 `eol=lf`로 고정했습니다.

### 수정: Windows 설정에서 앱 제거 불가

`packaging/windows.nsi`의 `UninstallString` 따옴표 escape가 잘못되어 `$"...$"`가 그대로 registry에 등록됐습니다. NSIS의 `unknown variable/constant` 경고로 발견했습니다.

### 제거: 원격의 클립보드 텍스트 접근

- 원본에서는 터널이 열려 있는 동안 원격 계정이 PC 클립보드의 텍스트를 읽고 쓸 수 있었습니다. 이미지 붙여넣기에는 필요 없는 권한입니다.
- `patches/cc-clip-image-only.patch`가 `cc-clip`에서 `GET /clipboard/text`와 `POST /clipboard/text`를 제거합니다. `scripts/build.py`가 고정된 commit을 checkout한 뒤 적용합니다.
- 두 요청은 올바른 token이 있어도 404를 반환합니다.

### 변경: 한국어

앱 화면, 오류 메시지, script 출력, README를 중국어에서 한국어로 바꿨습니다. `DESIGN.md`는 원문 그대로입니다.

### 추가한 테스트

| 테스트 | 막는 문제 |
| --- | --- |
| `test_command_input_keeps_unix_line_endings` | stdin의 CRLF 변환 |
| `test_remote_payload_uses_unix_line_endings` | 원격용 파일의 CRLF |
| `test_user_messages_are_not_chinese` | 번역 누락 |
| `test_clipboard_service.py` | 텍스트 접근 재등장, 이미지 요청의 token 검사 누락 |

`test_clipboard_service.py`는 build된 `dist/cc-clip`을 실제로 실행하므로, build 전에는 건너뜁니다.
