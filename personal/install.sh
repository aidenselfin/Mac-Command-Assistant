#!/usr/bin/env bash
# 개인용 서버판을 systemd 사용자 서비스(127.0.0.1:8795)로 올리고 야간 개선 cron을 건다. 공개 체험판은 건드리지 않는다.
set -eu
REPO="$(cd "$(dirname "$0")/.." && pwd)"
UNIT="$HOME/.config/systemd/user/symbio-personal.service"
mkdir -p "$(dirname "$UNIT")" "$REPO/personal/data"
cat > "$UNIT" <<UNIT_EOF
[Unit]
Description=Symbio 개인용 서버판 (127.0.0.1:8795, 토큰 인증)
After=network-online.target

[Service]
Type=simple
WorkingDirectory=$REPO/personal
ExecStart=/usr/bin/python3 $REPO/personal/server.py
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
UNIT_EOF
systemctl --user daemon-reload
systemctl --user enable --now symbio-personal
chmod +x "$REPO/personal/overnight.sh"
LINE="30 3 * * * $REPO/personal/overnight.sh"
( crontab -l 2>/dev/null | grep -v 'personal/overnight.sh' || true; echo "$LINE" ) | crontab -
echo "서비스 설치됨: systemctl --user status symbio-personal / cron: $LINE"
