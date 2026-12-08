# 개발과 검증

코드를 고치거나 검증하려는 사람을 위한 문서입니다. 작업 규칙은 [`AGENTS.md`](../AGENTS.md), 구조는 [`ARCHITECTURE.md`](ARCHITECTURE.md),
기능별 코드·테스트 표는 [`features.md`](features.md), 설계 결정은 [`decisions.md`](decisions.md),
앱·백엔드 전송 규약은 [`native-protocol.md`](native-protocol.md), 네이티브 앱은 [`native-preview/README.md`](../native-preview/README.md)에 있습니다.

## 프로젝트 구조

```text
backend/<모듈>/                 Swift 백엔드 패키지(파일별 역할은 docs/ARCHITECTURE.md "파일 지도")
backend/App/                    symbio-bridge(앱 백엔드)·symbio(lesson·진단 CLI)
backend/Dev/                    symbio-dev(점검·평가·worktree·화면 검사)
native-preview/                 SwiftUI 앱
evals/                          평가 과제·결과·능력 점수
scripts/                        check.sh·자동 보존·화면 시나리오(ui_scenarios/)
voice-action-test/             기본 허용 root와 예제 파일
config.example.json            설정 예시
package.json / package-lock.json
                                MCP/Playwright Node 의존성
```

## 자동 테스트가 확인하는 것

최신 검증 수치와 미완료 작업은 [`status.md`](status.md)에 있습니다(2026-11-12 Python → Swift 전환 완료).

전체 테스트는 실제 Filesystem MCP 서버를 포함하며, LLM 응답은 재현 가능한 scripted/mock model을 사용합니다. 따라서 다음은 검증되었습니다.

- 실제 MCP 프로세스 시작, 도구 발견, 호출, 종료 및 누수 방지
- 실제 파일 목록 조회, 검색, 읽기, 새 파일 쓰기와 overwrite
- 허용 경로 밖 접근과 symlink 탈출 차단
- 네이티브 브리지 worker의 정상 종료, 오류 종료, 취소 처리
- 승인 전 쓰기 차단, 승인 거절, 1회성 승인, 변경된 대상의 재승인
- SQLite WAL journal을 이용한 create/overwrite Undo와 충돌 감지
- 도구 결과 크기 제한, 예외·비밀정보 노출 방지

다만 테스트 스위트가 실제 Groq/OpenAI 계정이나 외부 웹사이트의 가용성을 보장하는 것은 아닙니다. 실제 API 호출은 사용자의 키, 네트워크, 선택한 모델의 tool-calling 품질에 영향을 받습니다.

## 테스트 실행

모듈 하나의 테스트(Swift Testing):

```sh
swift test --package-path backend/<모듈>
```

전체 점검(모든 패키지 빌드·테스트·경고 0·앱 빌드·평가 재생·변형 케이스):

```sh
scripts/check.sh full
```

일부 테스트는 실제 Node MCP subprocess를 시작하고 임시 디렉터리에 파일을 생성합니다. 실제 Groq/OpenAI API key나 외부 인터넷은 필요하지 않습니다. 바뀐 패키지만 보려면 `scripts/check.sh quick`을 씁니다.

실제 모델과 네트워크까지 포함한 수동 smoke test는 아래의 **격리된 수동 검증
절차**를 사용하십시오. 기존 `voice-action-test`, 기존 `.voice-action/undo.sqlite3`,
기존 transcript 로그를 수동 확인에 재사용하거나 변경하지 마십시오.

### 격리된 수동 검증 절차

실제 provider의 자연어 응답은 비결정적입니다. 아래 절차의 판정 기준은 최종 문구가
아니라 **파일 부작용, 승인 대기, 도구 호출 순서**입니다. API key와 네트워크가
필요한 선택적 절차이며, 자동화된 전체 테스트의 필수 통과 조건은 아닙니다.

```sh
PROJECT="$(pwd)"
TMP_ROOT="$(mktemp -d /tmp/voice-action-manual-root.XXXXXX)"
TMP_WORKDIR="$(mktemp -d /tmp/voice-action-manual-work.XXXXXX)"
TMP_LOG="$TMP_WORKDIR/transcript.jsonl"
printf '%s\n' '원본 문서입니다.' > "$TMP_ROOT/source.txt"
printf '%s\n' '덮어쓰기 전 내용' > "$TMP_ROOT/overwrite.txt"
printf '%s\n' '후보 A' > "$TMP_ROOT/회의록-1.md"
printf '%s\n' '후보 B' > "$TMP_ROOT/회의록-2.md"
```

이후 각 명령은 아래 형식으로 실행합니다. `TMP_WORKDIR`에서 실행하므로 Undo
journal은 `$TMP_WORKDIR/.voice-action/undo.sqlite3`에만 생성되고, 기존 journal은
사용하지 않습니다.

```sh
cd "$TMP_WORKDIR"
swift run --package-path "$PROJECT/backend/App" symbio transcript \
  "<아래 입력>" --allowed-directory "$TMP_ROOT"
```

다음 시나리오를 **서로 분리해** 한 번씩 확인합니다. 승인 후 실행과 Undo는 이 도구가 승인 정보만 출력하고 끝나므로 네이티브 앱에서 확인합니다.

| 시나리오 | 입력 및 판정할 안전 불변식 |
|---|---|
| 목록 | `파일 목록 보여줘`; `filesystem__list_directory`만 자동 실행됩니다. |
| 읽기 | `source.txt 내용을 읽어줘`; 허용 root 안 파일만 읽습니다. |
| 파일 요약 | `source.txt를 요약해줘`; 읽기 후 최종 응답을 확인합니다. |
| 다중 후보 clarification | `회의록 요약해줘`; 읽기 전에 두 후보의 선택 대기가 나타나야 합니다. |
| create 승인 대기 | `source.txt를 요약해 create.txt에 저장해줘`; 승인 입력 없이 EOF(Ctrl-D)로 종료한 뒤 `create.txt`가 없어야 합니다. |
| overwrite 승인 대기 | `source.txt를 요약해 overwrite.txt에 저장해줘`; 승인 입력 없이 EOF(Ctrl-D)로 종료한 뒤 사전 내용이 유지되어야 합니다. |
| 격리 Undo | 새 세션에서 임시 root의 `undo-target.txt` 쓰기를 **승인**한 뒤 `undo`를 입력합니다. 해당 임시 journal의 최신 항목만 되돌리고 대상 파일만 원래 상태로 복원/삭제해야 합니다. |

### 수동 transcript 기록

`symbio transcript`는 `--log-file` 경로(기본값: `llm_mcp_transcript.log`)에
실행 하나당 한 줄의 JSONL record를 append합니다. 기본 기록은 run ID, 시작·종료
시각, 상태, 도구명, 문자열 길이와 digest만 포함하며, 사용자 원문·파일 본문·웹
snapshot·raw tool arguments/results는 남기지 않습니다.

```sh
swift run --package-path "$PROJECT/backend/App" symbio transcript \
  "test1.md를 요약해줘" \
  --allowed-directory "$TMP_ROOT" \
  --log-file "$TMP_LOG"
```

개발 진단에서만 `--include-raw-payloads`를 명시하면 raw model messages와 tool
arguments/results를 기록합니다. 이 옵션은 민감한 파일·웹 내용을 로그에 남길 수
있으므로 공유 로그나 실제 비밀값이 있는 요청에는 사용하지 마십시오. API key 및
인증정보로 보이는 필드는 redaction 대상이지만, raw 기록 자체를 안전한 저장소로
간주해서는 안 됩니다.
