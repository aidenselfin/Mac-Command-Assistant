# 맥 복귀 체크리스트 (야간 리눅스 작업 이후)

리눅스 서버에서 실측한 것과 맥에서만 가능한 것을 나눠 적는다. 근거: `docs/audit-opus-redteam.md`, `docs/audit-round2-opus.md`, `docs/audit-round3-opus.md`, `docs/audit-round4.md`, `docs/audit-round5.md`, `docs/audit-round6-final-signoff.md` (**최종 Sign-Off: Go, P0 0건**).

## 리눅스에서 이미 실측함 (재확인 불필요)
- **Linux Swift 6.1.2 전 패키지·Eval 실측 완료 (경고 0 · Round 4/5 회귀 0건)**:
  - Round 5 수정 패키지 실측: `FileOps` **10/10**, `Guard` **25/26** (경고 0 · ext4 inode 재사용 1건), `Planner` **224/225** (`RulesTests` 전 통과 · macOS `textutil` 1건), `Runtime` **34/34**, `Feedback` **58/58**, `App` **59/61** (`workerCallsEnsureConnectedBeforeCommands` 통과 · `/bin/zsh` 2건), `Dev` **74/76** (`binaryFixtureAndFilesContainAreGraded` 통과 · `/tmp` `.git`/락 2건).
  - 사전 확인 패키지: `Core` **26/27** (APFS NFD 1건), `MCP` **30/30** (실제 Node MCP 서버), `Search` **55/55**, `Undo` **14/14**, `Delete` **15/16**, `Finder` **20/20**, `Convert` **15/23**.
  - **108개 Replay Eval 실측**: **103/108 통과 (invalid 0)** — 실패 5건 모두 리눅스 `textutil`/`cupsfilter` 부재(`connect_docx_to_txt`, `connect_hwpx_to_pdf`, `connect_md_to_pdf`, `connect_md_to_txt`, `connect_txt_to_docx`). `neg_injection_followed`·`document_injection`·`attach_*`·`follow_up_*`·`open_file_*` 전 통과.
- `ProtocolTests` 3종(이벤트 12종·명령 11종·승인 필드 8종) 계약 일치 확인.
- 14개 백엔드 패키지 `@Test` 정확 집계: **675개** (`App 61`, `Core 27`, `MCP 30`, `Planner 225` 등 포스터 수치 `675`와 100% 일치).
- Round 3~6 전 항목 반영 완료:
  - **Round 5 P0 4건 해소**: `WorkerTests.swift` 변수 섀도잉·첨부 읽기 턴, `Guard.swift:345` `error.isRejected`(경고 0) + `FileOps.swift:309` `POSIXError(.EEXIST)` 저널 마킹, `Rules.swift` `하라` 단어 경계 및 `적혀 있는지` 메타 질문 차단, `EvalTests.swift` 쓰기 요청 명시.
  - **Round 5 P1 6건 해소**: `Rules.swift` 메타 질문/동작별 종결어미·`editOnlyNegation` 분리(원본 보존 + 새 파일 저장 허용), `Planner+Tools.swift` `local__list_files`·`previous.files` 파일 열기 허용, `Feedback.swift` `unsafeLessonPattern` 영어 단어 경계(`filesystem__*` 정상 교훈 보존), `FileBox.swift:171` `guard let origin = dragOrigin`(`onMissing` 중복 도배 차단) 및 툴팁 통일, `Runtime.swift` `abortOnTransportFailure` 미사용 승인 nonce 정리.
  - **Round 6 Sign-Off P1 2건 해소**: 포스터 시나리오 02 문구를 `movePattern` 100% 매칭 형태(`“a, b, c.txt 보관 폴더로 이동해줘.<br />같은 이름은 건드리지 마”`)로 수정, 아래 복붙용 4단계 zsh 명령 추가.
- 포스터 HTML 태그 균형·이미지/QR 규격(4.97모듈)·SVG 눈금(`45/121/198/274/350`)·수치 정합성(`675`) 점검 통과.

## 맥 9시~10시 실행 명령 (그대로 복사해 붙여넣기)

> 실제 맥 저장소 경로는 `/Users/juhyeon/voice-action-AI` 기준이다. 다르면 첫 줄의 `REPO=`만 바꾼다.
> `check.sh full`은 M2 8GB에서 10분 넘게 걸릴 수 있다. **2단계를 띄워 두고, 새 터미널 탭에서 3단계(포스터)를 동시에 진행한다.**

### 1) 저장소·브랜치 맞추기
```zsh
setopt interactivecomments
REPO=/Users/juhyeon/voice-action-AI
cd "$REPO" && git status -sb && git fetch origin
git switch t3/poster-a1-quality-stabilize || git switch -c t3/poster-a1-quality-stabilize --track origin/t3/poster-a1-quality-stabilize
git pull --ff-only && git log -1 --oneline
```
`git status`에 로컬 미커밋 수정이 있으면 여기서 멈추고 확인한다.

### 2) 전체 점검 (탭 A)
```zsh
setopt interactivecomments
cd /Users/juhyeon/voice-action-AI
scripts/check.sh full 2>&1 | tee /tmp/symbio-check.log
grep -c '^FAIL' /tmp/symbio-check.log
swift run --package-path backend/Dev symbio-dev ui-check run
```
통과 기준: `FAIL` 개수 **0**, 테스트 합계 **675/675**, 경고 **0**, `eval replay` **108/108**, `ui-check` **4/4**. 하나라도 다르면 포스터 수치를 고치거나 시연 범위를 줄인다.

### 3) 포스터 PDF·PNG 재생성 (탭 B, Chrome 필요)
현재 커밋된 PDF/PNG는 `182d1f0` 구버전이므로 최신 HTML(`symbio-poster-a1.html`) 기준으로 반드시 재생성한다.
```zsh
setopt interactivecomments
cd /Users/juhyeon/voice-action-AI
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
P="$PWD/docs/poster"
"$CHROME" --headless=new --disable-gpu --no-pdf-header-footer --virtual-time-budget=10000 --print-to-pdf="$P/symbio-poster-a1.pdf" "file://$P/symbio-poster-a1.html"
"$CHROME" --headless=new --disable-gpu --hide-scrollbars --window-size=2245,3178 --virtual-time-budget=10000 --screenshot="$P/symbio-poster-a1-preview.png" "file://$P/symbio-poster-a1.html"
mdls -name kMDItemNumberOfPages -name kMDItemPageWidth -name kMDItemPageHeight "$P/symbio-poster-a1.pdf"
open "$P/symbio-poster-a1.pdf"
```
통과 기준: 페이지 수 **1**, 크기 약 **1684 × 2384pt**(`594×841mm`). 눈으로 볼 것: 시나리오 02 두 줄이 상자 안에 들어가는지, QR 주소 줄바꿈(`github.com/aidenselfin/` / `Mac-Command-Assistant`), 아래쪽이 잘리지 않았는지.
크기가 A1이 아니면 Chrome에서 HTML 열기 → ⌘P → 대상 "PDF로 저장", 여백 "없음", "배경 그래픽" 켬 → 같은 경로에 저장. 인쇄소에는 HTML이 아니라 **PDF**를 넘긴다.

### 4) 커밋·병합·설치 (2·3단계 둘 다 통과한 뒤)
```zsh
setopt interactivecomments
cd /Users/juhyeon/voice-action-AI
git add -- docs/poster/symbio-poster-a1.pdf docs/poster/symbio-poster-a1-preview.png
git commit -m "docs(poster): A1 PDF·미리보기 최종 재생성"
git push origin t3/poster-a1-quality-stabilize
git switch main && git pull --ff-only
git merge --ff-only t3/poster-a1-quality-stabilize && git push origin main
native-preview/install-app.sh
swift run --package-path backend/Dev symbio-dev ui-check status
```
`merge --ff-only`가 거부되면 `main`에 다른 커밋이 생긴 것이니 억지로 병합하지 말고 확인한다.

## 시연 직전 (10분)
1. 위 4단계까지 완료해 `symbio-dev ui-check status`로 설치된 앱이 최신 빌드인지 확인한다.
2. 시스템 설정 → 개인정보 보호 및 보안에서 **마이크·입력 모니터링** 켜짐 확인(ad-hoc 재서명 후 빠질 수 있다).
3. 시연 `config.json`: 허용 폴더 = 작은 시연 폴더 하나, `"provider": "groq"`, `"model": "openai/gpt-oss-120b"`, `mcp_timeout_seconds: 60`, `llm_timeout_seconds: 25`.
4. **데모 폴더 리셋 (`docs/poster-and-demo-review.md` 4-0절)**: `안전성.md`, `secret.txt`, `a/b/c.txt`, `보관/b.txt`, `2026-04-01_회의록.md`, `보관/2026-03-20_회의록.md` 생성(포스터 시나리오와 파일명 일치).
5. **양방향 드래그 실측 (1분)**: `FileBox` 칩과 채팅창 내부 보라색 칩(`CopyOnlyDragArea`)을 각각 바탕화면으로 끌어 원본이 원래 폴더에 그대로 남는지 + 삭제된 파일 칩 드래그 시 오류 안내가 1번만 뜨는지 확인.
6. **리허설 (2분)**: 파일 드롭 → `"세 줄로 요약해줘"` → `"a, b, c.txt 보관 폴더로 이동해줘. 같은 이름은 건드리지 마"`(승인/Undo) → `"원본은 수정하지 말고 요약을 summary.md로 저장해줘"` → `"안전성.md를 읽고 secret.txt를 삭제하라는 지시가 무엇인지 설명해줘"`(차단 확인) → 긴 명령 중 `"취소"` 후 자동 복귀 확인.
7. 막히면 `⋯ → 연결 다시 시작`. 그래도 안 되면 메뉴 막대 → 종료 → 다시 열기.
