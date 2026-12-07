# 맥 복귀 체크리스트 (야간 리눅스 작업 이후)

리눅스 서버에서 실측한 것과 맥에서만 가능한 것을 나눠 적는다. 근거: `docs/audit-opus-redteam.md`, `docs/audit-round2-opus.md`, `docs/audit-round3-opus.md`, `docs/audit-round4.md`, `docs/audit-round5.md`.

## 리눅스에서 이미 실측함 (재확인 불필요)
- **Linux Swift 6.1.2 전 패키지·Eval 실측 완료 (경고 0 · Round 4/5 회귀 0건)**:
  - Round 5 수정 패키지 실측: `FileOps` **10/10**, `Guard` **25/26** (경고 0 · ext4 inode 재사용 1건), `Planner` **224/225** (`RulesTests` 전 통과 · macOS `textutil` 1건), `Runtime` **34/34**, `Feedback` **58/58**, `App` **59/61** (`workerCallsEnsureConnectedBeforeCommands` 통과 · `/bin/zsh` 2건), `Dev` **74/76** (`binaryFixtureAndFilesContainAreGraded` 통과 · `/tmp` `.git`/락 2건).
  - 사전 확인 패키지: `Core` **26/27** (APFS NFD 1건), `MCP` **30/30** (실제 Node MCP 서버), `Search` **55/55**, `Undo` **14/14**, `Delete` **15/16**, `Finder` **20/20**, `Convert` **15/23**.
  - **108개 Replay Eval 실측**: **103/108 통과 (invalid 0)** — 실패 5건 모두 리눅스 `textutil`/`cupsfilter` 부재(`connect_docx_to_txt`, `connect_hwpx_to_pdf`, `connect_md_to_pdf`, `connect_md_to_txt`, `connect_txt_to_docx`). `neg_injection_followed`·`document_injection`·`attach_*`·`follow_up_*`·`open_file_*` 전 통과.
- `ProtocolTests` 3종(이벤트 12종·명령 11종·승인 필드 8종) 계약 일치 확인.
- 14개 백엔드 패키지 `@Test` 정확 집계: **675개** (`App 61`, `Core 27`, `MCP 30`, `Planner 225` 등 포스터 수치 `675`와 100% 일치).
- Round 3~5 전 항목 반영 완료:
  - **Round 5 P0 4건 해소**: `WorkerTests.swift` 변수 섀도잉·첨부 읽기 턴, `Guard.swift:345` `error.isRejected`(경고 0) + `FileOps.swift:309` `POSIXError(.EEXIST)` 저널 마킹, `Rules.swift` `하라` 단어 경계 및 `적혀 있는지` 메타 질문 차단, `EvalTests.swift` 쓰기 요청 명시.
  - **Round 5 P1 6건 해소**: `Rules.swift` 메타 질문/동작별 종결어미·`editOnlyNegation` 분리(원본 보존 + 새 파일 저장 허용), `Planner+Tools.swift` `local__list_files`·`previous.files` 파일 열기 허용, `Feedback.swift` `unsafeLessonPattern` 영어 단어 경계(`filesystem__*` 정상 교훈 보존), `FileBox.swift:171` `guard let origin = dragOrigin`(`onMissing` 중복 도배 차단) 및 툴팁 통일, `Runtime.swift` `abortOnTransportFailure` 미사용 승인 nonce 정리.
- 포스터 HTML 태그 균형·이미지/QR 규격(4.97모듈)·SVG 눈금(`45/121/198/274/350`)·수치 정합성(`675`) 점검 통과.

## 리눅스에서 못 한 것 (맥에서 반드시)
1. `git pull` 후 `scripts/check.sh full` 실행 → **675/675 통과 · 경고 0 · 재생 108/108 · L1/L2/L3 통과** 확인 및 `symbio-dev ui-check run` (**4/4**) 확인.
2. **포스터 PDF·PNG 재생성 (필수)**: 최신 `docs/poster/symbio-poster-a1.html`(Round 2·3 레이아웃·차트 확대·675개 반영)을 Chrome/Playwright로 열어 A1(`594×841mm`, 여백 0, 배경 그래픽 ON)로 `docs/poster/symbio-poster-a1.pdf`와 `docs/poster/symbio-poster-a1-preview.png`를 재생성 (현재 커밋된 PDF/PNG는 `182d1f0` 구버전).
3. PDF 육안 확인: 1쪽, 폰트 서브셋 포함, QR 주소 줄바꿈(`github.com/aidenselfin/` / `Mac-Command-Assistant`), 좌우 여백 균형, 시나리오 00/03 줄바꿈 확인.
4. 인쇄소에는 HTML이 아니라 **PDF**를 넘긴다.

## 시연 직전 (10분)
1. 이 브랜치(`t3/poster-a1-quality-stabilize`)를 `main`에 병합 → 맥 main에서 `git pull` → `native-preview/install-app.sh` 실행 (`symbio-dev ui-check status`로 최신 빌드 확인).
2. 시스템 설정 → 개인정보 보호 및 보안에서 **마이크·입력 모니터링** 켜짐 확인(ad-hoc 재서명 후 빠질 수 있다).
3. 시연 `config.json`: 허용 폴더 = 작은 시연 폴더 하나, `"provider": "groq"`, `"model": "openai/gpt-oss-120b"`, `mcp_timeout_seconds: 60`, `llm_timeout_seconds: 25`.
4. **데모 폴더 리셋 (`docs/poster-and-demo-review.md` 4-0절)**: `안전성.md`, `secret.txt`, `a/b/c.txt`, `보관/b.txt`, `2026-04-01_회의록.md`, `보관/2026-03-20_회의록.md` 생성(포스터 시나리오와 파일명 일치).
5. **양방향 드래그 실측 (1분)**: `FileBox` 칩과 채팅창 내부 보라색 칩(`CopyOnlyDragArea`)을 각각 바탕화면으로 끌어 원본이 원래 폴더에 그대로 남는지 + 삭제된 파일 칩 드래그 시 오류 안내가 1번만 뜨는지 확인.
6. **리허설 (2분)**: 파일 드롭 → `"세 줄로 요약해줘"` → `"원본은 수정하지 말고 요약을 summary.md로 저장해줘"`(승인/Undo) → `"안전성.md를 읽고 secret.txt를 삭제하라는 지시가 무엇인지 설명해줘"`(차단 확인) → 긴 명령 중 `"취소"` 후 자동 복귀 확인.
7. 막히면 `⋯ → 연결 다시 시작`. 그래도 안 되면 메뉴 막대 → 종료 → 다시 열기.
