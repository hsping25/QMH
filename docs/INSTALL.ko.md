> **Language:** [English](../INSTALL.md) | **한국어** | [日本語](INSTALL.ja.md) | [简体中文](INSTALL.zh-CN.md)

# QMH 빠른 설치

ZIP을 풀면 나오는 폴더에서 설치합니다. **Python 3.11 이상**이 필요하며, `pip` 설치나 관리자 권한은 필요하지 않습니다. 설치에 사용할 Python은 압축을 푼 폴더 밖에 있어야 합니다.

## Windows

`install.cmd`를 더블클릭합니다. 또는 명령 프롬프트에서:

```bat
install.cmd
install.cmd status
```

QMH는 작업 스케줄러에서 로그인 시 무창으로 시작합니다. 창 없는 실행에는 표준 Python 설치에 포함된 `pythonw.exe`가 필요합니다.

## Linux · macOS

터미널에서 압축을 푼 폴더로 이동해 실행합니다.

```sh
sh install.sh
sh install.sh status
```

Linux는 `systemd --user`로 실행합니다. Cinnamon/XApp과 GTK 3가 있는 환경에서는 트레이에 아이콘이 표시되며, 클릭으로 QMH를 켜고 끌 수 있습니다. macOS는 `launchd`의 사용자 LaunchAgent로 로그인 시 시작합니다.

## 사용 및 관리

- 설치 시 작업 폴더를 지정할 필요가 없습니다. 현재 계정의 지원 에이전트에서 프로젝트를 열면 자동으로 활성화됩니다. 시스템·다운로드·임시·SSH 경로는 제외되며, ZIP을 다운로드 폴더에서 바로 설치할 수 있습니다.
- 인덱스, 세션 원장, `HANDOFF.md`, `beads.jsonl`은 `~/.qmh/projects/<프로젝트_해시>/`에 저장됩니다. 프로젝트를 연 상태에서 `qmh status --json`을 실행하면 `state_dir`로 확인할 수 있습니다.
- 설치 후 `qmh status`와 `qmh doctor`로 연결을 확인합니다. 설치 프로그램은 이미 설치된 에이전트만 찾으며, 호스트가 요구하는 훅·MCP 승인은 해당 에이전트에서 처리합니다.
- `qmh off` / `qmh on`으로 중지·재개하고, `qmh uninstall`로 설치한 서비스와 등록 설정을 제거합니다. `qmh`가 `PATH`에 없다면 `sh install.sh off` 또는 `install.cmd off`처럼 설치 프로그램 뒤에 `status`, `doctor`, `off`, `on`, `uninstall`을 붙여 실행할 수 있습니다.
- 업데이트는 새 버전 ZIP을 풀고 같은 설치 명령을 실행하면 됩니다. 일시 중지 상태와 기존 데이터는 유지됩니다. 설치가 끝나면 ZIP과 압축을 푼 폴더를 지워도 실행됩니다.
