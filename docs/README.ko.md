> **Language:** [English](../README.md) | **한국어** | [日本語](README.ja.md) | [简体中文](README.zh-CN.md)

# Quota-Multiplier Harness (QMH)

**코딩 에이전트용 100% 로컬·무과금 쿼터 최적화 사이드카** — Claude Code, Google Antigravity, OpenAI Codex, OpenCode, Cursor, Orca, Cline, Roo Code, Zed에서 모델 성능과 테스트 통과율을 유지하면서 불필요한 탐색 턴, 캐시 미스, 중복 컨텍스트 전송을 줄입니다.

## 주요 특징
- **실측 절감 결과 (`GPT-6.2 Sol xhigh`, 초기 2과제 페어드 비교, 테스트 통과율 100%)**: 총 턴 수 **-32.4%** (37 → 25), 캐시 읽기 토큰 **-54.9%** (832,478 → 375,594), 출력 토큰 **-37.6%** (4,446 → 2,774).
- **외부 의존성 0**: Python 3.11+ 표준 라이브러리와 SQLite WAL, OS 파일 락만으로 동작하며 예외 시 항상 Fail-Open(`exit 0`)으로 에이전트를 보호합니다.
- **PC 전체 자동 적용**: 설치 한 번으로 지원 에이전트의 모든 일반 프로젝트에 자동 적용되며, 시스템·임시·다운로드·SSH 경로는 자동 제외됩니다. 모든 상태는 `~/.qmh/projects/<해시>/`에 저장되어 프로젝트 폴더를 더럽히지 않습니다.
- **API 키·추가 구독 불필요**: 기존에 로그인해 둔 에이전트 세션과 공식 훅·플러그인·경량 MCP만 사용합니다.

## 빠른 시작

```sh
# Linux / macOS
sh install.sh

# Windows (또는 install.cmd 더블클릭)
install.cmd
```

설치 확인 및 관리:

```sh
qmh status
qmh doctor
qmh off        # 일시 중지
qmh on         # 재개
qmh uninstall  # 완전 제거
```

자세한 설치 안내: [docs/INSTALL.ko.md](INSTALL.ko.md) · 기술 설계서: [docs/QUOTA_HARNESS_SPEC.ko.md](QUOTA_HARNESS_SPEC.ko.md) · 영문 전체 매뉴얼: [README.md](../README.md)

## 초기 실측 벤치마크 (`GPT-6.2 Sol xhigh`, OpenCode)

| 과제 | 조건 | 테스트 | 총 턴 수 | 입력 토큰 | 캐시 읽기 토큰 | 출력 토큰 | 컴파일러 주입 |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| Task 1 | OFF | 통과 | 19 | 57 | 436,954 | 1,987 | — |
| Task 1 | ON (업데이트 후) | 통과 | 14 | 42 | 259,995 | 1,754 | 2,318자 |
| Task 2 | OFF | 통과 | 18 | 54 | 395,524 | 2,459 | — |
| Task 2 | ON (업데이트 후) | 통과 | 11 | 33 | 115,599 | 1,020 | 0자 |

## 라이선스

[MIT License](../LICENSE)
