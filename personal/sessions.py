"""Claude 세션 기록(~/.claude/projects/*/*.jsonl) 검색. 읽기만 한다."""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

KST = timezone(timedelta(hours=9))
_WRAP_RE = re.compile(r"^\[T3 Code:[^\]]*\]\s*")
_NOISE_PREFIX = ("<system-reminder>", "<command-", "<local-command", "Caveat:", "[Request interrupted")


def _text_of(msg: Any) -> str:
    """user/assistant 메시지에서 사람이 쓴 글만 뽑는다(도구 입출력은 뺀다)."""
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return ""


def _clean(text: str) -> str:
    return _WRAP_RE.sub("", text).strip()


def _fmt(ts: str | None) -> str:
    if not ts:
        return ""
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(KST).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return ts[:16]


def summarize_file(path: Path, terms: list[re.Pattern[str]] | None = None, match_any: bool = False) -> dict[str, Any] | None:
    """세션 하나의 제목·날짜·첫 질문과 검색어가 나온 횟수·첫 대목을 만든다."""
    title = ai_title = ""
    first = ""
    first_ts = last_ts = None
    cwd = ""
    hits = [0] * len(terms or [])
    snippet = ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                t = d.get("type")
                if t == "custom-title":
                    title = d.get("customTitle") or title
                elif t == "ai-title":
                    ai_title = d.get("aiTitle") or ai_title
                if t not in ("user", "assistant") or d.get("isSidechain"):
                    continue
                ts = d.get("timestamp")
                if ts:
                    first_ts = first_ts or ts
                    last_ts = ts
                cwd = cwd or d.get("cwd", "")
                text = _clean(_text_of(d.get("message")))
                if not text or text.startswith(_NOISE_PREFIX):
                    continue
                if t == "user" and not first:
                    first = text
                for i, pat in enumerate(terms or []):
                    m = pat.search(text)
                    if m:
                        hits[i] += len(pat.findall(text))
                        if not snippet:
                            s = max(0, m.start() - 40)
                            snippet = text[s:m.end() + 60].replace("\n", " ")
    except OSError:
        return None
    if terms:
        ok = any(hits) if match_any else all(hits)
        if not ok:
            return None
    return {
        "session_id": path.stem,
        "title": (title or ai_title or first[:40] or path.stem)[:80],
        "started": _fmt(first_ts),
        "last_active": _fmt(last_ts),
        "first_question": first[:160].replace("\n", " "),
        "project": cwd,
        "path": str(path),
        "hits": sum(hits),
        "snippet": snippet,
        "_mtime": path.stat().st_mtime,
    }


def _term_patterns(query: str) -> list[re.Pattern[str]]:
    words = [w for w in re.split(r"[\s,]+", query.strip()) if w]
    return [re.compile(re.escape(w), re.I) for w in words[:6]]


def find_sessions(root: Path, query: str = "", days: int | None = None, limit: int = 30,
                  match_any: bool = False) -> dict[str, Any]:
    """세션을 키워드로 찾는다. query가 비면 최근 세션 목록. 결과는 마지막 활동 최신순."""
    t0 = time.time()
    terms = _term_patterns(query) if query.strip() else []
    cutoff = time.time() - days * 86400 if days else 0
    files = [p for p in root.glob("*/*.jsonl") if p.stat().st_mtime >= cutoff]
    raw_terms = [t.pattern.encode().replace(b"\\", b"") for t in terms]
    out: list[dict[str, Any]] = []
    for p in files:
        if terms:  # 파일 전체에서 먼저 빠르게 걸러 낸 뒤 맞는 것만 해석한다
            try:
                blob = p.read_bytes().lower()
            except OSError:
                continue
            found = [rt.lower() in blob for rt in raw_terms]
            if not (any(found) if match_any else all(found)):
                continue
        s = summarize_file(p, terms, match_any)
        if s:
            out.append(s)
    out.sort(key=lambda s: s["_mtime"], reverse=True)
    total = len(out)
    for s in out:
        s.pop("_mtime", None)
    return {"query": query, "total": total, "sessions": out[:max(1, min(limit, 50))],
            "scanned": len(files), "ms": int((time.time() - t0) * 1000)}
