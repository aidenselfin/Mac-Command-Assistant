# 자기 피드백 루프

앱이 스스로 실패를 감지해 지침(lesson) 후보나 코드 수정을 제안·검증하는 기능입니다. 운영 절차는 [`self-improvement-guide.md`](self-improvement-guide.md)에 있습니다.

기본으로 켜져 있습니다. 명령을 처리하는 동안 사용자 입력, 메인 LLM 요청·응답, 상태 전이, 결과를 `.voice-action/feedback.sqlite3`(권한 600)에 기록하고, 명령이 끝날 때마다 아래 규칙으로 문제를 감지합니다.

기록 정책:

- 모든 문자열은 저장 전에 API 키·`Bearer` 토큰을 가린 뒤 자르고 직렬화합니다. signature도 같습니다.
- 도구 결과(파일·웹 본문), system 프롬프트, 쓰기 `content`는 길이와 해시만 저장합니다. 도구 인자는 200자 이하 값만 남깁니다.
- 사용자 입력은 4,000자, assistant 응답과 결과 문장은 앞 300자만 저장합니다. 응답이 파일 내용을 다시 인용하면 그 앞부분은 남을 수 있습니다.
- event는 14일 보관하며, 오래된 기록은 다음 실행 시작 때 지웁니다. 이미 저장된 예전 형식의 기록은 자동으로 다시 정제되지 않으니, 필요하면 DB 파일을 직접 지우세요.
- DB가 다른 프로세스에 잠겨 있으면 50ms만 기다리고 해당 기록을 건너뜁니다. 피드백 오류는 명령 실행을 막지 않습니다.
- DB·report·`.voice-action` 폴더가 symlink면 피드백을 끕니다.

| 규칙 | 조건 |
| --- | --- |
| R1 | 같은 오류가 24시간 안에 서로 다른 실행 3회 |
| R2 | 한 실행에서 같은 도구·인자 호출 2회 이상 |
| R3 | 10분 안에 비슷한 명령 3회 |
| R4 | 쓰기 거절, 또는 승인 후 5분 안에 undo |
| R5 | 직전 명령 10분 안의 정정·지시 ("아니…", "다시…", "왜…", "…말고", "다음부턴…", "앞으로는…", "제대로") |
| R6 | clarification 최대 횟수 초과 |
| U1 | 사용자가 `/feedback 내용`으로 직전 답변에 의견을 남김 (반복 조건 없음) |
| R8 | 한 실행의 모델 호출이 6회 이상 (호출 한도 10회 안에서 낭비 포착) |
| R9 | 한 실행에서 검색 도구 호출이 4회 이상 |

## `/feedback` 의견

채팅에 `/feedback 검색 결과가 너무 많아, 수정해줘`처럼 입력하면 그 글은 명령으로 실행되지 않고 직전 답변에 대한 의견으로 저장됩니다(`user_feedback` event). 반복을 기다리지 않고 바로 U1로 OpenRouter 분석을 요청하며, 근거는 직전 실행 기록과 그 의견입니다. 대화 기억과 첨부는 그대로 남고, 질문에 답하는 중에는 받지 않습니다. 분석 결과는 다른 규칙과 같이 lesson **후보**나 코드 수정 요청으로만 이어집니다.

감지되면 백그라운드에서 OpenRouter 모델이 그 사건의 근거 run만 보고 원인을 분석해 다음 중 하나를 적용합니다. 메인 LLM 설정과 안전 규칙(RiskGuard, 승인, 허용 경로)은 바꾸지 않습니다.

- lesson: 분석 결과는 먼저 **후보**로 저장되고, 백그라운드 일꾼이 `symbio-dev eval --live --repeat 3`을 후보와 같은 코드의 기준선 2회(캐시 재사용)와 비교합니다. 기준선 최고 점수를 넘고 한 번도 안 지던 과제가 지지 않으면 **자동 채택**, 그런 회귀가 있으면 자동 거절, 그 밖에는 후보로 보류합니다(수동 `--lesson-on/--lesson-off ID`). 채택하면 다음 명령부터 system 프롬프트 끝에 힌트로 추가합니다. 명령이 시작될 때 고정되어, 실행 중 끝난 분석은 그 명령에 끼어들지 않습니다. 최대 5개이며, 그 lesson을 실제로 받은 서로 다른 3개 명령에서 같은 문제가 재발하면 자동 폐기됩니다.
- code_fix: 코드를 고쳐야 하는 원인이면 일꾼이 별도 worktree·브랜치(`work/autofix-<사건 번호>`)에서 개발자 에이전트(`codex exec`, 없으면 `claude -p`)에게 수정과 회귀 테스트 추가를 맡깁니다. diff가 허용 범위(`backend/`·`docs/`·`README.md`·새 평가 과제)를 벗어나거나 보호 파일(`backend/Guard`·`Config.swift`·`backend/Undo`·`backend/MCP`·`backend/Feedback`·`backend/Dev`·`scripts/`·`native-preview/`·`AGENTS.md`·`CLAUDE.md`·`Package.swift`)을 건드리거나 기존 테스트·평가 과제를 고치면 버립니다. 개발 검사 도구(`symbio-dev check`: 빌드·테스트·평가 재생·변형 케이스)가 모두 통과하면 `main`에 fast-forward로 합치고(main이 그새 움직였으면 main을 가져와 다시 검사한 뒤 한 번 더 시도) 되돌릴 지점으로 태그 `autofix-pre-<번호>`를 남깁니다. 합칠 수 없으면 브랜치만 남깁니다. 하루 코드 수정 3회·평가 2회 한도, 같은 signature는 하루 한 번. 끄려면 `VOICE_ACTION_FEEDBACK_AUTONOMY=off`. 결과는 `--lessons`의 `[자동 개선]`과 `.voice-action/autonomy.log`에 남습니다.

URL·경로·승인 관련 단어가 든 lesson과 credential이 섞인 분석 결과는 채택하지 않습니다. 이 키워드 필터는 보조 장치이지 보안 경계가 아니며, 실제 안전은 코드의 RiskGuard·URL·경로 검증이 보장합니다.

설정은 `.voice-action/config.env` 또는 환경변수에서만 읽습니다(`config.json`의 값은 쓰지 않음).

```
OPENROUTER_API_KEY=...                     # 없으면 기록·감지만 하고 분석은 생략
VOICE_ACTION_FEEDBACK_AUTONOMY=on          # off면 lesson 자동 평가·코드 자동 수정을 끔
VOICE_ACTION_FEEDBACK=on                   # off면 전부 끔
VOICE_ACTION_FEEDBACK_MODEL=anthropic/claude-sonnet-5.5  # OpenRouter의 아무 모델 ID
VOICE_ACTION_FEEDBACK_DAILY_LIMIT=20       # 최근 24시간 분석 요청 한도 (취소된 요청 포함)
```

종료 시 진행 중인 분석은 최대 5초 기다린 뒤 취소합니다. 취소해도 이미 보낸 요청은 한도에 포함됩니다.

lesson 관리: `swift run --package-path backend/App symbio lessons`(활성·후보 목록), `symbio lessons on ID`(후보 채택), `symbio lessons off ID`(비활성화·후보 거절). 채택 절차는 `docs/self-improvement-guide.md` 5.2절.
