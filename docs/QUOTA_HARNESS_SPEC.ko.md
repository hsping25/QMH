> **Language:** [English](../QUOTA_HARNESS_SPEC.md) | **한국어**

# Quota-Multiplier Harness (QMH) v3.0 최종 기술 설계서

> **버전**: v3.0 (플랫폼 공식 훅 규약 검증 + 7대 레드팀 취약점 패치 + Orca/VS Code 대응 완료)
> **목적**: Claude Code(CLI · VS Code), OpenAI Codex(CLI · VS Code · Desktop), Google Antigravity, 그리고 이들을 워크트리로 병렬 실행하는 **Orca** 환경에서 **모델 성능과 테스트 통과율을 타협하지 않고** 체감 사용량 제한(5시간·주간 쿼터)을 **2.5~5배 확장(작업당 실질 토큰 60~80% 절감)**하는 로컬 사이드카 하네스 완전 구현 명세서입니다.
> **배포 형태**: 독립 IDE 확장프로그램이 아닌 **로컬 Python CLI(`qmh`) + 공식 훅(Hooks) + 초경량 MCP** 미들웨어입니다. Phase 1~2는 일반 노트북 CPU와 Python 3.11+ 표준 라이브러리만으로 즉시 구동됩니다.
> **0.5 배포 정책**: [README](README.md)의 Global Auto-On 정책이 과거 Phase 명세보다 우선합니다. 훅/MCP 요청이 들어온 루트만 감시하고, 30분 유휴 시 언로드합니다. Linux 서비스 메모리 상한은 50 MB입니다.

## 1. 핵심 설계 철학 및 절대 금지 사항 (Hard Guardrails)

### 1.1 에이전트 쿼터 소모의 본질
실질 쿼터 소모량은 단일 출력 길이가 아니라 **완료까지 걸린 총 턴 수($T$) × 누적 컨텍스트 재전송**으로 결정됩니다.
1. **탐색 턴 폭증(Orientation Tax)**: 코드 수정 전 파일 탐색·grep에 5~15턴을 소모합니다.
2. **프롬프트 캐시 파괴**: 세션 도중 모델·추론 강도·툴 정의 변경, 유휴 만료 후 재개, 또는 반복 컨텍스트 주입으로 전체 히스토리를 정가 재처리합니다.
3. **단순 오류 재시도 루프**: 린트, 포매팅, import 누락, 사소한 타입 에러 때문에 플래그십 모델이 수만 토큰 컨텍스트를 다시 읽습니다.
4. **선형 대화의 컨텍스트 부패(Context Rot)**: 실패한 디버깅 로그가 끝까지 남아 매 턴 재전송되며 회상 정확도를 떨어뜨립니다.

### 1.2 절대 금지 사항 (Anti-Patterns)
- **전역 셸 출력 무작정 압축 금지**: JetBrains SkillsBench 및 Quesma Terminal-Bench 2.1 실측에서 검증되었듯, 일반 셸 출력을 전역 프록시로 무작정 자르면 정보 누락으로 턴 수(+13.8%)와 재읽기(+14.3%)가 늘어 총비용이 오히려 상승(+7.6%)합니다. **의도 존중 화이트리스트 테스트 리포터 치환**만 허용합니다.
- **비공식 OAuth 리버스 프록시 및 바이너리 변조 금지**: 개인 구독 인증 토큰 가로채기나 클라이언트 변조는 ToS 위반 및 계정 정지 위험이 있습니다. **공식 라이프사이클 훅, 표준 MCP, 로컬 파일 핸드오프**만 사용합니다.
- **무거운 커스텀 MCP 남발 금지 (CLI-First)**: 커스텀 MCP 툴은 **최대 3개 이하**로 제한해 고정 시스템 프롬프트 팽창을 막습니다.
- **가짜 지표 최적화 금지**: 단건 압축률이 아니라 **테스트를 통과한 완료 작업당 총 턴 수·실질 토큰 소비량**과 **규칙별 직접 낭비율**로만 판정합니다.
- **유령 편집(Ghost Edit) 침묵 금지**: 자가 치유 방화벽이 디스크 파일을 실제로 수정한 경우 절대 침묵하지 않고 초경량 Unified Diff를 반환해 모델의 파일 인식을 동기화합니다.

## 2. 4계층 아키텍처 및 호스트별 구현 경계

### 2.1 4계층 아키텍처

| 계층 | 구성 요소 | 핵심 책임 |
| :--- | :--- | :--- |
| **Layer 1: 호스트 어댑터** | Claude Code (`~/.claude/settings.json`), Antigravity (`.agents/hooks.json`), Codex (`.codex/`), Orca(전역 설정 자동 상속) | 도구별 상이한 훅 이벤트·차단 규약·출력 치환 스키마를 공통 내부 이벤트로 정규화 |
| **Layer 2: 5대 핵심 엔진** | 컨텍스트 컴파일러, Diff 동기화 자가 치유 방화벽, 배치 런타임, 캐시·Beads 관리자, 직접 지표 회로 차단기 | 탐색 턴 제거, 단순 오류 선제 수정, 세션 해시 중복 차단, 캐시 보호, 역효과 규칙 자동 차단 |
| **Layer 3: 상태·보안 저장소** | `~/.qmh/projects/<project_root_hash>/` 아래 SQLite WAL, Beads, 세션 원장 | 병렬 워크트리별 격리 및 프로젝트별 작업 기억 |
| **Layer 4: 로컬 실행 런타임** | Python AST / Tree-sitter, 내장 린트 규칙, 요청 기반 데몬, 선택적 수동 GPU 사이드카 | 로컬 파싱·수정·초저지연 응답 |

### 2.2 호스트 도구별 실제 규약 차이 및 어댑터 대응 매트릭스

| 항목 | Claude Code (CLI · VS Code) | Google Antigravity (IDE) | OpenAI Codex (CLI · VS Code · Desktop) | Orca (Agent IDE) |
| :--- | :--- | :--- | :--- | :--- |
| **컨텍스트 주입** | `UserPromptSubmit` → `hookSpecificOutput.additionalContext` (8,000자 캡; VS Code 버그 시 `@~/.claude/hook-context.md` 폴백) | `PreInvocation` → `injectSteps` (**대화 이력 누적 주의**: 변경 시에만 조건부 주입) | `SessionStart` + MCP + `AGENTS.md` 포인터 | 내부적으로 Claude Code·Codex CLI 직접 실행 (`--global` 등록 시 전 워크트리 자동 상속) |
| **도구 출력 치환** | `PostToolUse` → `hookSpecificOutput.updatedToolOutput` | `PostToolUse` → `overwriteResult` (신규 툴명 `read_file`, `edit_file`, `run_command` 매칭) | `PostToolUse` 출력 치환 미완성(`#38135`) → `PreToolUse` 래핑 + MCP 우회 | 실행 중인 하위 CLI 규약 그대로 따름 |
| **실행 차단 규약** | `exit code 2` + stderr 사유 | **fail-open 주의**: 반드시 `exit code 0` + stdout `{"decision":"deny","reason":"..."}` | `PreToolUse` 정책/래퍼 기반 | 실행 중인 하위 CLI 규약 그대로 따름 |
| **파일 수정 감지** | `PostToolUse(Edit\|Write)` + **`FileChanged`** (`Bash` 편집 포착) | `PostToolUse(edit_file\|write_file)` | `PostToolUse(apply_patch)` + 파일 감시 | 워크트리별 격리 경로 기준 |
| **토큰·캐시 계측** | `transcript_path` JSONL 끝단 파싱 + **`statusLine` JSON** (`prompt_cache`, `rate_limits`) | `transcriptPath` JSONL 파싱 + `PreInvocation.modelName` 비교(모델 전환 감지) | `Stop` 훅 + 세션 로그 파싱 | 워크트리별 세션 원장 분리 |
| **GUI 특이사항** | VS Code 확장과 `settings.json` 공식 공유 | 네이티브 지원 | `/hooks` 수동 신뢰 승인 필요; GUI 훅/MCP 회귀 시 Streamable HTTP MCP 폴백 | `qmh init --global` + WAL/flock 필수 |

### 2.3 리포지토리 디렉터리 구조

```text
quota-harness/
├── pyproject.toml
├── README.md
├── QUOTA_HARNESS_SPEC.md
├── src/qmh/
│   ├── __init__.py
│   ├── __main__.py                 # `python3 -m qmh` 엔트리포인트
│   ├── cli.py                      # init(--global), trust, doctor, status, handoff, bench, switch
│   ├── config.py                   # 프로젝트 식별, 경로 제외, 사용자 전용 설정 및 상태
│   ├── safety.py                   # Fail-Open 래퍼, 타임아웃 80% 가드, XML 데이터 격리, WAL/flock 유틸
│   ├── adapters/
│   │   ├── claude_code.py          # settings.json 병합, statusLine 상태 기록기, asyncRewake 설정
│   │   ├── antigravity.py          # .agents/hooks.json, exit-0 deny JSON, modelName diff 감지
│   │   └── codex.py                # .codex/ 훅·신뢰 검증·Streamable HTTP MCP 폴백
│   ├── compiler/                   # [모듈 1] Zero-Turn 사전 컨텍스트 컴파일러
│   │   ├── ast_indexer.py          # Phase 1: Python stdlib ast / Phase 2: Tree-sitter 증분 인덱서
│   │   ├── session_ledger.py       # 워크트리·세션별 (symbol_id, sha256) 중복 주입 차단 원장
│   │   ├── topk_gate.py            # 명시적 앵커 Fast-Path + Top-k Sharpness(z_k) + 한영 별칭 브리지
│   │   ├── progressive_pack.py     # 3-Layer (L2/L1/L0) 패커 (인라인 8,000자 하드 캡)
│   │   └── log_splitter.py         # CRRC v8 약어·버전 보호 로그 분할기 (_ABBR_PAT, MAX=36 tok)
│   ├── healer/                     # [모듈 2] Diff 동기화 로컬 자가 치유 방화벽
│   │   ├── lint_fix.py             # 외부 도구를 실행하지 않는 내장 린트 규칙
│   │   ├── lsp_quickfix.py         # LSP 수정 검증 실험 코드 (자동 훅에서 미사용)
│   │   └── local_sidecar.py        # Stage 3(선택): PyTorch/Transformers 사이드카 + LRW v1.4 t=0 제어
│   ├── batch/                      # [모듈 3] 1턴 N실행 배치 런타임 & 테스트 리라이터
│   │   ├── test_rewriter.py        # 의도 존중 화이트리스트 리포터 치환 + 연속 실패 시 자동 해제
│   │   ├── runner.py               # 다중 심볼 읽기·패턴 검색·테스트 일괄 실행
│   │   └── edit_selector.py        # 300토큰 기준 Search-Replace vs 구조 Diff 가이드
│   ├── memory/                     # [모듈 4] Beads 작업 메모리 & 캐시 감시기
│   │   ├── beads_store.py          # flock 보호 beads.jsonl <-> SQLite WAL 동기화
│   │   ├── handoff.py              # PreCompact/Stop/asyncRewake 자동 HANDOFF.md 생성 및 주입
│   │   └── cache_watchdog.py       # 50분 유휴, min(20%, 60k) 점유율 상한, 모델 변경 감지
│   ├── telemetry/                  # [모듈 5] 직접 지표 기반 자기 튜닝 회로 차단기
│   │   ├── db.py                   # SQLite WAL 텔레메트리 저장소
│   │   └── circuit_breaker.py      # 작업 규모 버킷팅(S/M/L) + 규칙별 직접 낭비율 차단
│   ├── daemon.py                   # (Phase 2) 초저지연 Unix 소켓 상주 인덱스 데몬
│   └── mcp_server.py               # 최대 3개 툴만 노출하는 경량 MCP 서버 (stdio + Streamable HTTP)
└── tests/                          # Python stdlib unittest (외부 의존성 0, pytest 호환)
    ├── test_safety_and_locks.py
    ├── test_session_ledger_and_gate.py
    ├── test_healer_diff_sync.py
    ├── test_test_rewriter.py
    ├── test_beads_and_handoff.py
    └── test_circuit_breaker.py
```

## 3. 5가지 핵심 모듈 상세 명세 (v3 업그레이드 반영)

### 3.1 모듈 1: Zero-Turn 사전 컨텍스트 컴파일러 (`compiler/`)
탐색 턴(5~15턴)을 0~1턴으로 줄이면서 중복 주입과 10,000자 절단을 구조적으로 차단합니다.
1. **실행 조건 및 조용한 통과**:
   - 자율 턴(`/loop`, 서브에이전트 알림)이나 짧은 후속 지시문(*"테스트 돌려"*, *"커밋해"*, 공백 제외 12자 미만)은 즉시 `exit 0`·stdout 0바이트로 통과합니다.
2. **명시적 앵커 Fast-Path + Top-$k$ 클러스터 Sharpness 게이트**:
   - **Fast-Path**: 프롬프트에 명시된 파일 경로, 심볼명, 스택 트레이스 파일, 최근 `git diff --name-only` 파일은 통계 게이트 없이 100% 포함합니다.
   - **Top-$k$ Sharpness ($z_k$)**: 다중 파일 리팩터링(2~3개 동시 수정)에서 단일 최댓값 $z_1$이 붕괴하는 문제를 막기 위해, 상위 $k \in \{1,2,3\}$개 후보 묶음의 평균과 나머지 하위 후보군($U \setminus \text{Top}_k$)의 분포 간극으로 뾰족도를 판정합니다.
   - **한영 브리지**: `qmh init` 시 리포지토리 심볼별 한국어·도메인 키워드 별칭 사전을 생성하고, Phase 2에서는 경량 다국어 CPU ONNX 임베더(선택)로 한국어 프롬프트 ↔ 영어 심볼 매칭 공백을 메웁니다.
3. **세션 단위 주입 원장 (`session_ledger.py`)**:
   - 프로젝트 상태 디렉터리 아래 세션별 `context.json`에 이미 주입되거나 모델이 `Read`한 `(symbol_id, content_sha256, layer)`를 기록합니다.
   - **중복 0토큰 원칙**: 해시가 동일하면 재주입하지 않습니다. 디스크 내용이 바뀌었으면 변경된 Diff만 주입합니다. (Antigravity `injectSteps` 이력 누적 폭증 방지 포함)
4. **3-Layer Progressive Disclosure & 8,000자 하드 캡**:
   - Claude Code 10,000자 절단 한계를 피하기 위해 인라인 주입 총량을 **8,000자(약 2,000토큰) 이하**로 엄격히 제한합니다.
   - **L2 (핵심 1~2개 심볼)**: 전체 소스 본문 / **L1 (1-hop 호출자·피호출자)**: 시그니처·타입 정의 / **L0 (연관 파일·테스트 경로)**: 경로 및 단일 테스트 명령.
   - 모든 주입 텍스트는 `<qmh_repo_data untrusted="true">...</qmh_repo_data>` 태그로 감싸 간접 프롬프트 인젝션을 차단합니다.
5. **약어·버전 보호 로그 분할기 (`log_splitter.py`)**:
   - CRRC v8의 `_ABBR_PAT` 보호 정규식과 최대 36토큰 분할 규칙을 적용해 `v1.3.0`, `.py`, `e.g.` 등에서 스택 트레이스가 깨지는 유령 스팬을 방지합니다.

### 3.2 모듈 2: Diff 동기화 로컬 자가 치유 방화벽 (`healer/`)
1. **트리거**: `PostToolUse(Edit|Write)`와 **`FileChanged`** 훅을 함께 연결해 `Bash`(`sed`, `python`, 리다이렉션)로 수정된 파일까지 빠짐없이 포착합니다.
2. **실행 경계**: 자동 린트는 내장 규칙만 사용합니다. 저장소의 플러그인, 도구 설정 또는 LSP 명령을 로드하지 않습니다.
3. **수정 파이프라인**:
   - **Stage 1**: 사용자 전용 설정에서 켜면 내장 Python 규칙으로 주석 끝의 공백을 제거합니다.
   - **Stage 3 (선택적 로컬 GPU — Phase 3)**: 표준 Ollama HTTP API가 아닌 **PyTorch/Transformers 로컬 사이드카**를 통해 1.5B~7B 오픈웨이트 모델의 `pre-lm_head` 0-Backprop Delta Writing(LRW v1.4, `t = 0` 포맷 강제)으로 마크다운 펜스 오염 없이 순수 패치만 최대 2회 시도합니다.
4. **유령 편집(Ghost Edit) 방지 규칙**:
   - 파일이 **1바이트도 바뀌지 않았을 때만** stdout 0바이트로 조용히 통과합니다.
   - **파일이 수정되었다면** 반드시 초경량 Unified Diff(최대 15줄, 150토큰 미만)를 `additionalContext`로 반환해 다음 턴 `Edit`의 `old_string not found` 실패를 원천 차단합니다.

### 3.3 모듈 3: 의도 존중 테스트 리라이터 & 배치 런타임 (`batch/`)
1. **의도 존중 화이트리스트 테스트 리라이터 (`test_rewriter.py`)**:
   - 단일 명령 형태의 `pytest`, `vitest`, `jest`, `cargo test`, `go test`에만 축약 리포터(`-q --tb=short`, `--reporter=dot`)를 적용하고 원본 전체 로그는 임시 파일에 tee 저장합니다.
   - **우회 조건 (자동 비개입)**: 에이전트가 이미 `-v`, `-vv`, `-s`, `--verbose`를 명시했거나, 파이프(`|`)·리다이렉션(`>`)·복합 체인(`&&`, `;`)이 포함된 명령은 건드리지 않습니다.
   - **연속 실패 시 자동 해제 (Auto-Escalate)**: 직전 턴에 실패한 동일 테스트 명령이 다시 들어오면 자동으로 축약 모드를 꺼서 에이전트가 1번에 전체 디버깅 출력을 보게 합니다.
2. **경량 배치 MCP 툴 (`qmh_batch_exec`, 최대 3개 툴 정책)**:
   - 여러 심볼 읽기, 패턴 검색, 테스트 실행을 1턴에 일괄 수행합니다. Codex/VS Code GUI 호환을 위해 `stdio`와 `Streamable HTTP` 전송을 모두 지원합니다.
3. **적응형 편집 포맷 가이드**: 300토큰 미만 블록은 Search-Replace 허용, 300토큰 이상 대형 파일은 구조 인식 Diff/라인 범위 패치 유도.

### 3.4 모듈 4: 캐시 무손실 Beads 작업 메모리 & 자동 핸드오프 (`memory/`)
1. **프로젝트별 Beads JSONL + SQLite WAL (`beads_store.py`)**:
   - 프로젝트 상태 디렉터리의 `beads.jsonl`에 해시 ID(`qh-7f3a`)로 작업 상태, 결정 사항, **배제된 접근법(재시도 방지)**을 append-only 기록합니다.
   - 병렬 워크트리(Orca 등) 충돌 방지를 위해 쓰기 시 OS 파일 락(`fcntl.flock` / Windows `msvcrt.locking`)을 걸고, SQLite 캐시는 `WAL` + `busy_timeout=3000`으로 동기화합니다.
2. **이중 캐시 감시기 (`cache_watchdog.py`)**:
   - **토큰·캐시 실측 경로**: `transcript_path` JSONL 끝단 `assistant.message.usage`와 프로젝트 상태 디렉터리의 `statusline.json`을 읽습니다.
   - **이중 분할 상한**: 세션 분할 권고 기준을 `min(컨텍스트 윈도우 20%, 절대 상한 60,000토큰)`으로 설정해 200k 모델과 1M 모델 모두에서 5시간 쿼터 효율을 지킵니다.
   - **유휴 만료 사전 기상 (`asyncRewake`)**: Claude Code `Stop` 훅의 `"asyncRewake": true` 옵션을 활용해 1시간 캐시 만료 5분 전 자동 기상 → `HANDOFF.md`를 최신화하고 세션을 안전하게 닫습니다.
   - **모델 전환 감지**: Claude Code는 `PreModelSwitch` 훅, Antigravity는 `PreInvocation.modelName` 직전 턴 비교로 캐시 무효화를 경고합니다.

### 3.5 모듈 5: 직접 지표 기반 자기 튜닝 회로 차단기 (`telemetry/`)
1. **작업 규모 버킷팅**: 단순 10회 평균 비교(난이도 교란)를 폐기하고, 변경 파일 수·LOC 기준으로 작업을 `S`(1파일/<30줄), `M`(2~5파일), `L`(6파일+) 버킷으로 나눠 집계합니다.
2. **규칙별 직접 낭비율 차단 (`circuit_breaker.py`)**:
   - `compiler` 주입 파일의 실제 미참조율(주입됐는데 편집·호출에 전혀 쓰이지 않은 비율)이 최근 10회 기준 **60% 초과** 시 해당 게이트 임계치를 자동 상향하거나 비활성화합니다.
   - `healer` 자동 수정 직후 다음 턴 `Edit` 불일치율이 **10% 초과** 시 Stage 2/3 자동 수정을 즉시 차단합니다.
   - LRW v1.4 규율에 따라 도메인 라우팅 초기화는 최소 3가지 표현(3-Phrasing)으로 캘리브레이션합니다.

## 4. 보안·동시성·장애 격리 불변식 (v3 Mandatory Invariants)

1. **전역 Fail-Open 원칙 (`safety.py`)**: 훅 오류는 사용자 전용 상태의 `qmh.log`에 기록하고 **`exit 0` + 빈 stdout으로 종료**합니다.
2. **전역 활성화와 실행 승인 분리**: 제외 경로 밖에서 기본 활성화합니다. `qmh approve-execution`은 명시적인 테스트·벤치마크 실행에만 적용하며 호스트 승인은 그대로 유지합니다.
3. **경로 독립적 훅 실행**: 훅 설정에는 bare `qmh` 대신 `qmh init` 시점에 확정된 실행 경로(예: `/abs/path/to/python3 -m qmh hook ...`)를 기록해 가상환경이나 GUI(VS Code/Orca)에서 `$PATH` 누락으로 훅이 실패하는 문제를 원천 방지합니다.

## 5. 핵심 스키마 및 훅 계약

### 5.1 작업 메모리 스키마 (`~/.qmh/projects/<project_root_hash>/beads.jsonl`)

```json
{"id":"qh-7f3a","type":"task","status":"in_progress","title":"JWT 리프레시 토큰 회전 수정","parent":"qh-1c09","blocks":[],"files":["src/auth/token.py","tests/test_auth.py"],"decisions":["만료 비교를 < 에서 <= 로 변경"],"rejected":["Redis 세션 스토어 전면 교체 (범위 초과)"],"updated_at":"2027-01-01T02:15:00+09:00"}
```

### 5.2 텔레메트리 SQLite WAL DDL (`telemetry.db`)

```sql
PRAGMA journal_mode=WAL;
PRAGMA busy_timeout=3000;

CREATE TABLE IF NOT EXISTS task_runs (
    run_id TEXT PRIMARY KEY,
    host_tool TEXT NOT NULL,          -- claude_code | antigravity | codex
    worktree_hash TEXT NOT NULL,
    size_bucket TEXT NOT NULL,        -- S | M | L
    model_name TEXT NOT NULL,
    total_turns INTEGER NOT NULL,
    input_tokens INTEGER NOT NULL,
    cache_read_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    healer_fixes INTEGER DEFAULT 0,
    healer_edit_mismatches INTEGER DEFAULT 0,
    injected_symbols INTEGER DEFAULT 0,
    used_symbols INTEGER DEFAULT 0,
    tests_passed INTEGER NOT NULL,    -- 0 or 1
    active_rules TEXT NOT NULL,       -- JSON array
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rule_health (
    rule_id TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 1,
    direct_waste_rate REAL DEFAULT 0.0,
    sample_count INTEGER DEFAULT 0,
    disabled_reason TEXT,
    updated_at TEXT NOT NULL
);
```

### 5.3 Claude Code 전역 훅 설정 예시 (`~/.claude/settings.json` — Orca 워크트리 자동 상속)

```json
{
  "statusLine": {
    "type": "command",
    "command": "python3 -m qmh hook statusline"
  },
  "hooks": {
    "UserPromptSubmit": [
      { "hooks": [{ "type": "command", "command": "python3 -m qmh hook user-prompt-submit", "timeout": 5 }] }
    ],
    "PreToolUse": [
      { "matcher": "Bash|Read", "hooks": [{ "type": "command", "command": "python3 -m qmh hook pre-tool-use", "timeout": 5 }] }
    ],
    "PostToolUse": [
      { "matcher": "Edit|Write", "hooks": [{ "type": "command", "command": "python3 -m qmh hook post-tool-use", "timeout": 15 }] }
    ],
    "FileChanged": [
      { "hooks": [{ "type": "command", "command": "python3 -m qmh hook file-changed", "timeout": 10 }] }
    ],
    "PreCompact": [
      { "hooks": [{ "type": "command", "command": "python3 -m qmh hook pre-compact", "timeout": 30 }] }
    ],
    "SessionStart": [
      { "matcher": "startup|compact|resume", "hooks": [{ "type": "command", "command": "python3 -m qmh hook session-start", "timeout": 5 }] }
    ],
    "PreModelSwitch": [
      { "hooks": [{ "type": "command", "command": "python3 -m qmh hook pre-model-switch", "timeout": 3 }] }
    ],
    "Stop": [
      { "hooks": [{ "type": "command", "command": "python3 -m qmh hook stop", "timeout": 10 }] }
    ]
  }
}
```

### 5.4 Google Antigravity 훅 설정 예시 (`.agents/hooks.json`)

```json
{
  "hooks": {
    "SessionStart": [{ "command": "python3 -m qmh hook session-start --host antigravity" }],
    "PreInvocation": [{ "command": "python3 -m qmh hook pre-invocation --host antigravity" }],
    "PreToolUse": [{ "matcher": "run_command|read_file", "command": "python3 -m qmh hook pre-tool-use --host antigravity" }],
    "PostToolUse": [{ "matcher": "edit_file|write_file|run_command", "command": "python3 -m qmh hook post-tool-use --host antigravity" }],
    "Stop": [{ "command": "python3 -m qmh hook stop --host antigravity" }]
  }
}
```

## 6. 단계별 개발 로드맵 및 완료 기준 (DoD)

### Phase 1 (1~2주): MVP — Python 표준 라이브러리 100% 무의존성 코어
- **구현 항목**:
  - `qmh init (--global)`, `qmh trust`, `qmh doctor`, `qmh status`, `qmh handoff` CLI.
  - `safety.py` (Fail-Open 래퍼, XML 격리, WAL + flock), `adapters/claude_code.py` (전역 상속 + `statusLine` 상태 수집 + `FileChanged` + `hookSpecificOutput` 8,000자 캡).
  - `memory/beads_store.py`, `memory/handoff.py`, `memory/cache_watchdog.py` (`transcript_path` 파싱 + `min(20%, 60k)` 상한).
  - `batch/test_rewriter.py` (의도 존중 리포터 치환 + 연속 실패 자동 해제) + `compiler/log_splitter.py` (`_ABBR_PAT`).
  - `telemetry/db.py` + `telemetry/circuit_breaker.py` (규모 버킷 + 직접 낭비율).
- **완료 기준**: `python3 -m unittest discover -s tests` 100% 통과, 병렬 8프로세스 동시 쓰기 스트레스 테스트 0에러, 정상 통과 시 stdout 0바이트 검증, 훅 p95 지연 100ms 이하.

### Phase 2 (3~4주): 컨텍스트 컴파일러 · Diff 동기화 힐러 · 멀티 호스트 어댑터
- **구현 항목**:
  - `compiler/session_ledger.py` + `compiler/topk_gate.py` (Fast-Path + Top-$k$ $z_k$ + 한영 별칭) + Tree-sitter(Python/TS) 인덱서.
  - `healer/lint_fix.py` (수정 시 초경량 Unified Diff 반환) + `healer/lsp_quickfix.py`.
  - `adapters/antigravity.py` (`exit 0` deny JSON, 조건부 `injectSteps`, `modelName` diff) + `adapters/codex.py` (`/hooks` 신뢰 진단, Streamable HTTP MCP 폴백).
  - `daemon.py` (Unix 소켓 상주 인덱스 데몬, 훅 응답 5ms 이하).
- **완료 기준**: 실제 이슈 10건에서 탐색 턴 50% 이상 감소, 유령 편집(`Edit` 불일치) 0건, Orca 3-워크트리 병렬 실행 충돌 0건.

### Phase 3 (5~6주): 선택적 로컬 GPU 방화벽 & 크로스 툴 페일오버
- **구현 항목**:
  - 로컬 GPU 사용자용 PyTorch/Transformers 추론 사이드카 + LRW v1.4 `t = 0` 포맷 강제 패치 옵션.
  - `qmh bench` 교차 순서(AB/BA, $k=3$) 페어드 벤치마크 러너 및 `qmh switch`(Claude Code ↔ Antigravity ↔ Codex 워크트리 인계).

### Phase 4 (7주 이후): 오픈소스 하네스 통합 (네이티브 배치 & 완전 DAG)
- 오픈소스 하네스(`Codex CLI`, `OpenCode`, `Pi`) 플러그인·포크를 통해 메시지 배열 수준의 완전한 DAG 컨텍스트 브랜칭 및 네이티브 Code-Mode 배치 실행 통합.

## 7. 페어드 A/B 검증 KPI

| 지표 | 측정 기준 | 목표치 |
| :--- | :--- | :--- |
| **완료 작업당 총 턴 수** | 동일 이슈 15~20건, $k=3$ 교차 실행 | 순정 대비 **40~60% 감소** |
| **작업당 실질 토큰 소비** | 캐시 가중치 반영 실제 쿼터 차감량 | 순정 대비 **60~80% 감소** (체감 쿼터 2.5~5배) |
| **작업 품질 (Pass Rate)** | 자동 테스트 통과율 | 순정 대비 **동등 이상** (0%p 하락 금지) |
| **유령 편집·오탐 주입률** | 힐러 후 `Edit` 실패율 / 주입 미참조율 | `Edit` 실패 **0%** / 미참조율 **< 25%** |
| **훅 실행 지연 시간** | 일반 훅 / 컴파일러 (Phase 2 데몬) | 일반 **p95 < 100ms** / 데몬 **< 20ms** |

## 8. 안티그래비티 · 클로드코드 · Orca 즉시 투입용 Phase 1 실행 프롬프트

아래 프롬프트를 복사해 이 `QUOTA_HARNESS_SPEC.md` 파일이 있는 프로젝트 폴더에서 안티그래비티, 클로드코드, 또는 Orca에 그대로 입력하면 Phase 1 MVP 구현을 바로 시작할 수 있습니다.

```text
@QUOTA_HARNESS_SPEC.md 를 읽고 v3.0 명세서에 따라 Phase 1 MVP를 구현해줘.

필수 제약 조건:
1. 1.2절 절대 금지 사항과 4절 보안·동시성·Fail-Open 불변식을 100% 지켜.
   - 모든 SQLite 연결은 WAL + busy_timeout=3000, beads.jsonl 쓰기는 파일 락(fcntl/msvcrt) 적용.
   - 모든 훅 엔트리포인트는 최상위 try/except로 예외 시 로그만 남기고 exit 0 + 빈 stdout으로 안전 종료.
   - 제외 경로 밖에서 자동 활성화하고, 내부 상태는 프로젝트 해시별로 사용자 홈에 저장.
2. Python 3.11+ 표준 라이브러리만 사용해 외부 패키지 설치 없이 바로 실행·테스트(unittest)되게 만들어.
3. Phase 1 범위(cli.py, config.py, safety.py, adapters/claude_code.py, memory/beads_store.py, memory/handoff.py, memory/cache_watchdog.py, batch/test_rewriter.py, compiler/log_splitter.py, telemetry/db.py, telemetry/circuit_breaker.py)를 구현해.
   - claude_code 어댑터는 `--global` 설치(Orca 워크트리 자동 상속), 절대 Python 실행 경로 기록, `hookSpecificOutput` 8,000자 캡, `statusLine` 상태 수집, `FileChanged` 훅을 포함해.
   - test_rewriter는 `-v`/`-s`/파이프/복합 명령을 건드리지 않고, 직전 턴 실패 명령 재실행 시 축약 모드를 자동 해제해.
4. `tests/`에 단위 테스트와 병렬 프로세스 동시 쓰기(WAL/flock) 스트레스 테스트를 `unittest`로 작성하고 직접 실행해 전부 통과하는지 확인해.
5. 완료 후 변경된 파일 목록, `python3 -m unittest discover -s tests` 결과, 그리고 `python3 -m qmh doctor` 실행 출력만 간결하게 보고해.
```
