#!/usr/bin/env python3
"""개인용 서버판 Symbio 호출용 작은 클라이언트(know-me 등 같은 서버의 다른 프로그램이 import해서 쓴다).

  import sys; sys.path.insert(0, "/path/to/repo/personal"); import client
  r = client.command("스키복 얘기한 세션 다 모아줘")      # dict: reply, status, data, pending ...
  client.approve(r["pending"]["id"], True)                # 승인이 필요한 일일 때

CLI: python3 personal/client.py "명령 문장"   /   python3 personal/client.py --approve <pending_id> yes|no
토큰은 personal/data/token(권한 600)에서 읽는다. 주소는 127.0.0.1만 쓴다.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any

BASE = os.environ.get("PERSONAL_URL", f"http://127.0.0.1:{os.environ.get('PERSONAL_PORT', '8795')}")
TOKEN_FILE = Path(os.environ.get("PERSONAL_TOKEN_FILE", Path(__file__).resolve().parent / "data" / "token"))


def _post(path: str, body: dict[str, Any], timeout: float = 60.0) -> dict[str, Any]:
    token = os.environ.get("PERSONAL_TOKEN") or TOKEN_FILE.read_text().strip()
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def command(text: str, session: str = "know-me") -> dict[str, Any]:
    return _post("/api/command", {"text": text, "session": session})


def approve(pending_id: str, yes: bool, session: str = "know-me") -> dict[str, Any]:
    return _post("/api/approve", {"pending_id": pending_id, "approve": yes, "session": session})


def undo(undo_id: str | None = None) -> dict[str, Any]:
    return _post("/api/undo", {"undo_id": undo_id})


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) == 3 and a[0] == "--approve":
        out = approve(a[1], a[2].lower() in ("y", "yes", "true", "1"))
    elif a:
        out = command(" ".join(a), "cli")
    else:
        sys.exit(__doc__)
    print(json.dumps(out, ensure_ascii=False, indent=2))
