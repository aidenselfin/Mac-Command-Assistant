#!/bin/zsh
set -eu
cd -- "${0:A:h}"
exec python3 server.py --host 0.0.0.0 --port "${PORT:-8787}"
