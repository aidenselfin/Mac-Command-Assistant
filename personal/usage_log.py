"""사용 기록(JSONL). 명령마다 입력·도구 호출·결과·지연시간을 남기고, 실패 신호와 이후 행동을 줄로 덧붙인다.

줄 종류
- {"type":"cmd", ...}      명령 하나(입력·steps·reply·status·latency_ms·signals)
- {"type":"event", ...}    이후 행동: approved / rejected / undone / failed_apply
- {"type":"signal", ...}   나중에 알게 된 실패 신호: rephrased(바꿔 말해 다시 요청함) 등
실패 신호 이름: rephrased, rejected, cancelled, undone, empty_result, error, blocked
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

import config

REPHRASE_WINDOW = 120.0  # 초
_RETRY_HINT = re.compile(r"^\s*(아니|아니야|아냐|그게\s*아니|다시|그거\s*말고|말고|아니\s*그게)")
_lock = threading.Lock()
_last: dict[str, dict[str, Any]] = {}  # 세션별 직전 명령


def _clip(v: Any, n: int = config.MAX_MESSAGE_CHARS) -> Any:
    if isinstance(v, str):
        return v if len(v) <= n else v[:n] + "…"
    if isinstance(v, dict):
        return {k: _clip(x, n) for k, x in v.items()}
    if isinstance(v, list):
        return [_clip(x, n) for x in v[:20]]
    return v


def _bigrams(s: str) -> set[str]:
    s = re.sub(r"\s+", "", s.lower())
    return {s[i:i + 2] for i in range(len(s) - 1)}


def similar(a: str, b: str) -> float:
    x, y = _bigrams(a), _bigrams(b)
    return len(x & y) / len(x | y) if x and y else 0.0


class UsageLog:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else config.USAGE_LOG
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _append(self, rec: dict[str, Any]) -> None:
        with _lock:
            fresh = not self.path.exists()
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if fresh:
                self.path.chmod(0o600)

    def event(self, cmd_id: str | None, event: str, **detail: Any) -> None:
        self._append({"type": "event", "ts": time.time(), "cmd_id": cmd_id, "event": event, **_clip(detail)})
        if event in ("rejected", "undone"):
            self.signal(cmd_id, event, **detail)

    def signal(self, cmd_id: str | None, signal: str, **detail: Any) -> None:
        self._append({"type": "signal", "ts": time.time(), "cmd_id": cmd_id, "signal": signal, **_clip(detail)})

    def command(self, rec: dict[str, Any]) -> None:
        """명령 기록을 쓰고, 직전 명령을 바꿔 말한 것이면 직전 명령에 rephrased 신호를 붙인다."""
        sid, text, now = rec["session"], rec["input"], rec["ts"]
        prev = _last.get(sid)
        signals = list(rec.get("signals", []))
        if prev and now - prev["ts"] <= REPHRASE_WINDOW and prev["status"] != "pending":
            if similar(prev["input"], text) >= 0.3 or _RETRY_HINT.search(text):
                rec["rephrase_of"] = prev["id"]
                self.signal(prev["id"], "rephrased", by=rec["id"], new_input=text)
        rec["signals"] = signals
        self._append({"type": "cmd", **_clip(rec)})
        for s in signals:
            self.signal(rec["id"], s)
        _last[sid] = {"id": rec["id"], "ts": now, "input": text, "status": rec["status"]}

    # ------------------------------------------------------------ 읽기(야간 분석용)
    def load(self, since: float = 0.0) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("ts", 0) >= since:
                out.append(r)
        return out

    def failures(self, since: float = 0.0) -> list[dict[str, Any]]:
        """신호가 붙은 명령을 신호 목록·바꿔 말한 문장과 함께 돌려준다."""
        recs = self.load(since)
        cmds = {r["id"]: {**r, "signals": list(r.get("signals", [])), "followups": []}
                for r in recs if r["type"] == "cmd"}
        for r in recs:
            c = cmds.get(r.get("cmd_id") or "")
            if not c:
                continue
            if r["type"] == "signal" and r["signal"] not in c["signals"]:
                c["signals"].append(r["signal"])
                if r["signal"] == "rephrased" and r.get("new_input"):
                    c["followups"].append(r["new_input"])
        return [c for c in cmds.values() if c["signals"]]
