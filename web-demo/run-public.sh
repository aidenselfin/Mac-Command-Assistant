#!/bin/bash
# 외부 서버용 실행기: 데모 서버(공개 포트)와 HTTPS 임시 터널을 띄우고, 꺼지면 다시 띄운다.
# 사용: nohup setsid ./run-public.sh >/dev/null 2>&1 &
# 환경: CLOUDFLARED(실행 파일 경로), PORT(기본 8790). AI 키는 web-demo/.env 에만 둔다.
cd -- "$(dirname "$0")"
PORT="${PORT:-8790}"
CF="${CLOUDFLARED:-cloudflared}"
mkdir -p data
echo $$ > data/run-public.pid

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
      [ -n "$url" ] && echo "$url" > data/public_url.txt
    done
    echo "[$(date)] tunnel exited, restart in 10s" >> data/tunnel.log
    sleep 10
  done
}

server_loop &
tunnel_loop &
wait
