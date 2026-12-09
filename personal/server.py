#!/usr/bin/env python3
"""개인용 서버판 Symbio HTTP API. 127.0.0.1에만 열고 토큰 인증을 건다(표준 라이브러리만).

  POST /api/command  {"text": "...", "session": "id"}        → 명령 결과 JSON
  POST /api/approve  {"pending_id": "...", "approve": true}  → 승인·거절
  POST /api/undo     {"undo_id": "(선택)"}                     → 되돌리기
  GET  /api/health                                            → 토큰 없이 살아 있는지만
인증: Authorization: Bearer <토큰>  (토큰 파일: personal/data/token)
"""
from __future__ import annotations

import argparse
import hmac
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import agent as agent_mod
import config
import usage_log
import workspace as wsmod

PROXY_HEADERS = ("cf-connecting-ip", "x-forwarded-for", "x-forwarded-host", "forwarded", "x-real-ip")


def make_handler(agent: agent_mod.Agent, token: str, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "SymbioPersonal/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:  # 본문·토큰은 찍지 않는다
            sys.stderr.write(f"[{self.log_date_time_string()}] {fmt % args}\n")

        def _send(self, obj: dict[str, Any], status: int = 200) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _proxied(self) -> bool:
            return any(self.headers.get(h) for h in PROXY_HEADERS)

        def _guard(self) -> bool:
            """공개 주소 경유·엉뚱한 Host(DNS 재바인딩)·토큰 없는 요청을 막는다."""
            if self._proxied():
                self._send({"error": "프록시·터널을 거친 요청은 받지 않습니다."}, 403)
                return False
            if (self.headers.get("Host") or "") not in allowed_hosts:
                self._send({"error": "허용되지 않은 Host입니다."}, 403)
                return False
            auth = self.headers.get("Authorization", "")
            given = auth[7:] if auth.startswith("Bearer ") else self.headers.get("X-Token", "")
            if not hmac.compare_digest(given.encode(), token.encode()):
                self._send({"error": "토큰이 필요합니다."}, 401)
                return False
            return True

        def _body(self) -> dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 100_000:
                return {}
            try:
                body = json.loads(self.rfile.read(n).decode())
                return body if isinstance(body, dict) else {}
            except ValueError:
                return {}

        def do_GET(self) -> None:
            if self.path == "/api/health":
                if (self.headers.get("Host") or "") in allowed_hosts and not self._proxied():
                    self._send({"ok": True, "service": "symbio-personal"})
                else:
                    self._send({"error": "거부"}, 403)
                return
            self._send({"error": "없는 경로입니다."}, 404)

        def do_POST(self) -> None:
            if not self._guard():
                return
            body = self._body()
            session = str(body.get("session") or "default")[:64]
            if self.path == "/api/command":
                self._send(agent.command(str(body.get("text", "")), session))
            elif self.path == "/api/approve":
                pid = str(body.get("pending_id", ""))
                if not pid or "approve" not in body:
                    self._send({"error": "pending_id와 approve가 필요합니다."}, 400)
                    return
                self._send(agent.approve(pid, bool(body["approve"]), session))
            elif self.path == "/api/undo":
                self._send(agent.undo(body.get("undo_id") or None, session))
            else:
                self._send({"error": "없는 경로입니다."}, 404)

    return Handler


def build_agent() -> agent_mod.Agent:
    config.ensure_data_dir()
    ws = wsmod.Workspace(config.RW_ROOTS, config.RO_ROOTS, config.DATA_DIR, config.SESSIONS_ROOT)
    return agent_mod.Agent(ws, usage_log.UsageLog())


def main() -> None:
    ap = argparse.ArgumentParser(description="개인용 서버판 Symbio")
    ap.add_argument("--port", type=int, default=config.PORT)
    ap.add_argument("--host", default=config.HOST)
    args = ap.parse_args()
    if args.host not in ("127.0.0.1", "localhost"):
        sys.exit("개인용 서버는 127.0.0.1에만 열 수 있습니다(개인 파일을 다룹니다).")
    token = config.load_token()
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(build_agent(), token, args.port))
    print(f"symbio-personal listening on http://127.0.0.1:{args.port} (토큰: {config.TOKEN_FILE})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
