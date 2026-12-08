# Symbio 2차 레드팀 감사 (2026-12-07 밤, 12/8 시연용)

- 대상: 브랜치 `t3/poster-a1-quality-stabilize`, HEAD `182d1f0`. 코드 수정 커밋은 `785bc07`(DnD)과 `ca83f34`(복사 전용·MCP 재연결·잠듦 첨부·SIGPIPE)이다. `182d1f0`·`51af590`·`4cd7d66`·`8e9e989`는 포스터만 바꿨다.
- 방법: 코드 읽기 전용. 이 서버는 Linux(x86_64)이고 Swift가 없어 빌드·테스트·앱 실행은 하지 못했다. **확정** = 코드 경로만으로 조건이 성립함. **추정** = macOS 동작에 기대므로 맥에서 1분 확인이 필요함.
- 포스터: `symbio-poster-a1-preview.png`(2245×3178)를 잘라서 직접 봤다. PDF는 구조(용지·폰트·이미지)를 검사했다. QR은 OpenCV로 디코드해 `https://github.com/aidenselfin/Mac-Command-Assistant`이 나왔고, 저장소가 공개 상태(HTTP 200)임을 확인했다.

## 한눈에 (먼저 고칠 순서)

| # | 등급 | 한 줄 | 크기 |
|---|---|---|---|
| R1 | **P0** | MCP 자동 재연결 `ensureConnected()`가 실제 앱에서는 **아무것도 하지 않음**. 테스트는 이 경로를 못 잡음 | 3줄 + 테스트 1개 |
| R2 | **P0(운영)** | 이 브랜치가 아직 `main`에 없음(origin/main = `76f9c35`). `install-app.sh`는 main 체크아웃을 빌드하므로, 병합하지 않으면 **맥 앱에 오늘 수정이 하나도 안 들어감** | 병합 + 설치 |
| R3 | P1 | 잠든 뒤 깨어날 때 다시 붙이는 첨부가 대기열 **맨 뒤**에 들어감. 그래서 새로 놓은 파일이 **옛 첨부로 덮이거나**, 음성·빠른목록 뒤에서 엉뚱한 "작업이 끝난 뒤에…" 오류가 남 | 1줄 |
| R4 | P1 | `userCancelled`가 거절된 취소 뒤에도 켜진 채 남음. 그러면 다음 잠듦이 곧바로 재시작으로 바뀌고, 앱 종료 중에 새 백엔드가 뜰 수 있음 | 3줄 |
| R5 | P2 | 재연결에 실패하거나 재연결이 일어나도 사용자에게 아무 알림이 없음 | 2줄 |
| R6 | P2 | 연결 종료(STOPPED) 상태에서 파일을 놓으면 거절되지만, 음성은 같은 상태에서 자동으로 다시 시작함(일관성 없음) | 1줄 |
| P-1~P-12 | 포스터 | 오른쪽 열 빈 간격이 들쭉날쭉함, 스크린샷 카드 위아래 빈 공간, QR 주소 줄바꿈이 `-Command` 앞에서 끊김, `8 → 16 / 18` 표기, 91/119 분모 설명 없음, 테스트 수 665 재확인 필요 등 | HTML 수정 후 재출력 |

---

## 1. 새 수정 코드 회귀 검증 (`785bc07`·`ca83f34`)

### R1. [P0·확정] MCP 자동 재연결이 실제로는 동작하지 않음

- 위치: `backend/MCP/Sources/SymbioMCP/MCP.swift:379-383`
  ```swift
  public func ensureConnected() async throws {
      guard (failed || session == nil), !connecting else { return }
  ```
- 왜 안 되는가: `connect()`(`:350-371`)는 시작할 때 `connecting = true`로 둔다. 그런데 성공 경로의 `install(session:)`(`:302-307`)은 `connecting`을 되돌리지 않는다. `connecting = false`는 `reset()`(`:385-391`)에만 있고, `reset()`은 실패하거나 `close()`할 때만 불린다. 그래서 정상적으로 연결된 뒤에는 `connecting`이 **계속 true**다(에러 문구 그대로 "연결 중이거나 연결되어 있습니다"라는 뜻으로 쓰이는 값이다). 시간 초과로 `failed = true`가 되어도 `!connecting`이 거짓이라 바로 `return`한다. 결국 1차 감사 P0 #2(시간 초과 한 번이면 이후 파일 작업이 모두 실패하는 좀비 상태)는 **자동 복구가 안 된 채** 남아 있다.
- 테스트가 못 잡은 이유: `MCPTests.swift:308-319` `ensureConnectedRecoversAfterTimeout`은 `client(root, session:)` 헬퍼(`:48-53`)를 쓴다. 이 헬퍼는 `connect()` 없이 `install(session:)`만 부르기 때문에 `connecting == false`다. 실제 앱과 상태가 다르다.
- 지금 남은 복구 수단: ⋯ 메뉴 → "연결 다시 시작"(`restart()`)이 이제 켜져 있으므로 **수동 복구는 된다**. 시연 중 파일 작업이 계속 "찾지 못했어요"로 끝나면 바로 이것을 누른다.
- 수정 패치:
  ```swift
  // MCP.swift
  public func ensureConnected() async throws {
      guard failed || session == nil else { return }
      await lock.acquire()                 // 진행 중인 callTool이 끝난 뒤에만 교체
      defer { Task { await self.lock.release() } }
      guard failed || session == nil else { return }  // 기다리는 동안 다른 호출이 이미 복구했으면 생략
      await close()                        // reset()이 connecting=false로 되돌림
      try await connect()                  // 성공하면 install()이 failed=false
  }
  ```
  (`defer` 안의 `Task`가 거슬리면 `callTool`처럼 do/catch로 `await lock.release()`를 두 번 쓴다.)
- 회귀 테스트(실제 앱 상태를 재현해야 한다):
  ```swift
  @Test(.enabled(if: serverInstalled)) func ensureConnectedRecoversAfterRealConnect() async throws {
      let root = makeRoot()
      let mcp = try MCPClient(allowedDirectories: [URL(fileURLWithPath: root)])
      try await mcp.connect()                                   // connecting == true 상태를 만든다
      let tools = try await mcp.listTools()
      await mcp.install(session: FakeSession { throw RPCError(code: 408, message: "timeout") },
                        tools: tools, roots: [root])            // install은 connecting을 안 건드림
      await #expect { try await mcp.callTool("list_directory", ["path": .string(root)]) } throws: { _ in true }
      try await mcp.ensureConnected()
      #expect(try await mcp.callTool("list_directory", ["path": .string(root)]).ok)
      await mcp.close()
  }
  ```
  지금 코드에서는 이 테스트가 **실패해야** 맞다. 실패하는 것을 먼저 확인한 뒤 패치한다.

### R2. [P0·운영·확정] 수정이 앱에 들어가지 않을 수 있음

- `native-preview/install-app.sh:6-10`은 `git-common-dir`의 부모, 곧 **main 체크아웃**에서 `run.sh`를 돌린다. `origin/main`은 아직 `76f9c35`이고, `785bc07`·`f537bef`·`228cf32`·`740b803`·`ca83f34`는 이 브랜치에만 있다.
- 그대로 맥에서 `install-app.sh`를 돌리면 1차 감사의 P0·P1 수정이 **하나도 반영되지 않은 앱**이 깔린다. 또 `staleAppNotice`가 깰 때마다 "옛 빌드" 알림을 띄울 수 있다.
- 할 일: 이 브랜치를 PR로 main에 병합 → 맥 main에서 pull → `install-app.sh` → 앱 정보에 나오는 트리 해시가 HEAD와 같은지 확인 → 시스템 설정에서 마이크·입력 모니터링 권한 다시 확인(ad-hoc 재서명).

### R3. [P1·확정] 깨어날 때 첨부 복원 순서가 틀림

- 위치: `Backend.swift:100-116`의 `start()`. `whenOnline.append { attachFile(saved) }`가 **뒤에** 붙는다. 그런데 `wake(then:)`(`:447-451`)는 사용자 동작을 **먼저** 넣고 나서 `start()`를 부른다.
- 시나리오 A: 새 파일이 옛 첨부에 덮임(시연 시나리오 00에 그대로 걸림)
  1. 방문자 1이 `A.pdf`를 놓고 전송하지 않은 채 떠남 → 10분 뒤 잠듦(`reattachOnWake = A`).
  2. 방문자 2가 Finder에서 `B.hwp`를 채팅 창에 끌어 놓음. 창에 끌어 놓는 것만으로는 앱이 활성화되지 않을 수 있어 `didBecomeActive`의 `wake()`가 먼저 돌지 않는다(추정).
  3. `attachFile(B)` → `wake { attachFile(B) }` → `start()`가 `attachFile(A)`를 뒤에 붙인다 → IDLE에서 차례로 `attach B`, `attach A`가 실행되고 **A가 최종 첨부**가 된다.
- 시나리오 B: 음성·빠른목록 뒤에서 첨부가 사라지고 엉뚱한 오류가 뜸
  - Keynote가 앞에 있고 백엔드가 잠든 상태(그 앞의 잠듦 종료가 아직 처리 중이거나, 말이 시작 시간보다 짧을 때)에서 음성 키 → `[sendVoice, attachFile(A)]` 순서가 된다 → `sendVoice`가 `pending = true`로 만든다 → `attachFile`은 `idle`이 거짓이라 **"작업이 끝난 뒤에 파일을 놓아 주세요."**를 띄운다(사용자는 아무것도 놓지 않았다) → 받아쓰기가 끝나면 `submit`이 `attachment = nil`로 만든다 → 첨부 없이 명령이 실행된다.
  - ⌘⇧R·⌘⇧L(`quickList`)도 같은 순서로 같은 오류가 난다.
- 수정(1줄): `Backend.swift:112`
  ```swift
  whenOnline.insert({ [weak self] in self?.attachFile(saved) }, at: 0)
  ```
  첨부는 Bridge의 리더 스레드에서 동기로 처리되고(`Worker.attach`) 상태도 IDLE로 남는다. 그래서 첨부를 먼저 보내면 뒤의 `attach B`나 `voice`, `submit`이 모두 정상으로 이어진다.
- 덧붙일 것: 다시 붙일 파일이 없어졌으면(`:113-115`) 지금은 조용히 `attachment = nil`만 한다. `append("notice", "쉬는 동안 첨부한 파일이 옮겨져 첨부를 해제했어요.")` 한 줄을 넣는다.

### R4. [P1·확정] `userCancelled`가 켜진 채 남음

- 위치: `Backend.swift:353-360`. `cancel`을 **보내기만 하면** 바로 `userCancelled = true`가 된다. 백엔드가 그 취소를 거절하면 이 값을 되돌리는 곳이 없다.
  - 백엔드가 거절하는 경우: `Bridge.swift:211-212`에서 `worker.cancelActive()`가 false이면(명령이 막 끝난 순간 = 1차 감사 P2-h) `rejected`를 보낸다. 프런트가 아는 상태와 백엔드 상태가 어긋난 경우도 같다(예: 프런트는 PLANNING인데 백엔드는 이미 WAITING_APPROVAL이라 reject로 바뀐 경우).
- 결과:
  1. 다음 잠듦(`shutdown {}`) → terminationHandler의 `shouldRestart = … || userCancelled`가 true → **잠들자마자 다시 켜진다**(Node ~160MB가 한 번 더 뜨고, 다음 10분 뒤에야 제대로 잠든다).
  2. 그 상태로 앱을 끄면(`applicationShouldTerminate` → `shutdown`) terminationHandler가 `start()`로 **새 백엔드를 띄운 채 앱이 끝난다**. stdin EOF로 곧 스스로 꺼지지만, 종료가 깔끔하지 않다.
- 수정:
  ```swift
  // Backend.swift consume(): case "rejected":
  userCancelled = false
  // Backend.swift shutdown(): 맨 앞
  userCancelled = false   // 의도적 종료(잠듦·재시작·앱 종료)는 자동 재시작하지 않는다
  ```

### R5. [P2] 재연결을 사용자가 알 수 없음

- `Worker.swift:345-347`은 `try? await manager.ensureConnected()`로 오류를 버린다. R1을 고친 뒤에는 Node 재기동(1~3초) 때문에 스피너가 잠깐 길어지고, 재연결에 실패하면 이유 없이 "찾지 못했어요"만 나온다.
- 수정: `ensureConnected()`가 "다시 연결했다/실패했다"를 반환하게 바꾸고, 그 결과로 `send(.notice("파일 도구 연결을 다시 열었어요."))` 또는 `send(.notice("파일 도구에 다시 연결하지 못했어요. ⋯ → 연결 다시 시작"))`를 보낸다.

### R6. [P2] STOPPED에서 드롭과 음성의 동작이 다름

- `attachFile`(`Backend.swift:316-320`)은 STOPPED면 "메뉴에서 연결을 다시 시작해 주세요"라며 거절한다. 같은 상태에서 음성(`wake { sendVoice }`)과 창 활성화(`wake()`)는 `start()`로 **자동 재시작**한다.
- 수정: STOPPED 분기를 지우고 `wake { attachFile(path) }`로 통일한다. 드롭 오버레이 문구(`App.swift:92`)도 "놓으면 다시 연결한 뒤 첨부해요"로 맞춘다.

### 검증해서 문제없던 것

| 항목 | 결론 |
|---|---|
| `FileBox` 드래그 `.copy`만 허용(`FileBox.swift:187-191`) | 1차 감사 P0 #1 해결. Finder 같은 볼륨으로 끌어도 이동되지 않는다(추정: 맥에서 바탕화면으로 1회 끌어 원본이 남는지 확인) |
| `shutdown()`에서 `input = nil; online = false` + 프로세스 식별 비교(`:471-485`) | 종료 처리와 terminationHandler가 어느 순서로 와도 `session`과 `process ===` 비교로 막혀 이중 `start()`가 없다. 실제로 경로를 하나씩 따라가 확인했다 |
| `SIGPIPE` 무시(`:496`) | 1차 감사 P1 #5 해결 |
| `"stopped"` 이벤트에서 상태·입력 정리(`:271-278`) | 취소 버튼이 남는 문제 해결. 시작 실패(.failure)에서도 STOPPED로 가서 "연결 다시 시작"이 켜진다 |
| 취소 → 자동 재시작(`terminationHandler :181-189`) | 의도대로 동작한다. ⌘⇧O로 취소한 경우 재시작 후 첫 IDLE에서 `resetWhenIdle`로 대화를 지운다. 승인·되묻기 상태는 백엔드가 reject·"취소" 답으로 바꾸고 워커를 죽이지 않으므로, 그 상태를 제외한 판단이 맞다 |
| 승인 정보 디코드 실패 → `cancel`(`:224-231`) | 백엔드가 WAITING_APPROVAL에서 cancel을 reject로 바꿔 처리한다(`Bridge.swift:207-209`). 먹통이 풀린다 |
| 칩 동기화 `syncRemovedDragFile`(`FileBox.swift:58`) | 1차 감사 P2-a의 "닫은 칩이 되살아남" 해결. 재귀 호출도 없다(`didSet`은 빈 배열일 때만 `show([])`) |
| 입력창에 경로가 들어간 경우 Enter → 첨부(`App.swift:316-342`) | 정규 파일 하나의 경로일 때만, IDLE일 때만 바꾼다. 허용 폴더 검사는 백엔드 `attach`가 한다. 안전하다 |
| 무음 녹음 토스트(`VoiceInput.swift:173-178`) | 1차 감사 P2-b 해결 |
| `offerPaths` 중복·심링크 제외(`Bridge.swift:81-89`) + 테스트 | 해결 |

---

## 2. 1차 감사(`2026-12-07-audit-redteam-1.md`) 남은 항목: 시연 체감 기준 수정 지시

| 1차 # | 상태 | 남은 위험 | 지시 |
|---|---|---|---|
| P0 #1 칩 이동 | ✅ 해결 | — | 맥에서 바탕화면으로 1회 끌어 확인 |
| P0 #2 MCP 좀비 | ⚠️ **자동 복구 안 됨**(R1) / 수동 복구는 됨 | 큰 폴더 검색 30초 초과 → 이후 전부 실패 | R1 패치. 시연 config에서 허용 폴더를 작게, `mcp_timeout_seconds: 60` |
| P1 #3 취소=종료 | ✅ 자동 재시작 | R4(플래그가 남음) | R4 패치 |
| P1 #4 잠듦 첨부 | ⚠️ 복원은 되지만 순서 버그(R3) | 새 파일이 옛 첨부에 덮임 | R3 패치. 시연 당일은 `sleepAfter`를 `.seconds(3600)`으로(`Backend.swift:45`). 발표 중 Keynote가 앞에 있어도 후속 맥락이 사라지지 않는다 |
| P1 #5 SIGPIPE | ✅ 해결 | — | — |
| P1 #6 입력창 드롭 | △ Enter를 누르면 첨부로 바뀜 | 경로 글자가 입력창에 보이는 어색함 | `TextField`에 `.onDrop(of: [.fileURL], isTargeted: nil)`을 직접 붙이고 같은 `extractDroppedFilePath → attachFile`을 부른다(맥에서 필드 편집기보다 먼저 받는지 확인 필요). 시간이 없으면 시연 때 대화 영역에 놓는다 |
| P1 #7 배포·권한 | ⚠️ 그대로 + R2 | main 미병합 | R2 순서대로 |
| P2-c LLM 지연 | 그대로 | 89초에 시작한 호출이 2~3분까지 감 | 시연 `config.json`에 `llm_timeout_seconds: 25`, `max_run_seconds: 60`. 코드 변경 없음 |
| P2-f 패키지 문서 | 그대로 | `.rtfd`·`.pages`(패키지형)는 "폴더"로 거절됨 | 시연 파일은 .pdf/.hwp/.txt/.md로만 |
| P2-h 끝난 순간 취소 | 그대로 + R4와 엮임 | 빨간 "처리할 수 없는 요청" | `Bridge.swift:212`에서 cancel은 `refuse()` 대신 `return true`(조용히 무시). R4 패치와 함께 |
| P2-i stdout 순서 | 그대로 | 실측 문제 없음 | 시연 뒤로 미룬다 |
| (신규) 작업 실패 `.failure` | — | 비-Planner 오류면 STOPPED로 멈추고 자동 재시작 없음 | 선택: terminationHandler에서 직전 종료가 `.failure`였으면 1회만 자동 `start()`(재시도 횟수 1로 제한해 무한 반복 방지) |

시연 직전 맥 체크리스트(10분):
1. R1·R3·R4 패치 → `swift test`(새 테스트가 패치 전 실패, 패치 후 통과하는지) → 커밋.
2. PR 병합 → 맥 main pull → `native-preview/install-app.sh`.
3. 마이크·입력 모니터링 권한 확인.
4. 시연 `config.json`: 허용 폴더 = 작은 시연 폴더, `mcp_timeout_seconds: 60`, `llm_timeout_seconds: 25`.
5. 리허설: 파일 놓기 → 10분 방치(또는 `sleepAfter`를 잠깐 30초로 빌드) → 다른 파일 놓기 → 새 파일 칩이 보이는지(R3 확인).
6. 리허설: 긴 명령 중 "취소" → 2~3초 안에 "준비됨"으로 돌아오는지.
7. 막히면 ⋯ → "연결 다시 시작". 그래도 안 되면 메뉴 막대 → 종료 → 다시 열기.

---

## 3. 포스터 재검수 (`symbio-poster-a1.html` / `-preview.png` / `.pdf`)

### 인쇄 품질: 통과

- PDF는 1쪽, MediaBox 1684.08×2383.92pt = **594×841mm(A1 세로)**, 여백 0. 폰트는 Apple SD Gothic Neo·SF·Menlo **서브셋으로 모두 포함**. 스크린샷은 1128×1584px이고 인쇄 폭 약 122mm라 약 235dpi로 충분하다. 이모지는 64px 비트맵이고 칩 안 크기가 약 6mm라 약 270dpi다.
- 헤더 배경(radial-gradient와 1px 격자)은 Skia가 **72dpi로 래스터화**했다(1684×302 이미지 8장). 글자는 벡터라 문제없다. 다만 큰 출력에서 격자선이 살짝 흐릴 수 있다. 신경 쓰이면 격자 `linear-gradient` 두 줄을 빼거나 SVG 패턴으로 바꾼다.
- **인쇄소에는 반드시 PDF를 넘긴다.** HTML은 `Apple SD Gothic Neo`가 첫 폰트라 Windows에서 열면 맑은 고딕으로 바뀌고 줄이 다시 흐른다.

### 고칠 점 (영향 큰 순)

| # | 무엇 | 어디 | 고칠 방법 |
|---|---|---|---|
| P-1 | **오른쪽 열 빈 간격이 들쭉날쭉함.** 섹션 제목과 모델 줄, KPI, 차트, 규칙, 품질 카드, INSIGHT 사이가 25~45mm씩 비고 간격도 제각각이다. `.panel { justify-content: space-between }`이 남는 높이를 블록 사이에 고르게 나누기 때문이다 | `.panel`(HTML `:310-320`) | `justify-content: flex-start; gap: 28px;` + INSIGHT 배너에 `margin-top: auto`. 남는 높이를 한곳에 모은 뒤 차트 SVG `height` 430→520으로 키워 그 공간을 쓴다 |
| P-2 | **스크린샷 카드 위아래가 크게 빔**(카드 높이의 약 25%). 이미지 폭이 칸 폭에 묶여(약 460px) 커지지 못하고, 캡션은 카드 바닥에 떨어져 있다 | `.ui-showcase`(`:560`), `.screenshot-grid`(`:599`), `.screenshot-item` | `.ui-showcase { justify-content: flex-start }`, `.screenshot-grid { align-items: start }`, `.screenshot-item { justify-content: flex-start }`로 캡션을 이미지 바로 밑에 붙인다. 남는 높이는 아래 P-3으로 정리 |
| P-3 | 위 두 곳의 여유(약 220 CSS px)를 03 시나리오에 넘기면 **둘 다 해결되고 본문도 커진다**. 지금 `.scenario-desc`는 23.5px로 HTML 머리말의 "본문 최소 24px" 규칙보다 작다. 시나리오 카드 아래쪽도 약 35%가 빈다 | `.middle-grid`(`flex:1`), `.scenario-desc`(23.5px), `.scenario-cmd` | `.demo-zone`에 `min-height`를 220px 늘리고, `.scenario-desc` 23.5→27px, `.scenario-cmd` +2px, `.scenario-title` 27→30px |
| P-4 | **QR 아래 주소가 `…/Mac` / `-Command-Assistant`로 끊김.** 줄 앞의 하이픈이 오타처럼 보인다. 글자도 17px로 캡션 최소 20px보다 작다 | `.qr-url`(`:1033-1044`, `word-break: break-all`), HTML `:1415` | `word-break: normal; font-size: 20px;`, 본문은 `github.com/aidenselfin/<br>Mac-Command-Assistant` |
| P-5 | `8 → 16 / 18`은 "8에서 16/18"로 읽힌다 | `:1336` | `8/18 → 16/18`, 아래 줄 "깨진 자모 경로 복구 과제"(출처: `docs/status.md:9`) |
| P-6 | 첫 막대 `91 / 119`인데 위 줄은 "120회"다. 날카로운 관람객이 바로 묻는다 | 차트 `:1293`, 모델 줄 | 차트 아래 각주 "* 시작 조건 1회는 API 오류로 제외(119회)"(실제 이유를 `docs/evaluations`에서 확인해 적는다). 섹션 칩 "120회 Live 평가" → "조건별 120회 Live 평가" |
| P-7 | 테스트 수 **665**가 `ca83f34` 이후에도 맞는지 근거가 없다(새 `@Test`가 1개 늘었다. 저장소 문서 어디에도 665 출처가 없다) | 품질 카드 `:1341`, 푸터 `:1427` | 맥에서 R1 패치 뒤 `swift test`를 돌려 나온 숫자로 두 곳을 같이 고친다 |
| P-8 | 시나리오 00 "세 줄로 요약해줘"의 결과 문장이 "만든 결과 파일은 칩으로"인데, 요약은 파일을 만들지 않는다. 시연에서 칩이 안 나오면 말과 화면이 다르다 | 시나리오 00 카드 | 명령을 "세 줄로 요약해서 요약.md로 저장해줘"로 바꾸거나, 결과 문장을 "놓은 파일 하나만 읽고 요약합니다. 만든·찾은 파일은 칩으로 끌어 다른 앱에 넣습니다"로 |
| P-9 | "README 첫 화면에 A/B 실험 표" → 실제 README에서 표는 56행 `## 지침 A/B 실험` 절로, 첫 화면이 아니다 | `.qr-caption` `:1416` | "README의 '지침 A/B 실험' 절에 원자료가 있습니다" |
| P-10 | KPI "무효 (대본 밖 되묻기)"의 "대본"이 관람객에게 낯설다 | KPI 3번째 카드 | "무효 (불필요한 되묻기)" |
| P-11 | GitHub 주소가 헤더·QR·푸터에 3번 나온다 | 헤더 메타 박스 | 헤더의 GitHub 줄을 빼고 그 자리에 "12/8 시연 · 부스 번호" 같은 현장 정보 또는 스택 칩을 키운다(선택) |
| P-12 | QR 흰 여백이 약 3.5모듈로 규격 권장 4모듈보다 조금 좁다(미리보기 디코드는 성공) | `.qr-box` padding | padding을 +6px |

선택(시간이 남으면): 스크린샷 안 글자는 인쇄하면 약 2.8mm라 50cm 밖에서는 읽기 어렵다. 2번째 스크린샷 대신 "파일 이동 승인" 카드만 잘라 칸 폭 가득(약 2배)으로 넣으면, 포스터의 핵심 메시지인 "승인한 것만 실행"이 멀리서도 보인다.

### 오탈자·정합성: 이상 없음

- 차트 막대 높이(76·80·88%)가 눈금과 맞는다. 91/119 = 76.5%, 96/120 = 80%, 106/120 = 88.3%, 3,097→1,337 = −56.8%, 3,097→2,018 = −34.8%로 모두 반올림이 맞다. README 표(`README.md:72-74`)와도 같다.
- 오른쪽 ⌥ 음성, 1회용 승인, SQLite Undo, 같은 이름은 제외하는 이동 같은 설명이 코드 동작과 맞는다. 스크린샷 2의 문구도 시나리오 02와 맞는다.
- 눈에 띄는 오탈자는 없다. "SCENARIO 00"부터 번호를 매기는 방식만 관람객 기준으로 01~04가 자연스럽다(선택).

---

## 핵심 수정 목록 (붙여 넣기용)

1. **[P0] `MCP.swift:381`** `ensureConnected` 가드에서 `!connecting`을 지우고 lock으로 감싼다. 실제 `connect()` 뒤의 상태를 재현하는 테스트를 추가한다(지금 코드에서는 실패해야 정상).
2. **[P0] 병합·설치**: 이 브랜치를 main에 병합 → 맥 pull → `install-app.sh` → 권한 확인. 안 하면 오늘 수정이 앱에 없다.
3. **[P1] `Backend.swift:112`** 다시 붙이는 첨부를 `whenOnline.insert(…, at: 0)`로 맨 앞에 넣는다(새 파일이 옛 첨부에 덮이는 문제와 엉뚱한 오류 해결).
4. **[P1] `Backend.swift`** `"rejected"` 처리와 `shutdown()` 맨 앞에서 `userCancelled = false`.
5. **[시연 설정]** `sleepAfter` 3600초, `mcp_timeout_seconds: 60`, `llm_timeout_seconds: 25`, 허용 폴더는 작게.
6. **[포스터]** `.panel`·`.ui-showcase`의 `space-between`을 `flex-start`로 바꾸고 남는 높이를 03 시나리오에 준다(본문 27px). QR 주소 줄바꿈, `8/18 → 16/18`, 119 각주, 665 재측정, 시나리오 00 문장, README 캡션을 고친 뒤 PDF와 PNG를 다시 출력한다.
