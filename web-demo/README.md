# Symbio 웹 체험판 (web-demo)

수업 시간 시연용 웹 데모. 브라우저에서 Symbio 명령을 입력해 보는 사이트이며, 파일 시스템은 서버 메모리 안의 **가상 ~/Downloads**다(실제 파일을 읽거나 쓰지 않는다).
표준 라이브러리만 쓰는 Python 3 서버(`server.py`) + 정적 페이지(`index.html`). 로그인은 없다. 외부 공개용으로 하루 한도(전체 명령 1,500회·AI 호출 3,000회·화면 하나당 60회, 한국 시간 0시 초기화, 환경변수 `DEMO_LIMIT_*`로 조정)만 둔다.

## 실행
```
./web-demo/start.sh                 # = python3 web-demo/server.py --host 0.0.0.0 --port ${PORT:-8787}
python3 web-demo/server.py --provider groq|qwen|auto --max-concurrent 20
```
접속: `http://<서버 IP>:8787`

## LLM 설정 (키 값은 저장소에 넣지 않는다)
환경변수 또는 `web-demo/.env`·저장소 루트 `.env`(KEY=VALUE 줄)에서 읽는다.
- `GROQ_API_KEY` — Groq(`openai/gpt-oss-120b`, OpenAI 호환 `/chat/completions`)
- `SCHOOL_QWEN_BASE_URL`, `SCHOOL_QWEN_API_KEY`, `SCHOOL_QWEN_MODEL` — 학교 Qwen(기본 `Qwen3.8-Flash-Next-NVFP4`)
- 기본 모드 `auto`: Groq 우선, 실패 시 학교 Qwen으로 폴백. `groq` 모드도 120b가 429·5xx면 같은 Groq의 `openai/gpt-oss-20b`로 넘긴다(`DEMO_GROQ_FALLBACK_MODEL`, 빈 값이면 끔).

## 사용량 제한
동시 LLM 호출 20(`--max-concurrent`, 최대 20), 세션당 1초 연타 방지, 명령 200자 제한.

## 외부 서버 공개
`CLOUDFLARED=<경로> nohup setsid ./run-public.sh &` — 공개 포트 8790에서 서버를 띄우고, HTTPS 임시 터널 주소를 `data/public_url.txt`에 적는다. IP 주소로 들어오면 그 HTTPS 주소로 넘긴다(음성 입력은 HTTPS에서만 동작). 둘 다 꺼지면 다시 띄운다.

상시 실행은 systemd 사용자 서비스로 한다(에이전트 세션이 끝나도 꺼지지 않고, 재부팅해도 다시 뜬다).
`cp symbio-demo.service ~/.config/systemd/user/ && systemctl --user daemon-reload && systemctl --user enable --now symbio-demo`
터널 주소는 실제로 답할 때만 `data/public_url.txt`에 적고, 3분 연속 답이 없으면 터널만 다시 띄운다.

## 수정 반영
`./web-demo/deploy.sh [--no-examples]` — 문법 검사 → 서버 프로세스만 PID로 재시작(터널 주소 유지) → health 대기 → preflight까지 한 번에 한다. `index.html`만 고쳤으면 요청마다 읽으므로 재시작이 필요 없다. `pkill -f 'server.py…'`는 그 명령을 담은 셸까지 죽일 수 있어 쓰지 않는다.

## 데모 직전 1분 점검
`python3 web-demo/preflight.py` — 서비스·공개 주소·QR 주소(IP→터널 넘김)·예시 버튼 4개 실제 답·남은 하루 한도·서버 재시작 반복(최근 5분 10번 이상)·로그 크기·최근 10분 관객 오류(turn-error·Traceback·5xx)를 한 번에 확인한다(약 10초, 명령 4번 사용). 실패하면 고치는 명령을 끝에 보여 준다. `--no-examples`는 명령을 보내지 않고, `--qr <주소>`로 QR 주소를 바꾼다.
