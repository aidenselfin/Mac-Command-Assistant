#!/usr/bin/env python3
"""야간 자가개선. 사용자 피드백 없이, 쓴 기록(usage.jsonl)의 실패 신호만 보고 스스로 고친다.

흐름: 실패 신호가 붙은 명령 선택 → Sonnet이 합성 평가 과제와 지침 한 줄 제안 → 과제가 실제로 실패하는지 확인
→ 지침(personal/lessons.md)을 넣고 과제 3/3 통과 + 기존 과제 회귀 없음일 때만 반영 → 한 줄 보고.

  python3 personal/nightly.py                 # 지금 한 번(한도 대기 없이 기본 계정)
  python3 personal/nightly.py --until 06:00   # tools/claude_pick_account.py로 계정을 골라 한도가 날 때까지 기다림
  python3 personal/nightly.py --dry-run       # 후보만 보여 줌
실행 래퍼: personal/overnight.sh (cron·overnight_init 장부와 같은 모양). 모델은 sonnet만 쓴다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent as agent_mod  # noqa: E402
import config  # noqa: E402
import eval_runner as er  # noqa: E402
import usage_log  # noqa: E402

AUTO_DIR = config.REPO / "evals" / "personal" / "auto"
STATE = config.DATA_DIR / "nightly-state.json"
REPORT = config.DATA_DIR / "morning-report.txt"
REPORT_LOG = config.DATA_DIR / "nightly-report.jsonl"
LEDGER = config.DATA_DIR / ".overnight" / "LEDGER.json"
PICKER = "/home/vibe-dev/interview_me/tools/claude_pick_account.py"
MAX_LESSONS = 12
MODEL = "sonnet"  # Opus 상시 루프 금지(한도). 바꾸지 않는다.
PRIORITY = ("rephrased", "empty_result", "error", "rejected", "undone", "blocked")

PROMPT = """너는 개인 서버 비서 'Symbio'(파일·Claude 세션 기록 찾기·정리 에이전트)의 품질 담당이다.
아래는 사용자가 쓴 기록 하나와 실패 신호다. 이것을 평가 과제 1개와 지침 1줄로 바꿔라.

[에이전트 지침(발췌)]
{system}

[에이전트 도구] list_directory, find_files, search_content, read_file, recent_files, find_sessions, move_file, delete_file, write_file, create_directory (쓰기 도구는 승인 카드)

[실패한 기록]
- 사용자 명령: {input}
- 부른 도구(이름·인자·결과 개수): {steps}
- 에이전트 답: {reply}
- 실패 신호: {signals}
- 사용자가 바로 이어서 바꿔 말한 문장: {followups}

[평가 과제 형식 예]
{example}

규칙
1. 과제는 **합성 데이터만** 쓴다. 기록 속 실제 이름·내용·경로는 쓰지 말고, 같은 구조의 가짜 파일·세션으로 바꾼다.
2. files의 키는 notes/… 또는 projects/…로 시작하는 상대 경로다. 세션은 sessions(id,title,messages=[[role,text],..])로 넣는다.
3. expect는 이 실패를 잡아내는 것만 적는다: tools_any, tools_none, reply_contains_any, reply_not_contains, pending, files, status, min_results.
   사용자가 바꿔 말한 문장이 원래 바라던 것의 단서다. 바라던 결과가 불분명하면 {{"skip": "이유"}}만 답한다.
4. lesson은 **일반화한 한 줄**(120자 이내, 한국어, 파일명·사람 이름 금지, 줄바꿈·백틱·URL 금지)이다.
5. JSON 하나만 출력한다: {{"task": {{...}}, "lesson": "..."}}
{prior}"""


# ---------------------------------------------------------------------- 상태·보고
def load_state() -> dict[str, Any]:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"processed": [], "unresolved": {}}


def save_state(st: dict[str, Any]) -> None:
    config.ensure_data_dir()
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def write_report(fixed: int, remaining: int, extra: str = "") -> str:
    line = f"{dt.date.today().isoformat()} 서버판 Symbio 야간 개선: 고친 것 {fixed}개, 남은 실패 {remaining}개{extra}"
    config.ensure_data_dir()
    REPORT.write_text(line + "\n", encoding="utf-8")
    with REPORT_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.time(), "fixed": fixed, "remaining": remaining, "line": line}, ensure_ascii=False) + "\n")
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    try:
        led = json.loads(LEDGER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        led = {"goal": "서버판 Symbio 자가개선(사용 기록의 실패 신호 → 평가 과제 → 지침 반영)", "workdir": str(config.REPO),
               "status": "running", "model": MODEL, "tasks": [], "history": []}
    led["history"].append(line)
    led["last_updated"] = dt.datetime.now().isoformat(timespec="seconds")
    LEDGER.write_text(json.dumps(led, ensure_ascii=False, indent=1), encoding="utf-8")
    return line


# ---------------------------------------------------------------------- 후보 고르기
def pick_candidates(log: usage_log.UsageLog, processed: set[str], limit: int, since: float) -> list[dict[str, Any]]:
    cands = [c for c in log.failures(since) if c["id"] not in processed]

    def rank(c: dict[str, Any]) -> tuple[int, float]:
        best = min((PRIORITY.index(s) for s in c["signals"] if s in PRIORITY), default=len(PRIORITY))
        return best, -c["ts"]
    cands.sort(key=rank)
    return cands[:limit]


# ---------------------------------------------------------------------- Sonnet 호출
def pick_account(until: float | None) -> dict[str, str] | None:
    """한도 80% 안의 계정을 고른다. until(에포크)까지 5분마다 다시 본다. 없으면 None."""
    while True:
        try:
            out = subprocess.run(["python3", PICKER, "--mode", "background"], capture_output=True, text=True, timeout=60).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            out = ""
        parts = out.split("\t")
        if parts and parts[0] == "PICK" and len(parts) >= 3:
            return {"CLAUDE_CONFIG_DIR": parts[1], "account": parts[2]}
        if until is None or time.time() + 300 >= until:
            return None
        time.sleep(300)


def sonnet(prompt: str, env_extra: dict[str, str] | None = None, timeout: int = 300) -> str:
    env = {**os.environ, **{k: v for k, v in (env_extra or {}).items() if k == "CLAUDE_CONFIG_DIR"}}
    with tempfile.TemporaryDirectory(prefix="symbio-nightly-") as cwd:  # 저장소 파일을 못 보는 빈 폴더에서
        r = subprocess.run(["claude", "-p", "--model", MODEL, "--tools", "", "--no-session-persistence", prompt],
                           capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError(f"claude 실패({r.returncode}): {r.stderr[-200:]}")
    return r.stdout


def parse_json(text: str) -> dict[str, Any]:
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b < a:
        raise ValueError("JSON이 없음")
    return json.loads(text[a:b + 1])


def sanitize_lesson(s: str) -> str | None:
    s = " ".join(str(s).split()).lstrip("-• ").strip()
    if not s or len(s) > 160 or re.search(r"[`]|https?://|\.md\b|\.py\b|/home/", s):
        return None
    return s


def make_prompt(c: dict[str, Any], prior: str = "") -> str:
    example = (config.REPO / "evals" / "personal" / "tasks" / "move_approve.json").read_text(encoding="utf-8")
    steps = [{"tool": s["tool"], "args": s["args"], "n": s["n"]} for s in c.get("steps", [])]
    return PROMPT.format(system=agent_mod.SYSTEM_PROMPT.format(today="(날짜)", roots="(허용 폴더)", lessons=agent_mod.load_lessons()),
                         input=c["input"], steps=json.dumps(steps, ensure_ascii=False)[:1500], reply=c.get("reply", "")[:300],
                         signals=", ".join(c["signals"]), followups=" / ".join(c.get("followups", [])) or "(없음)",
                         example=example[:1500], prior=prior)


def propose(c: dict[str, Any], env: dict[str, str] | None, prior: str = "") -> dict[str, Any]:
    return parse_json(sonnet(make_prompt(c, prior), env))


# ---------------------------------------------------------------------- 반영
def read_lessons() -> str:
    try:
        return config.LESSONS_FILE.read_text(encoding="utf-8")
    except OSError:
        return ""


def lesson_count(text: str) -> int:
    return sum(1 for l in text.splitlines() if l.strip().startswith("-"))


def run_n(task: dict[str, Any], n: int, runner: Callable[..., dict[str, Any]]) -> list[dict[str, Any]]:
    return [runner(task) for _ in range(n)]


def all_pass(rs: list[dict[str, Any]]) -> bool:
    return all(r["passed"] for r in rs)


def evaluate_fix(task: dict[str, Any], lesson: str, baseline_pass: set[str], tasks: list[dict[str, Any]],
                 runner: Callable[..., dict[str, Any]]) -> tuple[bool, str]:
    """지침을 넣은 상태에서 새 과제 3/3 통과 + 기존 통과 과제 회귀 없음인지 본다. 통과해도 호출한 쪽이 되돌릴 수 있게 파일은 그대로 둔다."""
    rs = run_n(task, 3, runner)
    if not all_pass(rs):
        return False, "새 과제 불통과: " + "; ".join(sorted({x for r in rs for x in r["reasons"]}))[:200]
    for t in tasks:
        if t["id"] not in baseline_pass or t["id"] == task["id"]:
            continue
        if not runner(t)["passed"] and not any(x["passed"] for x in run_n(t, 2, runner)):  # 흔들림은 재시도로 거른다
            return False, f"회귀: {t['id']}"
    return True, "ok"


def process(c: dict[str, Any], env: dict[str, str] | None, baseline_pass: set[str], tasks: list[dict[str, Any]],
            runner: Callable[..., dict[str, Any]] = er.run_task, proposer: Callable[..., dict[str, Any]] = propose) -> str:
    """후보 하나 처리. 'fixed' | 'no_repro' | 'skipped' | 'unresolved' 를 돌려준다."""
    prior = ""
    for attempt in range(2):
        try:
            prop = proposer(c, env, prior)
        except Exception as e:  # Sonnet·JSON 오류는 이 후보만 넘긴다
            print(f"  제안 실패: {e}")
            return "unresolved"
        if "skip" in prop:
            print(f"  건너뜀: {prop['skip']}")
            return "skipped"
        task, lesson = prop.get("task"), sanitize_lesson(prop.get("lesson", ""))
        if not isinstance(task, dict) or not lesson:
            prior = "\n[이전 시도 오류] task 또는 lesson 형식이 맞지 않았다. 규칙 4를 다시 확인하라."
            continue
        task["id"] = f"auto_{c['id']}"
        task.setdefault("family", "auto.usage")
        errs = er.validate(task)
        if errs:
            prior = f"\n[이전 시도 오류] 과제 검증 실패: {errs}"
            continue
        first = run_n(task, 3, runner)
        if any(r.get("invalid") for r in first):
            print("  평가 장애(모델 호출 실패) — 다음 밤에 다시")
            return "unresolved"
        if all_pass(first):
            save_task(task)
            print("  현재 지침으로도 통과 — 재현 안 됨(회귀 과제로만 보관)")
            return "no_repro"
        before = read_lessons()
        if lesson_count(before) >= MAX_LESSONS:
            print("  지침이 가득 참 — 사람이 정리해야 함")
            return "unresolved"
        config.LESSONS_FILE.write_text((before.rstrip("\n") + "\n" if before.strip() else "# 개인용 Symbio 지침(야간 자가개선이 평가를 통과한 것만 추가)\n") + f"- {lesson}\n", encoding="utf-8")
        ok, why = evaluate_fix(task, lesson, baseline_pass, tasks, runner)
        if ok:
            save_task(task)
            print(f"  반영: {lesson}")
            return "fixed"
        config.LESSONS_FILE.write_text(before, encoding="utf-8")  # 되돌림
        print(f"  기각({why})")
        prior = f"\n[이전 시도] 지침 '{lesson}'을(를) 넣었으나 기각됨: {why}. 다른 방식의 지침이나 과제로 다시 제안하라."
    return "unresolved"


def save_task(task: dict[str, Any]) -> None:
    AUTO_DIR.mkdir(parents=True, exist_ok=True)
    (AUTO_DIR / f"{task['id']}.json").write_text(json.dumps(task, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def commit(n_fixed: int) -> None:
    paths = [str(config.LESSONS_FILE), str(AUTO_DIR)]
    subprocess.run(["git", "-C", str(config.REPO), "add", "--"] + paths, check=False)
    if subprocess.run(["git", "-C", str(config.REPO), "diff", "--cached", "--quiet", "--"] + paths).returncode == 0:
        return
    msg = f"chore(personal): 야간 자가개선 — 지침 {n_fixed}개 반영, 평가 과제 추가\n\nCo-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
    subprocess.run(["git", "-C", str(config.REPO), "commit", "-m", msg, "--"] + paths, check=False, capture_output=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="서버판 Symbio 야간 자가개선")
    ap.add_argument("--since-hours", type=float, default=48)
    ap.add_argument("--max-cases", type=int, default=5)
    ap.add_argument("--until", help="HH:MM까지 한도 대기(계정 선택기 사용). 없으면 기본 계정으로 바로 실행")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-commit", action="store_true")
    args = ap.parse_args()

    st = load_state()
    log = usage_log.UsageLog()
    st.setdefault("attempts", {})
    skip = set(st["processed"]) | {i for i, n in st["attempts"].items() if n >= 3}  # 3밤 못 고친 것은 사람 몫
    cands = pick_candidates(log, skip, args.max_cases, time.time() - args.since_hours * 3600)
    print(f"후보 {len(cands)}개 (이미 처리 {len(st['processed'])}, 남은 실패 {len(st['unresolved'])})")
    if args.dry_run:
        for c in cands:
            print(f"- {c['id']} {c['signals']} {c['input'][:50]!r} → {c.get('followups')}")
        return
    if not cands:
        print(write_report(0, len(st["unresolved"])))
        return

    env: dict[str, str] | None = None
    if args.until:
        h, m = map(int, args.until.split(":"))
        target = dt.datetime.now().replace(hour=h, minute=m, second=0, microsecond=0)
        if target <= dt.datetime.now():
            target += dt.timedelta(days=1)
        env = pick_account(target.timestamp())
        if env is None:
            print(write_report(0, len(st["unresolved"]) + len(cands), " (한도 대기 끝, 다음 밤에 다시)"))
            return

    tasks = er.load_tasks()
    base = {r["id"]: r for r in (er.run_task(t) for t in tasks)}
    baseline_pass = {i for i, r in base.items() if r["passed"]}
    print(f"기준선 {len(baseline_pass)}/{len(tasks)} 통과")
    fixed = 0
    for c in cands:
        print(f"[{c['id']}] {c['signals']} {c['input'][:60]!r}")
        outcome = process(c, env, baseline_pass, er.load_tasks())
        if outcome == "unresolved":
            st["attempts"][c["id"]] = st["attempts"].get(c["id"], 0) + 1
            st["unresolved"][c["id"]] = c["input"][:80]
            continue  # 다음 밤에 다시 시도하도록 processed에 넣지 않는다
        st["processed"].append(c["id"])
        st["unresolved"].pop(c["id"], None)
        fixed += outcome == "fixed"
    save_state(st)
    if fixed and not args.no_commit:
        commit(fixed)
    print(write_report(fixed, len(st["unresolved"])))


if __name__ == "__main__":
    main()
