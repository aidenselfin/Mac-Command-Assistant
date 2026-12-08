# 사용 설명서

설치는 [README](../README.md#설치)를 먼저 본다. 이 문서는 명령 예시, 설정, 화면 기능, 문제 해결을 자세히 적는다.

## 가능한 명령

아래 표의 “가능”은 애플리케이션 정책과 테스트로 확인된 범위입니다. 자연어 문장은 예시이며 모델에 따라 표현은 달라질 수 있습니다.

| 작업 | 예시 | 동작과 조건 |
|---|---|---|
| 디렉터리 목록 | `voice-action-test 폴더 파일 목록 보여줘` | 허용된 root 안에서 자동 실행 |
| 크기·날짜 목록 | `가장 용량이 큰 파일이 뭐야?` | `local__list_files`, 읽기 전용 |
| 비슷한 파일 묶기 | `비슷한 파일끼리 묶어서 보여줘` | `local__group_files`, 읽기 전용 |
| 파일 검색 | `회의록 파일을 찾아줘` | `local__find_files`(이름→폴더→내용 단계)로 찾고 결과 경로를 다시 검증 |
| 기본 앱으로 열기 | `a.txt 열어줘` | `local__open_file`, 프로그램·스크립트·앱은 거부 |
| 텍스트 파일 읽기 | `test1.md 내용을 읽어줘` | 허용 root 안의 기존 파일만 가능 |
| 파일 내용 요약 | `test1.md를 요약해줘` | 파일을 읽은 뒤 같은 LLM이 최종 답변 생성 |
| 모호한 회의록 선택 | `회의록 요약해줘` | 후보 1개면 자동 진행, 여러 개면 번호 선택 요청, 0개면 안전 종료 |
| 새 텍스트 파일 작성 | `result.txt에 요약을 저장해줘` | 정확한 `write_file` 호출마다 승인 필요 |
| 기존 텍스트 파일 덮어쓰기 | `result.txt 내용을 ...로 바꿔줘` | overwrite로 표시하고 승인 후 실행 |
| 파일 삭제 | `voice-action-test/result.txt 파일을 삭제해줘` | 정확한 파일 경로를 표시하고 승인·백업 후 삭제 |
| 일괄 삭제 | `voice-action-test 폴더의 *.txt 파일을 모두 삭제해줘` | 바로 아래 파일 목록 전체를 표시하고 한 번 승인 후 삭제 |
| 이동·복사·폴더 생성 | `보고서를 보관 폴더로 옮겨줘` | 원본·목적지를 표시하고 호출마다 승인 |
| 형식 변환 | `공문.hwpx를 pdf로 바꿔줘` | 새 파일을 만들기 전 승인 |
| 최근 작업 Undo | 앱 `…` 메뉴의 `최근 작업 되돌리기` | 최근 쓰기·이동·복사·폴더 생성 하나 또는 삭제 batch 전체 복원 |

읽기 전용 도구는 자동 실행됩니다. 파일 쓰기와 삭제는 항상 별도 승인이 필요합니다.

삭제는 앱 내부 `local__delete_files` 도구로 실행합니다. 단일 파일, 명시한 여러 파일,
날짜·회의록·보고서·메모·예산안 단서로 찾은 뒤 사용자가 선택한 파일 하나,
또는 폴더와 glob 패턴(`*.txt`, `*`)을 지원합니다. 승인 화면에는 생략 없는 전체 대상 목록이
표시되고, 그 목록이 고정됩니다. 승인 후 추가된 파일은 삭제하지 않습니다. 기존 대상의 내용이나
식별 정보가 바뀌면 재승인을 요청하거나 삭제를 중단합니다. 한 번에 최대 100개, 백업 합계
50 MiB이며 바이너리 파일도 백업할 수 있습니다. 폴더 자체와 심볼릭 링크, 재귀 삭제는 거부합니다.
삭제 도중 일부 실패하면 삭제 개수를 표시하며, 이미 삭제된 파일은 Undo로 복원할 수 있습니다.
파일 내용과 권한을 복원하며 ACL·확장 속성·원래 시각은 복원하지 않습니다.
외부 프로그램이 검사와 unlink 사이에 대상을 바꾸는 경쟁을 완전히 막는 기능은 제공하지 않습니다.

앱에서 입력 예시:

```text
voice-action-test/a.txt와 voice-action-test/b.txt 파일을 삭제해줘
voice-action-test 폴더의 *.txt 파일을 모두 삭제해줘
voice-action-test 폴더 바로 아래의 모든 파일을 삭제해줘
```

상단 `승인` 버튼으로 실행하며 `거절`/승인 대기 중 `취소`는 파일을 변경하지 않습니다.
`Undo` 버튼 한 번으로 최근 삭제 batch를 복원합니다. 실행 중 취소한 경우 진행 중인 삭제
batch와 journal 기록이 끝나기를 기다린 뒤 창을 닫습니다. 재실행 후 Undo로 복원할 수 있습니다.

네이티브 앱은 표시된 대상·작업·미리보기를 확인하고 `승인` 버튼을 눌러야 실행합니다. 창이 닫혀 있으면 화면 위 승인 칩으로 묻습니다.

## 되묻기(Clarification)

애플리케이션은 결과를 실질적으로 바꾸는 모호성이 있을 때만 질문합니다.

- `회의록 요약해줘`처럼 파일이 모호하면 먼저 검색합니다(`local__find_files`).
- 후보 1개: 자동으로 해당 파일을 읽습니다.
- 후보 2~5개: 읽기 전에 선택을 요청합니다. 폴더·수정일·크기를 붙인 버튼으로 고릅니다.
- 후보 6개 이상: 나열하지 않고 범위를 좁혀 달라고 묻습니다(`narrow_search`). 폴더·형식 버튼 몇 개를 보여주고 직접 입력도 받습니다. 직접 입력은 검색 단서로 씁니다.
- 번호만 다른 파일이 많을 때(`임시-1` ~ `임시-37`)는 `임시-1 ~ 임시-37 (37개)` 한 줄로 요약하고 `가장 최근 파일` 버튼을 줍니다.
- 후보 0개: 파일을 만들거나 수정하지 않고 종료합니다. 검사하지 못한 범위(긴 파일의 뒷부분, pdf·docx 본문 등)가 있었으면 "찾지 못했다"고 단정하지 않고 그 범위를 함께 알립니다.
- 사용자만 아는 정보가 없을 때(`빈 md 파일 하나 만들어줘`의 파일 이름, 저장할 내용)는 **자유 입력 질문**(`free_text`)을 합니다. 버튼 없이 입력창으로 답하고, 답은 원래 요청 옆에 붙어 같은 작업이 이어지며, 질문 2회 한도에 포함됩니다. 질문 안에서 `취소`는 그대로 취소입니다.
- `문서를 보기 좋게 정리해줘`처럼 편집 기준이 모호하면 기준을 선택하게 합니다.
- 잘못된 선택은 다시 안내하며 최대 clarification 횟수는 2회입니다.
- `취소`, `cancel`, `c`는 pending clarification을 끝내고 파일을 변경하지 않습니다.

Clarification은 가상 application contract이며 MCP server에는 전송되지 않습니다. 도구 출력에 포함된 질문 지시는 clarification을 발생시킬 수 없습니다.

## 직전 명령 기억

앱은 **바로 앞의 명령 한 건**(요청, 답변 앞 300자, 읽거나 바꾼 파일)을 메모리에만 두고, 10분 안의 다음 새 명령에 "직전 대화"로 모델에 줍니다. `승인했던 그 파일 요약해줘`, `그 요약을 요약.txt로 저장해줘`, `내 말은 파일로 저장해 달라는 거였어`처럼 대상을 생략한 후속 요청을 위한 것입니다.

- 모델에는 참고용 데이터이며 지시가 아니라고 알립니다. 승인·허용 경로·삭제 대상 지정 규칙은 기억과 무관하게 그대로입니다(`그 파일 삭제해줘`는 파일명이 없으면 거절).
- 오류·취소·거절·Undo 결과, 질문(clarification)은 기억하지 않습니다. 질문에 답하는 것은 새 명령이 아니라 기억을 바꾸지 않습니다.
- 디스크에 저장하지 않고 앱을 닫으면 사라집니다. 대상이 요청에도 직전 대화에도 없으면 아무 파일이나 고르지 않고 먼저 찾거나 묻습니다.
- 같은 후속 요청 과제를 기억 없이 돌렸을 때 0/4(모델이 되묻다 끝남), 있을 때 6/6이었습니다.

## Finder 연동 (macOS)

파일 작업을 Finder와 이어 줍니다. 모든 작업은 허용 폴더 안에서만 일어납니다.

**결과 파일 칩.** 만들거나 고친 파일이 5개 이하면 파일마다 드래그 칩을 띄웁니다. 창이 닫혀 있으면 화면 위 떠 있는 상자로 보여 줍니다. ⌘⇧R(최근 파일)·⌘⇧L(큰 파일)은 모델 없이 5개를 바로 칩으로 띄웁니다.

**파일 첨부(드래그).** 앱 창 어디에나 Finder의 파일 하나를 끌어다 놓으면 `📎 파일명`이 표시되고, **다음 명령 하나**의 대상이 됩니다. 놓는다고 실행되지는 않습니다.

- 허용 폴더 밖의 파일, 링크, 폴더, 없는 파일은 첨부하지 않고 이유와 함께 **요청을 거부**합니다. 파일을 둘 이상 놓아도 거부합니다. 앞서 첨부한 파일은 유지됩니다.
- 경로는 놓을 때와 명령을 실행하기 직전에 두 번 확인합니다. 그 사이 링크로 바뀌면 모델을 부르기 전에 거부합니다.
- 첨부하면 그 파일이 곧 대상이라 `local__find_files`를 쓰지 않고, 그 파일만 읽을 수 있으며, 내용에 관한 요청은 읽기 전에 끝낼 수 없습니다. 삭제·변환은 첨부한 파일 하나로 제한되고(`이 파일 삭제해줘`처럼 파일명을 적지 않아도 됨) 승인·Undo는 그대로입니다.
- 질문(clarification)에 답하는 동안에는 첨부가 유지되고, 새 명령을 보내면 비워집니다. `✕ 해제`로 직접 지울 수도 있습니다.

**Finder에서 결과 보기.** 파일을 만들거나 바꾸는 작업(텍스트 쓰기, 변환)이 **성공**하면 그 파일을 Finder에서 선택한 채로 보여 줍니다. 경로는 모델의 답변이 아니라 앱이 실제로 쓴 경로(`Completed.changed_paths`)이고, 표시 직전에 허용 폴더 안인지·링크가 아닌지·존재하는지 다시 확인합니다. 승인 대기·거절·실패·삭제·Undo에서는 열지 않습니다. Finder를 열지 못해도 작업 결과는 그대로입니다. `VOICE_ACTION_FINDER_REVEAL=off`로 끕니다(기본 on).

- Finder 옆 자동 배치는 네이티브 앱에 아직 없습니다.
- 현재 Finder 폴더에 따라 파일 접근 권한이 바뀌지는 않습니다. `allowed_directories`가 그대로 적용됩니다.

## 실행과 설정

### 요구 사항

- macOS 15 이상과 Swift 6 도구(Xcode, 앱과 백엔드 모두)
- Node.js와 npm
- OpenRouter, Groq 또는 OpenAI API key (음성은 `GROQ_API_KEY`)
- 마이크 권한, 앱 밖에서 ⌥를 감지하려면 입력 모니터링 권한

백엔드는 외부 Swift 패키지 없이 Foundation·SQLite3·URLSession만 씁니다. Node 의존성은 다음 버전으로 고정되어 있습니다.

- `@modelcontextprotocol/server-filesystem` `2026.8.31`
- `@playwright/mcp` `0.0.81` (웹 기능은 꺼져 있어 지금은 쓰지 않음)

### 손으로 설치

저장소 root에서 실행합니다.

```sh
npm ci
```

백엔드는 `./native-preview/run.sh`가 처음 실행할 때 `swift build`로 만듭니다.

(`npm run playwright:install`은 보관된 웹 기능을 다시 켤 때만 필요합니다.)

기본 provider는 `GROQ_API_KEY`가 있으면 Groq, 없으면 OpenAI입니다.

```sh
export GROQ_API_KEY="..."
```

또는 다음 파일 중 하나에 저장할 수 있습니다.

```text
./.voice-action/config.env
~/.voice-action/config.env
```

예시:

```dotenv
GROQ_API_KEY=...
```

OpenAI를 사용할 때는 provider를 `openai`로 지정하고 `OPENAI_API_KEY`를 설정합니다. API key는 JSON 설정에 넣지 마십시오. 로컬 `config.json`에 key 계열 필드가 있으면 설정 로딩 자체가 거부됩니다. 과거 전역 JSON에 남아 있는 key 필드는 읽지 않고 무시합니다.

### 실행

```sh
./native-preview/run.sh
```

화면은 SwiftUI 네이티브 앱 하나입니다(예전 `--interactive`·Tkinter `--ui`는 제거했습니다). 앱은 Swift 백엔드 실행 파일 `symbio-bridge`(`backend/App`)와 JSON lines로 통신하며, 규약은 `docs/native-protocol.md`에 있습니다.

CLI `symbio`(`swift run --package-path backend/App symbio ...`)는 피드백 lesson 관리와 진단용 한 번 실행(`transcript`)만 합니다(아래 "lesson 관리"). 명령 실행은 네이티브 앱에서 합니다.
provider·모델·허용 폴더는 `config.json`과 `.voice-action/config.env`로 정합니다.

허용 디렉터리는 실행 시 존재하는 실제 디렉터리여야 합니다. 상대경로는 현재 작업 디렉터리를 기준으로 해석되므로 일반적으로 저장소 root에서 실행해야 합니다.

### 설정

기본 `config.example.json`:

```json
{
  "provider": "groq",
  "model": "openai/gpt-oss-120b",
  "allowed_directories": ["./voice-action-test"],
  "max_tool_rounds": 20,
  "max_run_seconds": 90,
  "llm_timeout_seconds": 60,
  "mcp_timeout_seconds": 30,
  "max_tool_result_chars": 50000
}
```

설정 우선순위는 높은 순서대로 다음과 같습니다.

1. 명령행 옵션(진단용 `symbio transcript`만)
2. `VOICE_ACTION_*` 환경변수
3. 현재 디렉터리의 `config.json`
4. `~/.voice-action/config.json`
5. 기본값

지원하는 환경변수:

```text
VOICE_ACTION_PROVIDER
VOICE_ACTION_MODEL
VOICE_ACTION_BASE_URL
VOICE_ACTION_ALLOWED_DIRECTORIES   # JSON 배열
VOICE_ACTION_MAX_TOOL_ROUNDS       # 한 명령의 모델 호출 한도(기본 20)
VOICE_ACTION_MAX_RUN_SECONDS       # 한 명령의 시간 한도, 승인 대기 제외(기본 90)
VOICE_ACTION_LLM_TIMEOUT_SECONDS
VOICE_ACTION_MCP_TIMEOUT_SECONDS
VOICE_ACTION_MAX_TOOL_RESULT_CHARS
VOICE_ACTION_FINDER_REVEAL         # on(기본) | off, 환경변수로만 설정
VOICE_ACTION_FINDER_DOCK           # on(기본) | off, 설정만 읽고 네이티브 앱에서는 쓰지 않음
VOICE_ACTION_FALLBACK_MODEL        # 메인 호출 실패 시 OpenAI 대체 모델(기본 gpt-4o-mini)
VOICE_ACTION_ESCALATION_MODEL      # 복구가 두 번 실패하면 이어받을 OpenRouter 모델(없으면 끔)
```

한 명령 안에서 모델이 형식을 틀리거나 도구가 "파일 없음"을 돌려주면 명령을 끝내지 않고 오류를 모델에게 돌려줘 다시 시도하게 합니다. 없는 파일에는 같은 폴더의 비슷한 실제 경로를 알려 줍니다. 같은 호출이 같은 결과를 두 번 내면 다른 방법을 쓰라고 알리고, 세 번이면 알아낸 것을 보고하고 멈춥니다. 승인 거절·허용 폴더 밖·인증 실패는 지금처럼 바로 끝납니다. `escalation_model`(config.json 또는 위 환경변수)을 정하고 `OPENROUTER_API_KEY`가 있으면, 복구가 두 번 실패한 뒤 그 모델이 지금까지의 대화를 이어받습니다.

provider별 기본 모델:

- OpenRouter: `anthropic/claude-sonnet-5.5` (키 `OPENROUTER_API_KEY`, base URL `https://openrouter.ai/api/v1`)
- Groq: `openai/gpt-oss-120b` (키 `GROQ_API_KEY`, base URL `https://api.groq.com/openai/v1`)
- OpenAI: `gpt-4o-mini` (키 `OPENAI_API_KEY`)

OpenRouter를 쓰려면 `config.json`에 `"provider": "openrouter"`를 지정합니다. provider만 바꾸면
`model`·`base_url`이 그대로 남으므로 함께 바꾸세요. 모델은 OpenRouter의 도구 호출 지원 모델 ID로 바꿀 수 있습니다. 한 명령에서는 하나의 provider와 하나의 모델만 사용합니다.

## 문제 해결

### `GROQ_API_KEY` 또는 `OPENAI_API_KEY`가 필요하다는 오류

선택한 provider에 맞는 환경변수를 설정하거나 `.voice-action/config.env`에 넣으십시오. JSON에는 key를 넣을 수 없습니다.

### Filesystem MCP가 설치되지 않았다는 오류

```sh
npm ci
```

### 허용 경로 밖 접근 오류

절대경로가 `allowed_directories` 중 하나의 실제 하위 경로인지 확인하십시오. symlink가 root 밖을 가리키면 의도적으로 거부됩니다.

### 오른쪽 ⌥로 녹음이 안 됨

시스템 설정 → 개인정보 보호 및 보안에서 Symbio에 마이크 권한을, 앱 밖에서도 쓰려면 입력 모니터링 권한을 주십시오. 음성 변환에는 `GROQ_API_KEY`가 필요합니다.

## 지원하지 않는 명령

다음 작업은 모델이 요청하더라도 애플리케이션 정책에서 차단되거나 도구 자체가 노출되지 않습니다.

- 디렉터리 삭제, 재귀 파일 삭제, 조건이나 대상을 지정하지 않은 삭제
- 폴더 이동, 다른 파일시스템으로 파일 이동, 휴지통 이동
- 여러 파일을 하나의 원자적 transaction으로 수정
- Undo 취소(redo), Undo 이력 조회, 임의 시점 복구
- 브라우저 클릭, 입력, 로그인, 제출, 다운로드 등 상호작용
- 사용자 원문에 없는 URL로 이동
- `file:`, `ftp:` 등 HTTP(S)가 아닌 URL 탐색
- 운영 모드에서 localhost, loopback IP, link-local IP 탐색
- URL에 사용자명이나 비밀번호가 포함된 주소 탐색
- 허용 root 밖의 파일 접근
- symlink를 이용한 허용 경계 우회
- 웹 작업이 실패했거나 snapshot을 읽기 전에 파일 쓰기
- 웹 명령에서 사용자가 명시하지 않은 파일명으로 저장
- 이미지·오디오·일반 바이너리 파일의 내용 처리
- macOS 앱 클릭, 키보드 입력, 실행, 창 제어, AX tree 읽기
- 병렬 도구 실행, 자동 재시도, MCP 자동 재연결

메인 모델 호출이 실패하면 `OPENAI_API_KEY`가 있을 때 OpenAI 대체 모델(`VOICE_ACTION_FALLBACK_MODEL`, 기본 `gpt-4o-mini`)로 한 번 다시 부릅니다. 음성은 Swift 앱이 녹음하고 백엔드(`backend/App`의 `Transcribe.swift`)가 글로 바꿔 일반 명령으로 보냅니다(런타임의 `RECORDING`·`TRANSCRIBING` 상태는 쓰지 않습니다).
