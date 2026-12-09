#!/usr/bin/env bash
# 야간 자가개선 실행기. cron에서 부른다: 30 3 * * * <repo>/personal/overnight.sh
# tools/overnight_init.py 장부(.overnight/LEDGER.json)와 같은 모양으로 기록하고, 모델은 Sonnet만 쓴다(Opus 상시 루프 금지).
# 한도 80% 안의 계정이 없으면 06:00까지 5분마다 다시 확인하고, 그래도 없으면 다음 밤으로 미룬다.
set -u
cd "$(dirname "$0")/.." || exit 1
mkdir -p personal/data
exec /usr/bin/flock -n personal/data/nightly.lock python3 personal/nightly.py --until "${NIGHTLY_UNTIL:-06:00}" >> personal/data/nightly.log 2>&1
