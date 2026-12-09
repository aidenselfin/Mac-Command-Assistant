# 개인용 서버판 Symbio (`personal/`)

웹 체험판(`web-demo/server.py`)의 승인·되돌리기·도구 호출 구조를 바탕으로, 원격 서버(`ubuntu-4gb-nbg1-3`)의 **실제 파일과 Claude 세션 기록**을
말로 찾고 정리하는 개인용 판이다. 맥은 대상이 아니다. 공개 체험판(`symbio-demo.service`, 8790)은 건드리지 않고 **별도 프로세스·포트(8795)**로 돈다.
표준 라이브러리만 쓴다(AI 호출만 Groq/Qwen HTTP).

## 보안 (개인 파일을 다루므로 최우선)
- `127.0.0.1:8795`에만 연다. `--host 0.0.0.0`은 서버가 거부한다. 공개 터널·프록시에 연결하지 않는다.
- 모든 `/api/command|approve|undo`에 토큰이 필요하다(`Authorization: Bearer`). 토큰은 `personal/data/token`(권한 600, 첫 실행 때 생성).
- `CF-Connecting-IP`·`X-Forwarded-*` 같은 프록시 머리글이 있거나 `Host`가 `127.0.0.1:포트`가 아니면 토큰이 맞아도 403(터널 경유·DNS 재바인딩 방어).
- 허용 폴더: `~/interview_me/{notes,data/inbox,me,blog}`, `~/projects`(읽기·쓰기), `~/.claude/projects`(**읽기 전용**). 심볼릭 링크는 실제 위치로 풀어 검사한다.
- `.env`·`*.pem`·`*secret*`·`*token*` 등 이름의 파일은 열기·검색·목록에서 뺀다.
- 쓰기·이동·삭제·폴더 만들기는 승인 카드가 먼저다. 승인하면 실행하고 되돌리기 기록(`personal/data/undo/`)을 남긴다. 삭제는 휴지통 폴더로 옮겨 복구할 수 있다.
- **AI 호출로 나가는 것**: 명령 문장과 도구 결과(파일 이름·검색된 줄·읽은 파일 앞 6000자·세션 제목)가 Groq(`gpt-oss-120b`→`20b`, 실패 시 학교 Qwen)로 간다. 비밀 파일은 읽지 않지만, 읽으라고 한 노트의 내용은 나간다.

## 실행
```
personal/install.sh                       # systemd 사용자 서비스(symbio-personal) + 야간 개선 cron(03:30)
python3 personal/server.py                # 직접 실행(포트 8795, PERSONAL_PORT로 변경)
systemctl --user status symbio-personal
```
AI 키는 `personal/.env`(또는 환경변수 `GROQ_API_KEY`). 없으면 공개 체험판의 `web-demo/.env`를 읽기만 한다. 키는 기록·로그에 남기지 않는다.
설치 스크립트는 **실행한 저장소 폴더**를 서비스에 박는다. 브랜치를 옮기거나 폴더를 지우면 새 위치에서 `personal/install.sh`를 다시 실행한다.

## API (명령 → 결과 JSON)
```
curl -s -H "Authorization: Bearer $(cat personal/data/token)" -d '{"text":"스키복 얘기한 세션 다 모아줘","session":"know-me"}' http://127.0.0.1:8795/api/command
```
| 경로 | 본문 | 응답 핵심 |
|---|---|---|
| `POST /api/command` | `text`, `session`(선택) | `reply`(사람에게 읽어 줄 글), `status`(`ok`·`empty`·`pending`·`error`·`undone`), `data`(도구별 구조화 결과), `pending`(승인 카드), `steps`, `latency_ms` |
| `POST /api/approve` | `pending_id`, `approve`(true/false) | `reply`, `status`(`approved`·`rejected`), `undo_ids` |
| `POST /api/undo` | `undo_id`(선택, 없으면 가장 최근) | `reply`, `status` |
| `GET /api/health` | 없음 | 토큰 없이 `{"ok":true}`(프록시 경유는 403) |
대기 중 승인 카드가 있을 때 같은 `session`으로 "응/네/승인"·"아니/취소"라고 보내도 된다. "되돌려줘"는 가장 최근 작업을 되돌린다.

도구: `list_directory` `find_files`(이름) `search_content`(본문) `read_file` `recent_files` `find_sessions`(세션 제목·날짜·첫 질문·경로·검색어 횟수) / 승인 필요: `move_file` `delete_file` `write_file` `create_directory`.
"~~ 얘기한 세션 모아줘" 꼴은 AI 없이 바로 찾는 빠른 길(0.5초)이고, 나머지는 AI가 도구를 골라 1~3초 걸린다.

## know-me에서 부르는 법 (know-me 파일은 아직 수정하지 않았다)
같은 서버·같은 사용자라 `personal/client.py`를 import하면 된다(토큰 파일을 알아서 읽는다).
연결 지점은 `/home/vibe-dev/interview_me/tools/knowme_mcp_server.py`의 `TOOLS` 딕셔너리(`dispatch_work` 옆)다. 붙일 때는 이 도구 정의를 넣는다.
```python
sys.path.insert(0, "/home/vibe-dev/.../personal")   # 이 저장소 경로(install.sh를 실행한 곳)
import client

def tool_symbio_command(args: dict) -> str:
    r = client.command(args["text"], "know-me")
    out = r.get("reply", r.get("error", ""))
    if r.get("pending"):
        out += f" [승인 대기 id={r['pending']['id']}: symbio_approve로 승인/거절]"
    return out

def tool_symbio_approve(args: dict) -> str:
    return client.approve(args["pending_id"], bool(args["approve"]), "know-me").get("reply", "")

TOOLS["symbio_command"] = {"fn": tool_symbio_command, "description": "서버의 실제 파일·Claude 세션 기록을 말로 찾고 정리한다(이동·삭제는 승인 필요).",
    "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"], "additionalProperties": False},
    "annotations": {"title": "서버 파일·세션 찾기", "readOnlyHint": False, "openWorldHint": False}}
```
`symbio_approve`도 같은 모양으로 등록한다(`pending_id`, `approve`). know-me는 `claude.ai` 쪽 커넥터라 새 도구는 커넥터를 다시 연결해야 보일 수 있다.

## 사용 기록과 실패 신호 (`personal/data/usage.jsonl`, 권한 600, git 제외)
명령마다 한 줄: `id`·`ts`·`session`·`input`·`steps`(도구·인자·결과 개수·ms)·`reply`·`status`·`latency_ms`·`model`·`signals`.
이후 행동은 `event` 줄(`approved`·`rejected`·`undone`·`superseded`), 나중에 안 사실은 `signal` 줄로 덧붙는다.

| 실패 신호 | 언제 |
|---|---|
| `rephrased` | 같은 세션에서 120초 안에 비슷한 말(글자 2-gram 유사도 0.3↑)이나 "아니/다시/그거 말고"로 다시 요청 → **앞 명령**에 붙는다 |
| `rejected` | 승인 카드를 거절·취소 |
| `undone` | 승인해서 실행한 것을 되돌림 |
| `empty_result` | 읽기 도구가 모두 0개를 돌려줌 |
| `error` | 도구·AI 호출 오류 |
| `blocked` | 안전 경계(허용 폴더 밖·비밀 파일)에 걸림 |

## 평가 과제 (`evals/personal/{tasks,auto}/*.json`)
기존 `evals/tasks` 형식을 따른다: `files`(임시 홈의 `notes/…`·`projects/…`), `sessions`(합성 세션), `request`, `user.approve`(또는 `turns`: `say`/`approve`/`undo`),
`script`(재생 모드용 모델 답), `expect`(`files` 변경만 적음·`tools_any`·`tools_none`·`reply_contains_any`·`reply_not_contains`·`pending`·`status`·`min_results`).
`tasks/`는 손으로 쓴 14개, `auto/`는 야간 개선이 만든 것(합성 데이터만).
```
python3 personal/eval_runner.py --replay            # AI 호출 없이 하네스 점검(script가 있는 과제)
python3 personal/eval_runner.py --repeat 3          # 실제 모델(Groq, 거의 무료)
python3 -m unittest discover -s personal/tests      # 안전 경계·승인·기록·인증·야간 반영 시험 21개
```

## 야간 자가개선 (`personal/nightly.py`, `personal/overnight.sh`)
사용자 피드백 없이 쓴 기록만 본다. cron 03:30(`overnight.sh`)이 `claude_pick_account.py`로 한도 80% 안의 계정을 골라 **Sonnet**(`claude -p --model sonnet --tools ""`, 저장소를 못 보는 빈 폴더)을 부른다. Opus는 쓰지 않는다.
1. `signals`가 붙은 명령을 우선순위(바꿔 말함 > 빈 결과 > 오류 > 거절 > 되돌림 > 차단)로 최대 5개 고른다.
2. Sonnet이 **합성** 평가 과제 1개와 일반화된 지침 한 줄을 제안한다(실제 이름·내용 복사 금지, 바라는 결과가 불분명하면 건너뜀).
3. 과제를 현재 지침으로 3번 돌려 **재현**을 확인한다(통과하면 "재현 안 됨", 회귀 과제로만 보관).
4. 지침을 `personal/lessons.md`에 넣고 새 과제 3/3 통과 + 기존 통과 과제 회귀 없음일 때만 반영한다. 아니면 파일을 되돌리고 한 번 더 제안받는다. 3밤 못 고친 것은 사람 몫으로 남긴다.
5. 반영분만 `lessons.md`·`evals/personal/auto/`를 커밋한다(되돌리기: `git revert`). 서버는 명령마다 `lessons.md`를 다시 읽어 재시작 없이 반영된다.
6. 아침 보고 한 줄을 `personal/data/morning-report.txt`에 덮어쓴다(누적은 `nightly-report.jsonl`, 장부는 `data/.overnight/LEDGER.json`):
   `2026-12-10 서버판 Symbio 야간 개선: 고친 것 N개, 남은 실패 M개`
지침은 최대 12줄이다(넘으면 사람이 정리). 코드는 고치지 않고 지침과 평가 과제만 바꾼다.

## 한계
- 지침 한 줄로 못 고치는 실패(도구·코드 결함)는 "남은 실패"로만 센다. 코드 수정은 사람이 한다.
- `rephrased` 판정은 글자 유사도 기반이라 같은 주제의 새 질문이 섞일 수 있다(Sonnet이 불분명하면 건너뛴다).
- 세션 검색은 본문 문자열 일치다(의미 검색 아님). 약 250MB를 훑는 데 0.5초 안팎이고, 세션이 훨씬 늘면 색인이 필요하다.
- 승인 대기 카드는 서버 메모리에 있어 서비스를 다시 시작하면 사라진다(되돌리기 기록은 파일이라 남는다).
