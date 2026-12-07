# Symbio 시연 전 레드팀 감사 (2026-12-07, 12/8 10시 시연용)

- 대상: worktree `t3-d3a4678c-22bda9971cb38255` HEAD `f537bef` (오늘 커밋 `785bc07` DnD, `f537bef` 백엔드 포함)
- 방법: 코드 읽기 전용. 이 서버는 Linux라 앱을 빌드·실행하지 못했다. **확정** = 코드 경로만으로 재현 조건이 성립, **추정** = macOS 동작에 기대는 부분이 있어 맥에서 1분 확인 필요.
- 범위: 새 기능 제안 없음. 시연 중 먹통·크래시·침묵 실패만.

## 한눈에 (내일 아침 먼저 할 일)

| # | 등급 | 한 줄 | 시연 회피법 (코드 안 고칠 때) |
|---|---|---|---|
| 1 | **P0** | 떠 있는 파일 상자 칩을 Finder로 끌면 파일이 **복사가 아니라 이동**될 수 있음 (오늘 바뀜) | 맥에서 1회 확인. 이동되면 `.copy`로 되돌리기 (1줄) |
| 2 | **P0** | MCP 도구 호출이 한 번 30초 넘으면 이후 모든 파일 작업이 실패하는 좀비 상태, 재시작 메뉴도 비활성 | 시연 폴더를 작게. 증상 나오면 앱 종료→재실행 |
| 3 | P1 | "취소" 버튼(그리고 작업 중 ⌘⇧O)이 백엔드를 통째로 종료 → "연결 종료" | 시연 중 취소 누르지 않기. 누르면 ⋯ → 연결 다시 시작 |
| 4 | P1 | 10분 동안 Symbio가 앞에 없으면 백엔드가 잠들고 **첨부 파일·후속 맥락이 조용히 사라짐**(칩은 화면에 남음) | 발표 중 슬라이드 보는 시간이 10분 넘으면 첨부를 다시 놓기 |
| 5 | P1 | 앱이 SIGPIPE를 무시하지 않음 → 백엔드가 죽은 직후 무언가 보내면 **앱 크래시** | 3번과 같은 상황 피하기 |
| 6 | P1 | 입력창에 포커스가 있을 때 파일을 입력창 위에 놓으면 첨부 대신 경로 글자가 들어갈 수 있음 | 대화 영역(위쪽)에 놓기 |
| 7 | P1 | 배포 함정: install-app.sh는 **main 체크아웃**에서 빌드, 옛 빌드면 깰 때마다 "옛 빌드예요" 알림, 재서명 후 마이크·입력 모니터링 권한 재요청 가능 | 아래 체크리스트대로 |

P2는 본문 끝.

---

## P0

### 1. 파일 상자 칩을 Finder로 끌면 원본이 이동될 수 있음 (오늘 회귀, 추정)

- 위치: `native-preview/Sources/FinderChatPreview/FileBox.swift:540-543`
  ```swift
  context == .outsideApplication ? [.copy, .generic] : .copy
  ```
  `785bc07`에서 `.copy` → `[.copy, .generic]`로 바뀌었다(`git log -L`로 확인).
- 왜 위험한가: `.generic`은 "받는 쪽이 정하라"는 뜻이다. Finder는 같은 볼륨 안에서 끌어 놓으면 기본 동작이 **이동**이다. 칩은 허용 폴더 안의 원본 파일 URL을 그대로 싣는다(`:533`). 그래서 바탕화면(같은 볼륨)에 놓으면 원본이 허용 폴더 밖으로 이동될 수 있다. 그러면 Undo 기록에도 없고, 바로 다음 "그 파일 요약해줘"가 실패한다. 이어서 `:550`이 칩을 지워서 사용자는 무슨 일이 생겼는지도 모른다.
- 재현: 결과 칩이 뜬 상태에서 채팅 창을 닫음 → 오른쪽 아래 상자 칩을 바탕화면으로 끌기 → 원래 폴더에서 파일이 사라졌는지 확인.
- 수정: `return .copy` 하나로 되돌린다. 슬랙·메일 같은 앱도 `.copy`만으로 받는다. SwiftUI 채팅 칩(`App.swift:266-278`)은 `NSItemProvider`라 해당 없음.

### 2. MCP 시간 초과 한 번이면 이후 모든 파일 작업이 죽고, 사용자는 복구할 수 없음 (확정)

- 위치:
  - `backend/MCP/Sources/SymbioMCP/MCP.swift:420-438`: 시간 초과·연결 오류마다 `failed = true`.
  - 같은 파일 `:310, :363, :397`: `!failed`가 아니면 바로 `ToolError.connection("MCP가 연결되어 있지 않습니다.")`.
  - `failed = false`는 `connect()`(`:270`)에만 있다. `AsyncRuntimeWorker.run()`(`backend/App/Sources/SymbioApp/Worker.swift:358-411`)은 처음에 한 번만 연결하고 다시 연결하지 않는다.
  - Planner는 ToolError를 모델에 `tool_error:`로 돌려줄 뿐이다(`Planner+Tools.swift:107, 294`). 백엔드는 IDLE·온라인으로 보이지만, 이후 모든 명령이 "찾지 못했습니다"나 엉뚱한 답으로 끝난다(**침묵 실패**).
  - 프런트의 "연결 다시 시작"은 `.disabled(backend.online)`이다(`App.swift:116-117`). 온라인이니 누를 수 없다. 남은 방법은 앱 종료뿐이다.
- 재현: 큰 폴더(예: 홈 전체, node_modules가 든 폴더)를 허용 폴더로 두고 "pdf 다 찾아줘"처럼 30초(`mcp_timeout_seconds` 기본 30) 넘는 검색을 한다. 그다음 아무 명령이나 해 본다.
- 수정(작은 순서):
  1. 시연 전: 허용 폴더를 시연용 작은 폴더로만. 필요하면 `config.json`에 `mcp_timeout_seconds` 60.
  2. 코드: `Worker.perform`에서 결과가 MCP 실패면 `closeAfterStop=false`로 `shutdownFlag.fire()` 해서 백엔드를 재시작하게 하거나(프런트는 asleep처럼 다시 `start()`), `MCPClient`가 `failed`일 때 다음 호출 전에 한 번 재연결하게 한다.
  3. 프런트: "연결 다시 시작"을 항상 켜 두고 `shutdown { start() }`로 강제 재시작하게 한다(`App.swift:116`).

## P1

### 3. "취소" 하나로 백엔드 전체 종료 (확정, 의도된 동작이지만 시연 위험)

- 위치: `Worker.swift:288-301` `cancelActive()`가 `closeAfterStop = true` 후 `shutdownFlag.fire()`를 부른다. 그러면 `run()`이 끝나고 `.stopped(true)`가 나가고, `Bridge.swift:401`에서 루프를 빠져나가 프로세스가 끝난다. 프런트 `Backend.swift:164`는 `STOPPED`로 바뀌고 "연결 종료 · 메뉴에서 다시 시작하세요"를 띄운다. 테스트 `WorkerTests.swift:51`이 이 동작을 고정해 두었다.
- 같이 걸리는 것: 작업 중 ⌘⇧O(`Backend.swift:336-339`)도 `cancel`을 보낸다. 그래서 백엔드가 죽고, `resetWhenIdle`이 남아 다음 시작 때 대화가 지워진다.
- 재현: 긴 명령 실행 중 상태줄 "취소" 클릭.
- 수정: 프런트 terminationHandler(`Backend.swift:154-170`)에서 사용자가 누른 취소로 끝났으면 자동으로 `start()`한다(`userCancelled` 플래그 하나). 또는 `cancelActive`가 작업만 취소하고 워커는 살려 두게 한다. 시연 중에는 취소를 누르지 않는다.

### 4. 잠들었다 깨면 첨부·후속 맥락이 조용히 사라짐 (확정)

- 위치:
  - `Backend.swift:45` `sleepAfter = 600`초. `:401`의 조건은 `!chatShown`인데, `chatShown`(`:55-57`)에는 `NSApp.isActive`가 필요하다. 그래서 **창이 보여도 Keynote·Finder가 앞에 있으면** 10분 뒤 잠든다.
  - 백엔드 첨부는 메모리에만 있다(`Runtime.swift:122, 154-160`). 프로세스가 끝나면 사라진다.
  - `start()`(`Backend.swift:126-133`)는 `approval`, `choices`만 지우고 **`attachment`는 두기 때문에** 첨부 칩이 화면에 남는다. 사용자가 "이 파일 요약해줘"를 보내면 백엔드에는 첨부가 없다. 그러면 되묻기나 엉뚱한 파일 검색으로 이어진다. `submit`(`:322-324`)이 칩을 지워서 흔적도 안 남는다.
- 재현: 파일 첨부 → Keynote로 10분 넘게 발표 → Symbio로 돌아와 전송.
- 수정: `start()`에서 `attachment = nil`, `dragFiles = []`로 화면과 백엔드를 맞추고 알림 한 줄. 또는 `whenOnline`에 `send("attach", path)` 재전송을 넣는다. 시연용으로는 `sleepAfter`를 3600으로.

### 5. 백엔드가 죽은 직후 쓰기 → SIGPIPE로 앱 크래시 (추정, 맥 표준 동작)

- 위치: 앱 어디에도 `signal(SIGPIPE, SIG_IGN)`이 없다(`grep` 결과 0건, 백엔드 `Bridge.swift:365`에만 있음). `send()`(`Backend.swift:299-314`)는 `input`이 nil이 아니면 파이프에 쓴다.
- `input`이 nil이 되는 곳은 terminationHandler(`:158`)뿐이다. 다음 두 구간에서는 닫혔거나 상대가 없는 파이프에 쓰게 된다.
  - (a) `stopped` 이벤트(`:245`)는 `online`만 끈다. `state`가 PLANNING으로 남아 있어 **취소 버튼이 계속 보인다**(`App.swift:151-154`). 프로세스가 끝났는데 termination이 아직 처리되지 않은 사이에 취소를 한 번 더 누르면 SIGPIPE가 난다.
  - (b) 잠들기 `shutdown()`(`:411-419`)은 `input?.close()`만 하고 `input`과 `online`은 그대로 둔다. MCP·피드백 정리(최대 5초 이상)가 끝날 때까지 `canSubmit`이 참이라, 그 사이 전송하면 닫힌 핸들에 쓰게 된다.
- 수정(3줄): `applicationDidFinishLaunching` 첫 줄에 `signal(SIGPIPE, SIG_IGN)`. `shutdown()`과 `"stopped"` 처리에서 `input = nil; online = false`, `"stopped"`에서 `state = "STOPPED"`(asleep이면 "SLEEPING").

### 6. 입력창 위에 파일을 놓으면 첨부가 아니라 경로 텍스트가 들어갈 수 있음 (추정)

- 위치: `App.swift:122` `.onDrop`은 패널 전체에 붙어 있다. 그런데 `TextField(axis: .vertical)`(`:300-302`)이 편집 중이면 AppKit 필드 편집기(NSTextView)가 파일 URL 드래그를 먼저 받는다. 더 안쪽 AppKit 뷰가 우선이기 때문이다.
- 결과: 첨부 칩 없이 입력창에 `/Users/.../보고서.hwp`나 `file:///...` 글자가 들어간다. Enter를 누르면 경로 문자열이 명령으로 간다. `isTargeted` 오버레이가 꺼지지 않고 남는 SwiftUI 버그와도 겹칠 수 있다.
- 재현: 입력창 클릭(커서 깜빡임) → Finder에서 파일을 입력창 위에 놓기.
- 수정: 시연 때는 대화 영역(위쪽)에 놓는다. 코드로는 `submit`에서 입력 전체가 허용 폴더 안의 실제 파일 경로 하나면 `attachFile`로 돌린다. 또는 입력창에 `.onDrop(of: [.fileURL])`을 따로 붙여 같은 처리를 한다(맥에서 효과 확인 필요).

### 7. 배포·권한 함정 (확정)

- `native-preview/install-app.sh:6-10`은 **worktree가 아니라 main 체크아웃**(`git-common-dir`의 부모)에서 빌드한다. 이 worktree의 수정은 main에 병합하고 맥에서 pull해야 앱에 들어간다.
- `Bridge.swift:94-111` `staleAppNotice`: 앱에 박힌 트리 해시와 `HEAD:native-preview`가 다르면 **백엔드가 시작할 때마다** 채팅·토스트에 "옛 빌드예요"가 뜬다. 잠들었다 깰 때마다 뜨는 셈이다. 마지막 커밋 뒤에 반드시 다시 설치한다.
- `install-app.sh:18` `codesign --sign -`(ad-hoc): 다시 빌드하면 서명이 바뀐다. 그러면 macOS가 마이크·**입력 모니터링** 권한을 다시 물을 수 있다. 입력 모니터링이 빠지면 다른 앱이 앞에 있을 때 오른쪽 Option 음성 키를 뗀 것을 못 알아챈다(`VoiceInput.swift:64-68`). 그래서 앱을 바꾸는 순간 녹음이 끝나 버린다.

## P2 (시간 남으면)

| # | 위치 | 문제 | 수정 |
|---|---|---|---|
| a | `FileBox.swift:545-551`, `Backend.swift:269-273` | 칩을 한 번 성공적으로 놓으면 상자에서만 지워지고 `Backend.dragFiles`에는 남는다. 채팅에서 다른 칩을 닫으면 `show(dragFiles)`가 놓았던 칩을 되살린다. 같은 파일을 두 번 끌 수도 없다 | 놓은 뒤 지우기를 빼거나 `Backend.removeDragFile`로 통일 |
| b | `VoiceInput.swift:170-173`, `Backend.swift:366-370` | 0.4초 미만·-40dB 미만이면 녹음을 **아무 말 없이** 버린다. 마이크 입력 장치가 잘못 잡혀 있어도 그냥 반응이 없다. `sendVoice`가 `canSubmit` 거짓이면 역시 조용히 지운다 | `Toast.shared.show("error", "목소리가 안 들렸어요")` 한 줄 |
| c | `Config.swift:56`, `Planner+Loop.swift:57` | `maxRunSeconds 90`은 남은 시간만 보고 새 호출을 막는다. 89초에 시작한 LLM 호출이 `llm_timeout 60` + 폴백 모델 60초까지 가면 스피너가 2~3분 돈다. 프런트에는 별도 타임아웃이 없다 | 시연 config에 `llm_timeout_seconds: 25` |
| d | `Backend.swift:203-205` | `Approval` 디코드가 실패하면 `approval=nil`, `state=WAITING_APPROVAL`이 된다. 승인 카드도 없고, 취소 버튼(PLANNING/EXECUTING_TOOL일 때만)도 없고, 입력도 막힌다. 남는 길은 ⌘⇧O뿐이다 | 디코드 실패 시 `send("reject")`나 오류 메시지. 지금 백엔드 출력과는 필드가 맞으므로 가능성은 낮다 |
| e | `App.swift:88`, `Backend.swift:285` | 되묻기 대기(WAITING_USER_INPUT) 중 드롭하면 "작업이 끝난 뒤에…"라고 나온다. 사실 작업은 사용자 답을 기다리는 중이다 | 문구를 "질문에 먼저 답해 주세요"로 |
| f | `Attachment.swift:23-27`, `Tools.swift:76-79` | `.rtfd`·`.app`·패키지형 iWork 문서는 디렉터리다. 그래서 "폴더나 특수 파일은 첨부할 수 없어요"가 나와 사용자가 헷갈린다. 이름 끝이 공백인 파일은 trim 때문에 "허용 폴더 밖이거나…"라는 엉뚱한 이유로 거부된다 | 시연 파일은 일반 파일(.pdf/.hwp/.txt)로 |
| g | `App.swift:344-345` | 드롭 항목이 `String`이면 `URL(string:)`을 쓴다. 공백·한글이 든 생경로는 스킴 없는 URL이 되어 `isFileURL` 거짓 → "경로를 읽지 못했습니다"가 된다. Finder는 Data/URL로 주므로 드묾 | `text.hasPrefix("/")`면 `URL(fileURLWithPath:)` 먼저 |
| h | `Bridge.swift:211-212` | 명령이 막 끝난 순간 취소하면 `cancelActive`가 false → "현재 상태에서 처리할 수 없는 요청입니다."라는 빨간 오류 | 취소는 refuse 대신 조용히 무시 |
| i | `Backend.swift:146-153` | stdout 조각마다 `Task { @MainActor }`를 따로 만든다. 순서 보장은 런타임 관례에 기댄다(실측 문제는 없음) | 직렬 `AsyncStream` 하나로 |

## 확인한 것 (문제 없음)

- 한글 NFC/NFD 경로: 프런트 `offerable`(`Backend.swift:252-267`)과 백엔드 `inside`(`Tools.swift:75-92`)는 Swift `String` 비교(정준 동등)를 쓰고 루트는 `realpath`로 풀어서 비교한다. 경로에 공백·특수문자가 있어도 JSON으로 전달되니 문제없다.
- 폴더 드롭 → "폴더나 특수 파일은…"으로 정상 거부. 여러 파일 드롭 → "한 번에 하나씩" 안내.
- 끌기 시작할 때 파일이 지워졌거나 옮겨졌으면 칩을 닫고 알린다(`FileBox.swift:526-531`, `App.swift:267-273`).
- LLM 네트워크 오류는 `PlannerError`로 바뀌어 IDLE로 돌아온다(`Models.swift:240-248`). 백엔드가 죽지 않는다.

## 시연 전 체크리스트 (맥에서 10분)

1. 이 worktree를 main에 병합 → 맥 main에서 pull → `native-preview/install-app.sh`.
2. 시스템 설정 > 개인정보 보호에서 Symbio의 **마이크·입력 모니터링**이 켜져 있는지 확인(재서명 후 빠질 수 있음).
3. `config.json`의 허용 폴더 = 시연용 작은 폴더 하나. 시연 파일은 그 안의 일반 파일(한글 이름 1개 포함).
4. 1번 P0 확인: 상자 칩을 바탕화면으로 끌어 원본이 남는지 본다.
5. 첨부는 **대화 영역**에 놓는다. 시연 중 **취소·⌘⇧O는 누르지 않는다**.
6. 발표 중 Symbio를 10분 넘게 뒤에 두었다면 첨부를 다시 놓고 시작한다.
7. 이상하면 메뉴 막대 아이콘 → 종료 → Spotlight로 Symbio 다시 열기(가장 빠른 복구).
