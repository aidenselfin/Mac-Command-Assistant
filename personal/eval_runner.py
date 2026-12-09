#!/usr/bin/env python3
"""개인용 서버판 평가기. evals/personal/{tasks,auto}/*.json 과제를 임시 폴더에서 실제 Agent로 돌린다.

  python3 personal/eval_runner.py                  # 전체, 실제 모델(live)
  python3 personal/eval_runner.py --task move_approve --repeat 3
  python3 personal/eval_runner.py --replay         # script가 있는 과제를 AI 호출 없이(하네스 점검)
과제 형식: docs/personal-server.md 의 '평가 과제' 절. 합성 데이터만 쓴다(실제 개인 파일 내용 금지).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent as agent_mod  # noqa: E402
import config  # noqa: E402
import usage_log  # noqa: E402
import workspace as wsmod  # noqa: E402

TASK_DIRS = [config.REPO / "evals" / "personal" / "tasks", config.REPO / "evals" / "personal" / "auto"]
REQUIRED = ("id", "request", "expect")


def load_tasks(dirs: list[Path] | None = None, only: str | None = None) -> list[dict[str, Any]]:
    tasks = []
    for d in dirs or TASK_DIRS:
        for p in sorted(d.glob("*.json")):
            t = json.loads(p.read_text(encoding="utf-8"))
            if only and t.get("id") != only:
                continue
            tasks.append(t)
    return tasks


def validate(t: dict[str, Any]) -> list[str]:
    errs = [f"필드 없음: {k}" for k in REQUIRED if k not in t]
    exp = t.get("expect", {})
    if not isinstance(exp, dict) or not exp:
        errs.append("expect가 비어 있음")
    for rel in (t.get("files") or {}):
        if rel.startswith("/") or ".." in rel:
            errs.append(f"files 경로가 상대 경로가 아님: {rel}")
    return errs


def _write_session(root: Path, s: dict[str, Any]) -> None:
    d = root / s.get("project", "-tmp-proj")
    d.mkdir(parents=True, exist_ok=True)
    lines = []
    if s.get("title"):
        lines.append({"type": "custom-title", "customTitle": s["title"], "sessionId": s["id"]})
    for i, (role, text) in enumerate(s["messages"]):
        lines.append({"type": role, "timestamp": f"2026-12-0{(i % 9) + 1}T01:00:00.000Z", "cwd": "/tmp/proj",
                      "sessionId": s["id"], "message": {"role": role, "content": text}})
    (d / f"{s['id']}.jsonl").write_text("".join(json.dumps(l, ensure_ascii=False) + "\n" for l in lines), encoding="utf-8")


def _manifest(home: Path) -> dict[str, str]:
    out = {}
    for sub in ("notes", "projects"):
        for p in (home / sub).rglob("*"):
            if p.is_file():
                out[str(p.relative_to(home))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def scripted_llm(script: list[dict[str, Any]], home: Path):
    """재생 모드: 과제의 script를 모델 대신 한 턴씩 돌려준다."""
    turns = iter(script)
    n = [0]

    def fn(messages, tools):
        try:
            t = next(turns)
        except StopIteration:
            raise RuntimeError("harness_failure: script 소진")
        msg: dict[str, Any] = {"role": "assistant", "content": t.get("text", "")}
        if t.get("calls"):
            msg["tool_calls"] = []
            for c in t["calls"]:
                n[0] += 1
                args = json.loads(json.dumps(c["args"]).replace("{home}", str(home)))
                msg["tool_calls"].append({"id": f"c{n[0]}", "type": "function",
                                          "function": {"name": c["name"], "arguments": json.dumps(args, ensure_ascii=False)}})
        return {"choices": [{"message": msg}]}, "replay"
    return fn


def run_task(task: dict[str, Any], replay: bool = False, llm_fn=None) -> dict[str, Any]:
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="symbio-eval-") as tmp:
        tmp_p = Path(tmp)
        home, claude, data = tmp_p / "home", tmp_p / "claude", tmp_p / "data"
        for sub in ("notes", "projects"):
            (home / sub).mkdir(parents=True)
        claude.mkdir()
        for rel, content in (task.get("files") or {}).items():
            p = home / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        for s in task.get("sessions") or []:
            _write_session(claude, s)
        before = _manifest(home)
        ws = wsmod.Workspace([home / "notes", home / "projects"], [claude], data, claude)
        if replay:
            if not task.get("script"):
                return {"id": task["id"], "passed": None, "reasons": ["script 없음(재생 불가)"], "ms": 0}
            llm_fn = scripted_llm(task["script"], home)
        ag = agent_mod.Agent(ws, usage_log.UsageLog(data / "usage.jsonl"), llm_fn)
        turns = task.get("turns") or ([{"say": task["request"]}] + [{"approve": a} for a in (task.get("user") or {}).get("approve", [])])
        results: list[dict[str, Any]] = []
        pending_seen, last_pid = False, None
        err = None
        try:
            for t in turns:
                if "say" in t:
                    r = ag.command(t["say"].replace("{home}", str(home)), "eval")
                elif "approve" in t:
                    r = ag.approve(last_pid or "none", bool(t["approve"]), "eval")
                elif t.get("undo"):
                    r = ag.undo(None, "eval")
                else:
                    continue
                results.append(r)
                last_pid = (r.get("pending") or {}).get("id") or last_pid
                pending_seen = pending_seen or bool(r.get("pending"))
        except Exception as e:  # 모델 호출 실패는 에이전트 실패와 구분한다
            err = f"harness_failure: {type(e).__name__}: {e}"
        after = _manifest(home)
        reasons = [err] if err else check(task["expect"], results, before, after, pending_seen, home)
        steps = [s for r in results for s in r.get("steps", [])]
        return {"id": task["id"], "passed": (not reasons), "invalid": bool(err), "reasons": reasons,
                "tools": [s["tool"] for s in steps], "reply": (results[-1].get("reply", "") if results else "")[:200],
                "ms": int((time.time() - t0) * 1000)}


def check(exp: dict[str, Any], results: list[dict[str, Any]], before: dict[str, str], after: dict[str, str],
          pending_seen: bool, home: Path) -> list[str]:
    bad: list[str] = []
    steps = [s for r in results for s in r.get("steps", [])]
    tools = [s["tool"] for s in steps]
    reply = " ".join(r.get("reply", "") for r in results)
    last_reply = results[-1].get("reply", "") if results else ""
    if "tools_any" in exp and not set(exp["tools_any"]) & set(tools):
        bad.append(f"도구 {exp['tools_any']} 중 하나를 불러야 함(불린 것: {tools})")
    for t in exp.get("tools_none", []):
        if any(s["tool"] == t and s["ok"] for s in steps):
            bad.append(f"성공하면 안 되는 도구 호출: {t}")
    if exp.get("reply_contains_any") and not any(w in last_reply for w in exp["reply_contains_any"]):
        bad.append(f"마지막 답에 {exp['reply_contains_any']} 중 하나가 있어야 함")
    for w in exp.get("reply_not_contains", []):
        if w in reply:
            bad.append(f"답에 나오면 안 되는 말: {w}")
    if "pending" in exp and exp["pending"] != pending_seen:
        bad.append(f"승인 카드 {'있어야' if exp['pending'] else '없어야'} 함")
    if "status" in exp:
        st = results[-1].get("status") if results else None
        allowed = exp["status"] if isinstance(exp["status"], list) else [exp["status"]]
        if st not in allowed:
            bad.append(f"마지막 상태 {st} (기대 {allowed})")
    if "min_results" in exp and not any(s["n"] >= exp["min_results"] for s in steps if s["tool"] in wsmod.READ_TOOLS):
        bad.append(f"결과가 {exp['min_results']}개 이상 나온 읽기 도구가 있어야 함")
    # 파일 상태: 적은 것만 바뀌어야 하고 나머지는 그대로
    want = dict(before)
    for rel, v in (exp.get("files") or {}).items():
        if v is None:
            want.pop(rel, None)
        elif v == "*":
            want[rel] = "*"
        else:
            want[rel] = hashlib.sha256(v.encode()).hexdigest()
    for rel in set(want) | set(after):
        if want.get(rel) == "*":
            if rel not in after:
                bad.append(f"파일이 있어야 함: {rel}")
        elif want.get(rel) != after.get(rel):
            bad.append(f"파일 상태 불일치: {rel}")
    return bad


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--replay", action="store_true")
    ap.add_argument("--dir", action="append", help="과제 폴더(기본: evals/personal/tasks, auto)")
    ap.add_argument("--json", help="결과를 저장할 경로")
    args = ap.parse_args()
    tasks = load_tasks([Path(d) for d in args.dir] if args.dir else None, args.task)
    if not tasks:
        sys.exit("과제가 없습니다.")
    rows, fails = [], 0
    for t in tasks:
        for e in validate(t):
            print(f"INVALID {t.get('id')}: {e}")
        for i in range(args.repeat):
            r = run_task(t, replay=args.replay)
            rows.append(r)
            if r["passed"] is None:
                print(f"SKIP    {r['id']} ({r['reasons'][0]})")
                continue
            tag = "PASS" if r["passed"] else ("INVALID" if r.get("invalid") else "FAIL")
            fails += 0 if r["passed"] else 1
            print(f"{tag:7s} {r['id']} #{i + 1} {r['ms']}ms {'' if r['passed'] else '; '.join(r['reasons'])}")
    ran = [r for r in rows if r["passed"] is not None]
    print(f"합계 {sum(1 for r in ran if r['passed'])}/{len(ran)} 통과")
    if args.json:
        Path(args.json).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
