"""예시 버튼 4개의 실제 AI 응답을 녹화해 replay.json에 저장한다(AI 전체 장애 때 비상 답으로 쓴다).

쓰는 법: cd web-demo && python3 record_replay.py   (Groq 호출 약 10번, 하루 한도 집계는 건드리지 않는다)
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import server

HERE = Path(__file__).resolve().parent
INDEX = (HERE / "index.html").read_text(encoding="utf-8")
PROMPTS = re.findall(r'class="quick-pill" data-prompt="([^"]+)"', INDEX)

server._usage_save = lambda: None  # 녹화는 하루 한도 파일을 건드리지 않는다
server.take_llm_quota = lambda: True

recorded: list[dict] = []
_real = server.call_llm


def _rec(messages, on_wait=None):
    data, model = _real(messages, on_wait)
    msg = data["choices"][0]["message"]
    keep = {"content": msg.get("content") or ""}
    if msg.get("tool_calls"):
        keep["tool_calls"] = [
            {"id": tc.get("id") or f"call_{i}", "type": "function",
             "function": {"name": tc["function"]["name"], "arguments": tc["function"].get("arguments") or "{}"}}
            for i, tc in enumerate(msg["tool_calls"])
        ]
    recorded.append({"choices": [{"message": keep}]})
    return data, model


server.call_llm = _rec
out: dict[str, list] = {}
for p in PROMPTS:
    recorded.clear()
    s = server.DemoSession("record")
    r = server.run_agent_turn(s, p)
    ok = bool(r["reply"]) and (r["pending"] is not None or not r["blocked"])
    print(("OK " if ok else "FAIL ") + p + " -> " + r["reply"][:80].replace("\n", " "), "| 라운드", len(recorded))
    if not ok:
        sys.exit(1)
    out[p] = list(recorded)

(HERE / "replay.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print("저장:", HERE / "replay.json", len(out), "개")
