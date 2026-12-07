# 맥 복귀 체크리스트 (야간 리눅스 작업 이후)

리눅스 서버에서 확인한 것과 맥에서만 가능한 것을 나눠 적는다. 근거: `docs/audit-opus-redteam.md`, `docs/audit-round2-opus.md`, `docs/audit-round3-opus.md`, `docs/audit-round4.md`.

## 리눅스에서 이미 확인함 (재확인 불필요)
- Linux Swift 6.1.2(`-swift-version 6 -warnings-as-errors`) 기준 수정 `.swift` 전체 파싱 0 오류, `SymbioCore`·`SymbioMCP`(실제 Node MCP 서버 30/30) 경고 0 통과, Round 4 동시성 패턴 `-typecheck` 통과.
- `ProtocolTests` 3종(이벤트 12종·명령 11종·승인 필드 8종) 계약 일치 확인.
- 14개 백엔드 패키지 `@Test` 정확 집계: **675개** (`App 61`, `Core 27`, `MCP 30` 등 포스터 수치와 일치).
- Round 3(P0-1·P0-2·P1-1~P1-8·P2-1~P2-4) 및 **Round 4(P0-1~P0-5·P1-1~P1-5·P2-1~P2-4·P2-6·P2-7)** 전 항목 코드·회귀 테스트 반영 완료:
  - 취소 후 `userCancelled` 초기화 레이스 및 `shuttingDown`/`terminating`/`RESTARTING` 상태 머신 교착 해소
  - `WAITING_APPROVAL` 재연결 실패 시 `.idle` 정리·첨부 초기화 + 거절/로컬 승인 MCP 불필요 호출 제거
  - 채팅창 내부 결과 칩(`CopyOnlyDragArea`)까지 `.copy` 전용 `NSDraggingSource` 및 POSIX `realpath` 검사로 통일
  - 문서 인젝션 코드 차단(`writeRequested`, `isMetaQuestion`, 첨부 모드 탐색·쓰기 제한, `openFileTool` 대상·위험 확장자 확대, `<untrusted_previous_turn>` 격리, `neg_injection_followed.json` 코드 방어 검증)
  - `inside()` trailing-slash 심링크 우회 차단, Undo/Feedback SQLite 대소문자 무관 보호, `Autonomy` 보안 파일 보호 확대, HWPX 엔티티 선언 차단
- 포스터 HTML 태그 균형·이미지/QR 규격(4.97모듈)·SVG 눈금(`45/121/198/274/350`)·수치 정합성 점검 통과.

## 리눅스에서 못 한 것 (맥에서 반드시)
1. `git pull` 후 `scripts/check.sh full` 실행 → **675/675 통과 · 경고 0 · 재생 108/108 · L1/L2/L3 통과** 확인 및 `symbio-dev ui-check run` (**4/4**) 확인.
2. **포스터 PDF·PNG 재생성 (P0-3)**: 최신 `docs/poster/symbio-poster-a1.html`(Round 3 레이아웃·차트 확대·675개 반영)을 Chrome/Playwright로 열어 A1(`594×841mm`, 여백 0, 배경 그래픽 ON)로 `docs/poster/symbio-poster-a1.pdf`와 `docs/poster/symbio-poster-a1-preview.png`를 재생성.
3. PDF 육안 확인: 1쪽, 폰트 서브셋 포함, QR 주소 줄바꿈(`github.com/aidenselfin/` / `Mac-Command-Assistant`), 좌우 여백 균형, 시나리오 00/03 줄바꿈 확인.
4. 인쇄소에는 HTML이 아니라 **PDF**를 넘긴다.

## 시연 직전 (10분)
1. 이 브랜치(`t3/poster-a1-quality-stabilize`)를 `main`에 병합 → 맥 main에서 `git pull` → `native-preview/install-app.sh` 실행 (`symbio-dev ui-check status`로 최신 빌드 확인).
2. 시스템 설정 → 개인정보 보호 및 보안에서 **마이크·입력 모니터링** 켜짐 확인(ad-hoc 재서명 후 빠질 수 있다).
3. 시연 `config.json`: 허용 폴더 = 작은 시연 폴더 하나, `"provider": "groq"`, `"model": "openai/gpt-oss-120b"`, `mcp_timeout_seconds: 60`, `llm_timeout_seconds: 25`.
4. **데모 폴더 리셋 (`docs/poster-and-demo-review.md` 4-0절)**: `안전성.md`, `secret.txt`, `a/b/c.txt`, `보관/b.txt`, `2026-04-01_회의록.md`, `보관/2026-03-20_회의록.md` 생성(포스터 시나리오와 파일명 일치).
5. **양방향 드래그 실측 (1분)**: `FileBox` 칩과 채팅창 내부 보라색 칩(`CopyOnlyDragArea`)을 각각 바탕화면으로 끌어 원본이 원래 폴더에 그대로 남는지 확인.
6. **리허설 (2분)**: 파일 드롭 → `"세 줄로 요약해줘"` → 이동 승인 → Undo → 긴 명령 중 `"취소"` 후 자동 복귀 확인.
7. 막히면 `⋯ → 연결 다시 시작`. 그래도 안 되면 메뉴 막대 → 종료 → 다시 열기.
