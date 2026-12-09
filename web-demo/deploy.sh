#!/bin/bash
# 수정 반영 한 줄: ./web-demo/deploy.sh [--no-examples]
# 1) server.py·preflight.py 문법 검사 2) 서버 프로세스만 PID로 재시작(터널 주소 유지)
# 3) 새 프로세스가 health 200을 줄 때까지 대기 4) preflight.py로 공개·QR 주소 실제 답 확인.
# pkill -f '...server.py...'는 이 명령을 담은 셸 자신도 맞아 죽일 수 있어, 줄 처음에 고정한 pgrep으로 PID만 고른다.
set -u
cd -- "$(dirname "$0")"
PORT="${PORT:-8790}"
fail() { echo "배포 실패: $*" >&2; echo "되돌리기: git checkout HEAD~1 -- web-demo/server.py web-demo/index.html && $0" >&2; exit 1; }

python3 -m py_compile server.py preflight.py || fail "문법 오류(서버는 건드리지 않음)"

server_pid() { pgrep -f "^python3 server\.py .*--port $PORT( |\$)" | head -1; }
old=$(server_pid)
[ -n "$old" ] || fail "실행 중인 서버가 없음: systemctl --user restart symbio-demo"

kill "$old"  # run-public.sh의 server_loop가 3초 뒤 새로 띄운다
new=""
for _ in $(seq 1 40); do
  sleep 0.5
  new=$(server_pid)
  [ -n "$new" ] && [ "$new" != "$old" ] && \
    curl -s -o /dev/null -m 3 -w '%{http_code}' "http://127.0.0.1:$PORT/api/health" | grep -q 200 && break
  new=""
done
[ -n "$new" ] || fail "20초 안에 새 서버가 답하지 않음(data/server.log 확인)"
echo "서버 재시작: PID $old → $new"

python3 preflight.py "$@" || fail "점검 실패(위 항목 참고)"
