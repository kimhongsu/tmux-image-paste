# 외부 구성 요소

이 저장소에는 자격 증명, 로그, 미리 build한 실행 파일을 넣지 않습니다. build script가 아래 commit의 소스를 받아 compile하고, 라이선스를 결과물에 함께 넣습니다.

| 구성 요소 | commit | 라이선스 | 용도 |
| --- | --- | --- | --- |
| [cc-clip](https://github.com/ShunmeiCho/cc-clip) | `c7e25a177ca1b59169e26aef9e2a90b80b15a86b`(v0.13.1 이후 수정)에 `patches/` 적용 | MIT, [LICENSE.cc-clip](LICENSE.cc-clip) | 클립보드 읽기와 이미지 전송 |
| [pngpaste](https://github.com/jcsalterego/pngpaste) | `67c39829fedb97397b691617f10a68af75cf0867`, 0.2.3 | BSD 2-Clause, [LICENSE.pngpaste](LICENSE.pngpaste) | macOS 클립보드에서 PNG 추출 |

- **cc-clip의 Go 의존성**은 `go.mod`와 `go.sum`으로 고정됩니다.
- **화면의 Rust 의존성**(gpui, gpui-kit, tray-icon, ureq, ed25519-dalek 등)은 `app/Cargo.lock`으로 고정됩니다. 라이선스 전문은 packaging할 때 모아 설치 폴더의 `licenses/LICENSE.Rust-crates.txt`에 넣습니다.
- **Pretendard** 글꼴은 SIL Open Font License 1.1입니다. 라이선스는 `app/assets/fonts/LICENSE.Pretendard`에 있습니다.
- **엔진**에는 Python과 PyInstaller의 실행 프로그램이 포함됩니다. Linux에서는 python-xlib도 포함됩니다. 라이선스는 `LICENSE.Python`, `LICENSE.PyInstaller`, `LICENSE.python-xlib`에 있습니다.

PyInstaller는 GPL이지만, GPL이 아닌 앱을 배포할 수 있도록 실행 프로그램에 예외를 둡니다. python-xlib는 LGPL이며 이 프로젝트에서 수정하지 않았습니다. 소스는 [python-xlib 0.33](https://github.com/python-xlib/python-xlib/tree/0.33)에서 받을 수 있습니다. 이 라이브러리를 바꾸려면 build 환경의 python-xlib를 수정하고 `scripts/package.py`로 다시 build하면 됩니다. 라이브러리 수정을 debug하기 위한 reverse engineering을 제한하지 않습니다.

Python 도구의 버전은 `pyproject.toml`과 `poetry.lock`에 고정되어 있습니다.
