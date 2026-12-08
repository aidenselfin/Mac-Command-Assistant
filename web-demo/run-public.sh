#!/bin/bash
# 외부 서버용 실행기: 데모 서버(공개 포트)와 HTTPS 임시 터널을 띄우고, 꺼지면 다시 띄운다.
# 사용: nohup setsid ./run-public.sh >/dev/null 2>&1 &
# 환경: CLOUDFLARED(실행 파일 경로), PORT(기본 8790). AI 키는 web-demo/.env 에만 둔다.
cd -- "$(dirname "$0")"
PORT="${PORT:-8790}"
CF="${CLOUDFLARED:-cloudflared}"
mkdir -p data
echo $$ > data/run-public.pid
rm -f data/public_url.txt  # 지난 실행의 주소로 안내하지 않게 먼저 지운다

server_loop() {
  while true; do
    python3 server.py --host 0.0.0.0 --port "$PORT" --provider groq >> data/server.log 2>&1
    echo "[$(date)] server exited, restart in 3s" >> data/server.log
    sleep 3
  done
}

tunnel_loop() {
  while true; do
    rm -f data/public_url.txt
    "$CF" tunnel --no-autoupdate --url "http://127.0.0.1:$PORT" 2>&1 | while IFS= read -r line; do
      echo "$line" >> data/tunnel.log
      url=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' <<< "$line" | head -1)
      # 새 주소는 이름이 퍼지기까지 20~30초 걸린다. 실제로 답할 때만 안내 주소로 쓴다(그 전엔 IP 주소가 직접 화면을 준다).
      [ -n "$url" ] && (for _ in $(seq 1 60); do
        if curl -s -o /dev/null -m 5 -w '%{http_code}' "$url/api/health" | grep -q 200; then echo "$url" > data/public_url.txt; break; fi
        sleep 3
      done) &
    done
    echo "[$(date)] tunnel exited, restart in 10s" >> data/tunnel.log
    sleep 10
  done
}

# 터널 주소가 3분 연속 답하지 않으면 터널만 다시 띄워 새 주소를 받는다(QR은 IP 주소라 그대로 쓸 수 있다).
tunnel_watchdog() {
  fails=0
  while true; do
    sleep 60
    url=$(cat data/public_url.txt 2>/dev/null)
    [ -z "$url" ] && { fails=0; continue; }
    if curl -s -o /dev/null -m 10 -w '%{http_code}' "$url/api/health" | grep -q 200; then
      fails=0
    else
      fails=$((fails + 1))
      if [ "$fails" -ge 3 ]; then
        echo "[$(date)] tunnel unreachable 3x, restarting tunnel" >> data/tunnel.log
        pkill -f -- "--url http://127.0.0.1:$PORT"
        fails=0
      fi
    fi
  done
}

server_loop &
tunnel_loop &
tunnel_watchdog &
wait
