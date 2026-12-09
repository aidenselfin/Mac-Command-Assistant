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

# 데모 시간(17:30~19:00)엔 재시작으로 관객 화면이 끊기지 않게 멈춘다. 꼭 필요하면 FORCE=1.
hm=$(date +%H%M)
if [ "${FORCE:-0}" != 1 ] && [ "$hm" -ge 1730 ] && [ "$hm" -lt 1900 ]; then
  echo "데모 시간(17:30~19:00)이라 재시작하지 않음. 꼭 필요하면: FORCE=1 $0 $*" >&2
  exit 2
fi

server_pid() { pgrep -f "^python3 server\.py .*--port $PORT( |\$)" | head -1; }
old=$(server_pid)
[ -n "$old" ] || fail "실행 중인 서버가 없음: systemctl --user restart symbio-demo"

# 진행 중인 관객 요청(스트림)이 끝날 때까지 최대 20초 기다린다.
for i in $(seq 1 40); do
  n=$(curl -s -m 2 "http://127.0.0.1:$PORT/api/health" | python3 -c 'import sys,json;print(json.load(sys.stdin).get("inflight",0))' 2>/dev/null || echo 0)
  [ "$n" = 0 ] && break
  [ "$i" = 1 ] && echo "진행 중 요청 ${n}개 → 끝날 때까지 대기(최대 20초)"
  sleep 0.5
done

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
