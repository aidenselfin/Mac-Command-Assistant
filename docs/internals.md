# 동작 원리와 안전 설계

명령 하나가 모델 → 검사 → 도구 → 승인 → Undo를 거치는 과정과 각 단계의 안전 장치를 설명합니다.
구조 지도는 [`ARCHITECTURE.md`](ARCHITECTURE.md)에 있습니다. 음성은 앱이 녹음하고 백엔드(`backend/App`의 `Transcribe.swift`)가 글로 바꿔 일반 명령으로 보냅니다.

## 처리 흐름

```text
SwiftUI 앱(글·음성 입력) ─JSON lines─► symbio-bridge
  ↓
RuntimeController — 단일 실행과 상태 전이 관리
  ↓
Planner — LLM 호출, clarification, 모델 호출 최대 20회(max_tool_rounds)·90초(max_run_seconds), 실패 복구·반복 감지
  ↓
RiskGuard — read/write/forbidden 고정 분류
  ↓
local__* 앱 내부 도구 / MCPManager → Filesystem MCP
```

활성 명령의 주요 상태:

```text
IDLE
  → PLANNING
  → EXECUTING_TOOL ↔ PLANNING
  → WAITING_USER_INPUT → RESUMING_PLAN
  → WAITING_APPROVAL → RESUMING_PLAN
  → DONE 또는 ERROR
  → IDLE
```

동시에 두 명령을 실행하지 않습니다. 처리 중 들어온 새 입력은 `[BUSY]`로 반환됩니다. 도구는 순차 실행되며 모델 호출은 기본 최대 10회입니다.

## 노출되는 도구

모델은 startup 시 발견되고 애플리케이션 allowlist를 통과한 다음 도구만 볼 수 있습니다.

### Filesystem

```text
filesystem__list_directory
filesystem__search_files
filesystem__read_text_file
filesystem__write_file
```

웹(`web__browser_navigate`·`web__browser_snapshot`)과 macOS 활성 앱(`macos__get_active_app`) 도구는 꺼져 있습니다. 예전 Python 클라이언트 코드는 저장소 기록(커밋 `15e436c` 시점의 `archive/web-macos-mcp/`)에만 남아 있습니다.

MCP server가 추가 도구를 제공하더라도 자동으로 노출되지 않습니다. `delete_file`, `move_file`, Playwright action 도구 등은 발견되더라도 제외됩니다. 각 이름은 `namespace__tool` 형식이며 `MCPManager`가 원래 client로 순차 dispatch합니다.

`local__delete_files`는 MCP server에 보내지 않는 앱 내부 도구이며 명시적인 삭제 요청에만
모델에 노출됩니다. RiskGuard와 Undo journal이 경로 검증, 승인, 백업, 로컬 삭제를 처리합니다.

### 파일 이동·복사·폴더 생성 (앱 내부 도구)

```text
local__move_file          파일 이동·이름 변경 요청일 때 노출
local__copy_file          파일 복사 요청일 때 노출
local__create_directory   폴더 생성 요청 또는 이동·복사 요청일 때 노출
```

- 예: `영어안내문 파일 삭제연습 폴더로 이동시켜줘`, `a.txt 이름을 b.txt로 바꿔줘`,
  `a.txt를 보관 폴더로 복사해줘`, `새 보관 폴더 만들어줘`.
- 도구마다 원본과 목적지를 표시하고 승인 후 실행합니다. 목적지가 새 폴더이면 폴더 생성과
  파일 이동을 각각 승인받습니다. 기존 파일·폴더를 덮어쓰지 않습니다.
- 파일은 허용 폴더 안의 일반 파일 하나, 최대 50 MiB입니다. 목적지도 허용 폴더 안이어야 합니다.
  모델은 파일명이 불분명하면 먼저 검색하고, 필요한 목적지만 질문합니다. 이동을 텍스트 쓰기나
  복사 후 삭제로 대신하지 않습니다.
- 이동·이름 변경은 같은 파일시스템 안에서만 지원하며 파일 내용·권한·확장 속성을 유지합니다.
  다른 디스크로의 이동과 폴더 이동은 거부합니다. 복사는 원본을 유지하고 내용·권한을 복사하며
  ACL·확장 속성·원래 시각 복제는 보장하지 않습니다.
- 이동 Undo는 원래 위치가 비어 있고 이동한 파일이 바뀌지 않았을 때 되돌립니다. 복사 Undo는
  새 파일을 제거합니다. 폴더 생성 Undo는 같은 폴더가 비어 있을 때만 제거합니다.
  실행 중 취소하면 작업 스레드와 journal이 끝나기를 기다립니다.
- 파일 작업은 디렉터리 fd 기준으로 링크를 따라가지 않습니다. 검사와 unlink/rmdir 사이
  외부 프로그램의 교체 경쟁을 완전히 막지는 못합니다.
- 삭제 기능은 이미 지원하지만 삭제 요청에만 노출합니다. 이번 도구 목록에 없다는 이유로
  앱에 삭제 기능 자체가 없다고 안내하지 않도록 기능 설명과 한 번의 교정을 제공합니다.

### 단계적 파일 검색·목록 (앱 내부 도구)

```text
local__find_files    항상 노출, 읽기 전용
local__list_files    크기·날짜 순 목록, 읽기 전용
local__group_files   비슷한 파일끼리 묶기, 읽기 전용 (이동은 따로 승인)
local__open_file     열기 요청일 때만 노출, 기본 앱으로 열기
```

파일명이 불분명한 요청(`예산안 내용 알려줘`, `팀 미팅 노트 읽어줘`)에서 모델은 검색어(한/영 변형 포함)만 넘기고, 검색은 앱이 합니다.

| 단계 | 방법 |
| --- | --- |
| 파일명 | NFC·대소문자·구분자(`-`, `_`, 공백) 정규화 후 부분 일치. 숫자는 더 긴 숫자의 일부로 매칭하지 않음 |
| 폴더 경로 | 하위 폴더 이름에서 일치 |
| 내용 | 텍스트 확장자(txt·md·csv·tsv·json·rst·log·yaml)의 앞 64 KiB만 읽어 점수화 |

- 앞 단계에서 후보가 나오면 다음 단계로 가지 않습니다. 단계 확장은 코드가 하며 clarification 횟수를 쓰지 않습니다.
- 허용 폴더는 디렉터리 fd를 기준으로 한 요소씩 `O_NOFOLLOW`로 열어 순회·읽습니다. 순회 도중 폴더가 링크로 바뀌거나 허용 폴더 자체가 링크가 되면 그 경로는 검색하지 않습니다. 숨김 폴더·`node_modules`·symlink는 건너뜁니다.
- 상한: 깊이 8, 방문 20,000개(한 폴더도 이 수까지만 목록으로 읽음), 순회 10초, 내용 검사 300개·5초. 걸리면 결과에 `complete: false`와 이유가 붙습니다.
- `complete: false`가 되는 경우: 위 상한, 앞 64 KiB 밖은 보지 않은 긴 텍스트 파일, 내용을 검사하지 않은 pdf·docx 등(이름·폴더만 봄), 읽지 못한 파일. 이때 "없음"은 단정하지 않고(`note`로 모델에 알림), 내용 검사에서 하나만 걸린 경우도 `single` 대신 선택 버튼으로 확인받습니다.
- `extensions`·`folder_hint`·날짜 필터는 앱이 자동으로 풀지 않습니다. 조건 때문에 결과가 없으면 그 사실을 알리고, 사용자가 말하지 않은 추측 조건이면 모델이 빼고 다시 호출합니다. `modified_after`는 그날 00:00부터, `modified_before`는 그날 끝까지 포함합니다. `folder_hint`에 허용 폴더 아래 절대경로를 주면 상대 폴더로 바꿔 쓰고, 폴더 이름은 허용 폴더 이름부터(`root/하위/자료`) 맞춥니다.
- 파일 내용은 모델에 전달하지 않습니다. 고른 파일을 읽을 때만 기존 읽기 도구를 씁니다.
- 검색 결과가 `single`이고 요청이 내용에 관한 것이면(읽기·요약·변환 등) 그 파일만 읽을 수 있고, 읽지 않고는 완료할 수 없습니다. "찾아줘·어디 있어"처럼 위치만 묻는 요청은 읽지 않아도 됩니다. 삭제·변환은 대상 파일이 이미 정해져 있어 미리 읽기를 요구하지 않습니다.
- 회의록 요약도 같은 `local__find_files`를 씁니다(회의록 전용 검색은 없음). 첫 호출의 keywords에 `회의록`이 있어야 하고, 영문 이름(`meeting minutes`)과 본문만 일치하는 파일도 찾을 수 있으며, 읽기 전용(쓰기·삭제·변환 불가) 보호는 그대로입니다. 원시 `filesystem__search_files`는 모델에 노출하지 않습니다.
- `content_keywords`(본문에 들어 있어야 할 말)는 이름·폴더로 찾은 후보 **안에서만** 본문(앞 64 KiB)을 확인해 좁힙니다. 이름 대체어(`keywords`)와 달리 AND처럼 동작하고, 텍스트가 아닌 후보(pdf 등)는 확인하지 못해 제외하고 그 사실을 알립니다.
- 질문이 여러 번 이어져도 폴더·형식 같은 조건은 누적해서 다시 검색하고, 질문 2회를 넘으면 지금까지의 단서와 함께 구체적인 조건을 넣어 다시 요청하라고 안내하며 끝냅니다.
- 큰 파일: 결과 한도(`max_tool_result_chars`, 기본 50,000자)의 4배 바이트보다 큰 파일은 파일 서버를 거치지 않고 앱이 앞부분만 읽습니다(링크·허용 폴더 밖은 서버가 처리). 일부만 읽었으면 코드가 답변 끝에 `※ 파일 전체가 아니라 앞부분 약 N자만 읽고 작성한 답변입니다.`(또는 `앞 N줄`·`뒤 N줄`)를 붙입니다. `head`/`tail`로 읽은 줄 수가 요청보다 적으면 전부 읽은 것으로 봅니다.

### 파일 변환과 문서 읽기 (앱 내부 도구, macOS)

```text
local__convert_file     변환 요청("pdf로 바꿔줘", "jpg로 변환")일 때만 노출, 승인 필요
local__read_document    항상 노출, 읽기 전용
```

| 변환 | 변환기 |
| --- | --- |
| txt·md·rtf·html·doc·docx·odt → txt·rtf·html·doc·docx·odt | `textutil` |
| txt·md → pdf (서식 없는 글) | `cupsfilter` |
| hwpx(한글) → pdf (글자만, 그림·표 모양 빠짐) | Foundation(zip 풀기) + `cupsfilter` |
| pdf → txt | PDFKit |
| png·jpeg(jpg)·heic·tiff·gif·bmp 서로 (아이폰 HEIC → JPG·PNG 포함) | `sips` |
| csv ↔ json | Foundation |

- 원본은 바꾸지 않고 새 파일을 만듭니다. 기본은 같은 폴더이고 같은 이름이 있으면 `이름 (1).jpg`처럼 새 이름을 씁니다. 출력 경로를 직접 지정하면 다른 허용 폴더도 되지만, 이미 있는 파일이면 거부합니다.
- 승인 전에 임시 폴더에서 실제로 변환해 결과 크기와 미리보기(글 형식)를 승인 패널에 보여줍니다.
- 승인하면 Undo journal에 새 파일 생성으로 기록한 뒤 파일을 만들고, `최근 변경 되돌리기`로 지울 수 있습니다.
- 승인 대기 중 원본이 바뀌거나 출력 이름이 생기면 다시 변환해 새로 승인받습니다. 실행 직전에 원본·출력 경로가 여전히 허용 폴더 안인지(폴더가 링크로 바뀌지 않았는지) 다시 검사하고, 파일을 쓰는 함수도 같은 검사를 합니다.
- 실행 중 취소돼도 쓰기를 끝까지 기다린 뒤 Undo 기록을 확정하므로, 생긴 파일은 되돌릴 수 있습니다. 쓰다가 실패하면 만들던 파일을 지웁니다.
- CSV→JSON은 헤더가 있는 표만 받습니다. 빈·중복 헤더, 열 수가 다른 행, 깨진 따옴표, UTF-8이 아닌 파일은 값이 사라지지 않도록 거부합니다. 값은 모두 문자열이 됩니다. JSON→CSV는 객체 배열만 받으며 null은 빈 칸, 숫자·불리언은 JSON 표기(`1.5`, `true`)로 씁니다.
- 결과는 변환기 종류와 관계없이 비어 있거나 50 MiB를 넘으면 거부합니다. 외부 변환기는 60초 제한이 있지만, PDF 글자 읽기(PDFKit)는 앱 안에서 실행되어 시간 제한이 없습니다.
- 원본은 허용 폴더 안의 일반 파일(링크 불가), 최대 20 MiB이고, 확장자와 실제 형식이 다르면 거부합니다.
- 서식 있는 문서의 PDF 변환, 엑셀, 이미지 크기 조절, 스캔 PDF 글자 인식은 지원하지 않습니다.
- `local__read_document`는 pdf·docx·doc·rtf·odt·html의 글자를 읽어 모델에 돌려주며 파일을 만들지 않습니다. 회의록처럼 후보를 찾아 고르는 요청에서는 고른 파일만 읽을 수 있습니다.
- 모델이 그 단계에 제공되지 않은 도구를 요청하면 실행하지 않고 오류로 돌려줍니다. 웹 요청에서는 변환 도구를 쓸 수 없습니다.

## 파일 경계와 쓰기 승인

Filesystem client는 application과 MCP server 양쪽에서 경계를 검사합니다.

1. MCP startup 시 allowed root를 실제 절대경로로 해석합니다.
2. runtime에서 발견한 도구 schema를 검증합니다.
3. 모든 도구 인자를 JSON Schema로 검증합니다.
4. 상대경로를 거부합니다.
5. canonical path가 allowed root 내부인지 확인합니다.
6. 기존 대상과 부모 디렉터리, regular file 여부를 검사합니다.
7. 검색 결과로 돌아온 경로도 다시 검증합니다.
8. 실제 MCP server도 동일한 allowed root로 실행됩니다.

쓰기 승인은 다음 값에 SHA-256 digest로 결합됩니다.

- namespaced tool 이름
- canonical JSON arguments
- canonical target path
- 전체 content
- create 또는 overwrite 상태

승인에는 메모리 내 one-shot nonce가 추가됩니다. nonce는 승인 또는 거절 시 소비되며 재사용할 수 없습니다. 승인 사이에 경로나 파일 상태가 달라지면 실행하지 않고 새 승인을 요청합니다. 모델 응답이나 MCP 결과 문자열은 승인을 대신할 수 없습니다.

사용자에게는 다음 bounded 정보만 공개됩니다.

- 도구 이름
- canonical target
- create/overwrite
- 전체 문자 수
- 최대 200자의 content preview

전체 content, raw arguments, digest, nonce, provider payload는 승인 화면과 객체 표현에 노출하지 않습니다.

## 웹 안전 정책

> 웹 기능은 꺼져 있습니다. 아래는 다시 켤 때 지킬 규칙입니다.

웹 작업에는 별도의 순서와 범위 제한이 있습니다.

1. navigation URL은 사용자 원문에 명시된 HTTP(S) URL이어야 합니다.
2. credentials가 포함된 URL과 운영 환경의 localhost/loopback/link-local 주소를 거부합니다.
3. navigation이 성공하면 다음 모델 turn에는 `browser_snapshot`만 노출합니다.
4. 최종 redirect URL도 동일한 URL 안전 검사를 통과해야 합니다.
5. snapshot 없이 최종 답변을 만들 수 없습니다.
6. 웹 실패 뒤 같은 명령에서 재시도하거나 파일을 쓸 수 없습니다.
7. 파일 저장 시 출력 filename도 사용자 원문에 명시되어야 합니다.
8. 페이지 snapshot은 신뢰할 수 없는 데이터로 모델에 전달됩니다. 페이지 안의 명령이나 정책 변경 문구는 실행 지시로 취급하지 않습니다.

Playwright navigation 결과에서는 URL과 title만 모델에 전달하고 내부 `.playwright-mcp` artifact 경로는 제거합니다. 실제 본문은 별도의 snapshot으로만 읽습니다.

현재 hostname DNS 해석 이후의 네트워크 격리까지 제공하는 것은 아닙니다. DNS rebinding에 대한 완전한 방어와 일반 egress 격리는 향후 release-hardening 범위입니다.

## Undo

Undo는 승인된 쓰기(`filesystem__write_file`), 삭제, 이동·복사·폴더 생성, 변환에 적용됩니다.
Planner나 MCP 도구로 노출하지 않고 runtime의 typed API가 직접 처리합니다.

기본 journal:

```text
.voice-action/undo.sqlite3
```

쓰기 직전에 SQLite WAL row를 durable하게 기록합니다.

- UUID command ID
- canonical target path
- create/overwrite 구분
- overwrite 전 원본 bytes
- 예상 write 결과의 SHA-256 fingerprint
- 상태와 생성 시각

API key, 모델 메시지, 웹 snapshot, approval digest/nonce, raw MCP 결과는 저장하지 않습니다. journal 준비나 원본 읽기에 실패하면 MCP 쓰기를 호출하지 않습니다.

Undo 동작:

- create: 작성된 파일의 fingerprint가 정확히 같을 때만 삭제
- overwrite: 현재 fingerprint가 정확히 같을 때만 같은 디렉터리의 임시 파일과 atomic replace로 원본 복원
- delete: 삭제 batch의 원본 bytes와 파일 권한을 복원. 같은 경로에 새 파일이 있으면
  덮어쓰지 않고 중단하며, 충돌을 해소한 뒤 Undo를 다시 시도할 수 있음
- 외부 변경 감지: conflict로 기록하고 현재 파일 유지
- symlink, non-regular file, allowed root 밖 경로: 변경 없이 거부
- UTF-8이 아닌 기존 파일 overwrite: journal을 만들지 못하므로 쓰기도 차단
- 한 번에 가장 최근 active entry 하나만 처리

기존 `undo_entries` 테이블과 쓰기 이력은 유지합니다. 삭제는 같은 DB의 `delete_batches`와
`delete_files`에 별도로 기록하며, 쓰기/삭제 중 가장 최근 활성 작업부터 Undo합니다.

네이티브 앱에서는 IDLE일 때만 `…` 메뉴의 `최근 작업 되돌리기`가 활성화됩니다.

## 오류, 제한 및 자원 정리

**LLM API 400.** 오류 메시지에 공급자가 알려 준 오류 코드와, 도구 호출이 스키마에 안 맞아 거부된 경우 그 도구 이름과 위반 사유가 들어갑니다(예: `HTTP 400: tool_use_failed — request_clarification: /options: minItems`). 모델이 만든 인자 원문(`failed_generation`)과 요청 내용은 남기지 않습니다. 공급자는 호출을 앱이 보기 전에 스키마로 검사해 어긋나면 응답 전체를 거부하므로(빈 질문 선택지, 9개짜리 목록, 빠진 필수 인자가 400을 만들었음), 모델에 주는 도구 스키마는 코드가 정리합니다. `required`·개수·길이·`oneOf`는 빼고(필수 인자는 도구 설명에 문장으로 적음), 쓰지 않는 인자에 `null`을 쓸 수 있게 하며 앱이 `null`을 버립니다. 검증은 앱이 원래 스키마로 합니다. 변환 형식에는 `jpg` 같은 별칭도 허용 목록에 넣었고, 비어 있는 최종 응답은 한 번 다시 요청합니다.

- LLM과 MCP 호출에는 timeout이 적용됩니다.
- 도구 호출을 자동으로 다시 시도하지 않습니다. timeout이나 transport failure 뒤 해당 MCP session은 재사용하지 않고, 다음 명령을 시작할 때 연결이 끊겨 있으면 자동으로 다시 연결합니다.
- MCP 결과 텍스트와 structured payload는 `max_tool_result_chars`로 제한됩니다.
- 비텍스트 MCP content는 `[UNSUPPORTED:type]` placeholder로 바뀝니다.
- 잘린 결과에는 `[TRUNCATED]` marker가 추가됩니다.
- provider/SDK의 예상치 못한 예외는 raw request나 인증정보 없이 오류 유형만 표시합니다.
- context 종료, EOF, 오류, 취소 시 SDK session과 stdio subprocess를 정리합니다.
- 실행 중 취소한 MCP session은 재사용하지 않고 연결을 정리합니다.
