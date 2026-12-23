# 이 fork의 변경 내역

원본은 [panghuli-studio/tmux-image-paste](https://github.com/panghuli-studio/tmux-image-paste) v0.1.1(commit `89185b0`)입니다. 버전은 [Semantic Versioning](https://semver.org/lang/ko/)을 따릅니다.

## v0.2.1

### 수정: Nix나 Homebrew로 설치한 tmux를 찾지 못함

SSH로 명령을 바로 실행하면 `.zshrc`나 `.bashrc`를 읽지 않아 PATH에 tmux가 없을 수 있습니다. 설치할 때 Nix와 Linuxbrew 등의 일반적인 경로를 PATH 뒤에 추가합니다.

### 수정: Oh my tmux! 설정 손상

- 이전에는 수정하면 안 되는 `.tmux.conf`의 끝에 `source-file` 줄을 추가했습니다. 이 파일의 끝부분은 shell script로도 실행되므로 오류가 날 수 있습니다.
- 이제 사용자용 파일인 `tmux.conf.local`(또는 `.tmux.conf.local`)의 첫 줄 바로 뒤에 추가합니다. 이 위치는 shell에서 heredoc 안쪽이라 실행되지 않습니다.
- `test_remote_install.py`가 두 문제를 확인합니다.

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

앱 화면, 오류 메시지, script 출력, README를 중국어에서 한국어로 바꿨습니다. `DESIGN.md`와 `THIRD_PARTY.md`는 원문 그대로입니다.

### 추가한 테스트

| 테스트 | 막는 문제 |
| --- | --- |
| `test_command_input_keeps_unix_line_endings` | stdin의 CRLF 변환 |
| `test_remote_payload_uses_unix_line_endings` | 원격용 파일의 CRLF |
| `test_user_messages_are_not_chinese` | 번역 누락 |
| `test_clipboard_service.py` | 텍스트 접근 재등장, 이미지 요청의 token 검사 누락 |

`test_clipboard_service.py`는 build된 `dist/cc-clip`을 실제로 실행하므로, build 전에는 건너뜁니다.
