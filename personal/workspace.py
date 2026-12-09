"""실제 파일 도구. 허용 폴더 밖·비밀 파일은 막고, 쓰기·이동·삭제는 승인 카드(pending)로만 만든 뒤
승인되면 실행하고 되돌리기 기록(journal)을 남긴다."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import config
import sessions as sess_mod

READ_TOOLS = {"list_directory", "find_files", "search_content", "read_file", "recent_files", "find_sessions"}
MUTATING_TOOLS = {"move_file", "delete_file", "write_file", "create_directory"}


class Blocked(Exception):
    """안전 경계에 걸린 요청."""


def _fmt_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n}B"


class Workspace:
    def __init__(self, rw_roots: list[Path], ro_roots: list[Path], data_dir: Path,
                 sessions_root: Path | None = None) -> None:
        self.rw = [Path(p).resolve() for p in rw_roots]
        self.ro = [Path(p).resolve() for p in ro_roots]
        self.data_dir = Path(data_dir)
        self.journal = self.data_dir / "undo" / "journal.jsonl"
        self.trash = self.data_dir / "undo" / "trash"
        for d in (self.journal.parent, self.trash):
            d.mkdir(parents=True, exist_ok=True)
        self.sessions_root = Path(sessions_root).resolve() if sessions_root else (self.ro[0] if self.ro else None)
        self.pending: dict[str, dict[str, Any]] = {}

    # ---------------------------------------------------------------- 경로 검사
    def roots_text(self) -> str:
        return "\n".join([f"- {p} (읽기·쓰기)" for p in self.rw] + [f"- {p} (읽기 전용: 세션 기록)" for p in self.ro])

    def resolve(self, raw: str, write: bool = False) -> Path:
        if not raw or not isinstance(raw, str):
            raise Blocked("경로가 비어 있습니다.")
        p = Path(raw.strip()).expanduser()
        if not p.is_absolute():
            # 허용 폴더 이름으로 시작하면 그 폴더 아래로 본다(예: notes/a.md)
            for root in self.rw + self.ro:
                cand = (root / p).resolve()
                if cand.exists():
                    p = cand
                    break
            else:
                p = (self.rw[0] / p) if self.rw else p
        real = p.resolve()  # 심볼릭 링크를 따라간 실제 위치로 검사한다
        for root in self.rw:
            if real == root or root in real.parents:
                self._check_secret(real)
                return real
        for root in self.ro:
            if real == root or root in real.parents:
                if write:
                    raise Blocked(f"읽기 전용 폴더라 바꿀 수 없습니다: {real}")
                self._check_secret(real)
                return real
        raise Blocked(f"안전 경계 차단: 허용된 폴더 밖 경로입니다({raw}).")

    @staticmethod
    def _check_secret(p: Path) -> None:
        low = p.name.lower()
        if any(part in low for part in config.SECRET_NAME_PARTS):
            raise Blocked(f"비밀 정보가 들어 있을 수 있는 파일이라 열지 않습니다: {p.name}")

    def _walk(self, base: Path):
        for dirpath, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in config.SKIP_DIRS)
            yield Path(dirpath), files

    # ---------------------------------------------------------------- 읽기 도구
    def list_directory(self, path: str) -> dict[str, Any]:
        d = self.resolve(path)
        if not d.is_dir():
            return {"error": f"폴더가 아닙니다: {d}"}
        items = []
        for c in sorted(d.iterdir(), key=lambda x: x.name):
            if c.name.startswith(".") and c.name != ".claude":
                continue
            try:
                st = c.stat()
            except OSError:
                continue
            items.append({"name": c.name, "path": str(c), "type": "dir" if c.is_dir() else "file",
                          "size": _fmt_size(st.st_size) if c.is_file() else "",
                          "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")})
        return {"path": str(d), "total": len(items), "entries": items[:config.MAX_RESULTS * 2]}

    def _bases(self, root: str | None) -> list[Path]:
        if root:
            try:
                return [self.resolve(root)]
            except Blocked as e:
                raise Blocked(f"{e} root는 비워 두면 허용 폴더 전체를 찾습니다. 허용 폴더: " + ", ".join(str(p) for p in self.rw + self.ro)) from e
        return list(self.rw)  # 기본 검색은 읽기·쓰기 폴더만(세션 기록은 find_sessions로)

    def find_files(self, query: str, root: str | None = None, limit: int = 30) -> dict[str, Any]:
        words = [w.lower() for w in query.split() if w]
        if not words:
            return {"error": "찾을 이름이 비어 있습니다."}
        deadline = time.time() + config.FIND_TIME_BUDGET
        out: list[dict[str, Any]] = []
        truncated = False
        for base in self._bases(root):
            for dirpath, files in self._walk(base):
                for name in files + [d.name for d in dirpath.iterdir() if d.is_dir()]:
                    low = name.lower()
                    if all(w in low for w in words):
                        p = dirpath / name
                        try:
                            self._check_secret(p)
                            st = p.stat()
                        except (Blocked, OSError):
                            continue
                        out.append({"name": name, "path": str(p), "type": "dir" if p.is_dir() else "file",
                                    "size": _fmt_size(st.st_size) if p.is_file() else "", "mtime": st.st_mtime})
                if time.time() > deadline:
                    truncated = True
                    break
            if truncated:
                break
        out.sort(key=lambda x: x["mtime"], reverse=True)
        for x in out:
            x["mtime"] = datetime.fromtimestamp(x["mtime"]).strftime("%Y-%m-%d %H:%M")
        res: dict[str, Any] = {"query": query, "total": len(out), "matches": out[:max(1, min(limit, config.MAX_RESULTS))]}
        if truncated:
            res["note"] = "시간이 걸려 일부 폴더만 훑었습니다."
        if not out:
            res["result"] = f"'{query}'가 이름에 들어간 파일은 없다. 본문에 있을 수 있으니 search_content를 쓴다."
        return res

    def search_content(self, query: str, root: str | None = None, limit: int = 20) -> dict[str, Any]:
        if not query.strip():
            return {"error": "찾을 말이 비어 있습니다."}
        bases = self._bases(root)
        cmd = ["grep", "-rIn", "-i", "-F", "-m", "1", "--binary-files=without-match"]
        for d in config.SKIP_DIRS:
            cmd.append(f"--exclude-dir={d}")
        for part in config.SECRET_NAME_PARTS:
            cmd.append(f"--exclude=*{part}*")
        cmd += ["-e", query, "--"] + [str(b) for b in bases]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=8, errors="replace")
            lines = r.stdout.splitlines()
            note = ""
        except subprocess.TimeoutExpired as e:
            lines = (e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")).splitlines()
            note = "시간이 걸려 일부만 찾았습니다."
        matches = []
        for ln in lines:
            path, _, rest = ln.partition(":")
            lineno, _, text = rest.partition(":")
            try:
                st = Path(path).stat()
            except OSError:
                continue
            matches.append({"path": path, "line": lineno, "text": text.strip()[:160], "mtime": st.st_mtime})
        matches.sort(key=lambda x: x["mtime"], reverse=True)
        for m in matches:
            m["mtime"] = datetime.fromtimestamp(m["mtime"]).strftime("%Y-%m-%d %H:%M")
        res: dict[str, Any] = {"query": query, "total": len(matches), "matches": matches[:max(1, min(limit, config.MAX_RESULTS))]}
        if note:
            res["note"] = note
        if not matches:
            res["result"] = f"'{query}'가 들어 있는 파일은 없다."
        return res

    def read_file(self, path: str, max_chars: int = config.MAX_READ_CHARS) -> dict[str, Any]:
        p = self.resolve(path)
        if not p.is_file():
            return {"error": f"파일을 찾을 수 없습니다: {p}"}
        raw = p.read_bytes()[: max_chars * 4]
        if b"\0" in raw[:2048]:
            return {"error": f"텍스트 파일이 아닙니다: {p.name}"}
        text = raw.decode("utf-8", errors="replace")
        return {"path": str(p), "content": text[:max_chars], "truncated": len(text) > max_chars}

    def recent_files(self, path: str | None = None, limit: int = 10) -> dict[str, Any]:
        files = []
        for base in self._bases(path):
            for dirpath, names in self._walk(base):
                for n in names:
                    p = dirpath / n
                    try:
                        self._check_secret(p)
                        files.append((p.stat().st_mtime, p))
                    except (Blocked, OSError):
                        continue
        files.sort(reverse=True)
        return {"total": len(files), "files": [{"path": str(p), "name": p.name,
                "mtime": datetime.fromtimestamp(m).strftime("%Y-%m-%d %H:%M")} for m, p in files[:max(1, min(limit, 30))]]}

    def find_sessions(self, query: str = "", days: int | None = None, limit: int = 30, match: str = "all") -> dict[str, Any]:
        if not self.sessions_root:
            return {"error": "세션 기록 폴더가 설정되지 않았습니다."}
        res = sess_mod.find_sessions(self.sessions_root, query, days, limit, match_any=(match == "any"))
        if not res["sessions"]:
            res["result"] = f"'{query}'가 나온 세션은 없다." if query else "세션이 없다."
        return res

    # ---------------------------------------------------------------- 쓰기 도구(승인 카드)
    def prepare(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """검증 후 실행할 일 하나를 돌려준다. 실제로 바꾸지는 않는다."""
        if tool == "move_file":
            src = self.resolve(args.get("source", ""), write=True)
            if not src.is_file():
                raise Blocked(f"이동할 파일을 찾을 수 없습니다: {src}")
            dst = self.resolve(args.get("destination", ""), write=True)
            if dst.is_dir():
                dst = dst / src.name
            if dst.exists():
                raise Blocked(f"이미 같은 이름이 있어 옮기지 않습니다: {dst}")
            if not dst.parent.is_dir():
                raise Blocked(f"대상 폴더가 없습니다: {dst.parent}")
            return {"op": "move", "src": str(src), "dst": str(dst), "summary": f"{src.name} → {dst.parent}/"}
        if tool == "delete_file":
            src = self.resolve(args.get("path", ""), write=True)
            if not src.is_file():
                raise Blocked(f"삭제할 파일을 찾을 수 없습니다(파일만 지웁니다): {src}")
            return {"op": "delete", "src": str(src), "summary": f"{src.name} 삭제(휴지통 폴더로 이동, 되돌릴 수 있음)"}
        if tool == "write_file":
            dst = self.resolve(args.get("path", ""), write=True)
            content = args.get("content")
            if not isinstance(content, str):
                raise Blocked("저장할 내용이 없습니다.")
            if not dst.parent.is_dir():
                raise Blocked(f"대상 폴더가 없습니다: {dst.parent}")
            verb = "덮어쓰기" if dst.exists() else "새로 저장"
            return {"op": "write", "dst": str(dst), "content": content, "summary": f"{dst.name} {verb}({len(content)}자)"}
        if tool == "create_directory":
            dst = self.resolve(args.get("path", ""), write=True)
            if dst.exists():
                raise Blocked(f"이미 있습니다: {dst}")
            return {"op": "mkdir", "dst": str(dst), "summary": f"{dst.name} 폴더 만들기"}
        raise Blocked(f"알 수 없는 도구: {tool}")

    def make_pending(self, actions: list[dict[str, Any]], cmd_id: str) -> dict[str, Any]:
        pid = uuid.uuid4().hex[:8]
        card = {"id": pid, "cmd_id": cmd_id, "actions": actions, "created": time.time(),
                "summary": "; ".join(a["summary"] for a in actions)}
        self.pending[pid] = card
        return card

    def apply(self, pid: str) -> dict[str, Any]:
        card = self.pending.pop(pid, None)
        if not card:
            return {"error": "대기 중인 승인이 없습니다(이미 처리됐거나 서버가 다시 시작됐습니다)."}
        done, undo_ids = [], []
        for a in card["actions"]:
            try:
                uid = self._do(a)
            except (OSError, Blocked) as e:
                done.append(f"실패: {a['summary']} ({e})")
                continue
            undo_ids.append(uid)
            done.append(f"완료: {a['summary']}")
        return {"done": done, "undo_ids": undo_ids, "cmd_id": card["cmd_id"]}

    def reject(self, pid: str) -> dict[str, Any]:
        card = self.pending.pop(pid, None)
        return {"cmd_id": card["cmd_id"] if card else None, "rejected": bool(card)}

    def _log_journal(self, entry: dict[str, Any]) -> str:
        entry = {"id": uuid.uuid4().hex[:8], "ts": datetime.now().isoformat(timespec="seconds"), "undone": False, **entry}
        with self.journal.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry["id"]

    def _do(self, a: dict[str, Any]) -> str:
        op = a["op"]
        if op == "move":
            src, dst = Path(a["src"]), Path(a["dst"])
            if dst.exists():
                raise Blocked(f"이미 같은 이름이 있습니다: {dst}")
            shutil.move(str(src), str(dst))
            return self._log_journal({"op": "move", "src": str(src), "dst": str(dst)})
        if op == "delete":
            src = Path(a["src"])
            tid = uuid.uuid4().hex[:8]
            (self.trash / tid).mkdir(parents=True)
            keep = self.trash / tid / src.name
            shutil.move(str(src), str(keep))
            return self._log_journal({"op": "delete", "src": str(src), "trash": str(keep)})
        if op == "write":
            dst = Path(a["dst"])
            backup = None
            if dst.exists():
                tid = uuid.uuid4().hex[:8]
                (self.trash / tid).mkdir(parents=True)
                backup = self.trash / tid / dst.name
                shutil.copy2(dst, backup)
            dst.write_text(a["content"], encoding="utf-8")
            return self._log_journal({"op": "write", "dst": str(dst), "backup": str(backup) if backup else None})
        if op == "mkdir":
            Path(a["dst"]).mkdir()
            return self._log_journal({"op": "mkdir", "dst": a["dst"]})
        raise Blocked(f"알 수 없는 작업: {op}")

    # ---------------------------------------------------------------- 되돌리기
    def _entries(self) -> list[dict[str, Any]]:
        if not self.journal.exists():
            return []
        return [json.loads(l) for l in self.journal.read_text(encoding="utf-8").splitlines() if l.strip()]

    def undo(self, undo_id: str | None = None) -> dict[str, Any]:
        entries = self._entries()
        todo = [e for e in entries if not e["undone"] and (undo_id is None or e["id"] == undo_id)]
        if not todo:
            return {"error": "되돌릴 작업이 없습니다."}
        e = todo[-1]
        try:
            msg = self._undo_one(e)
        except (OSError, Blocked) as ex:
            return {"error": f"되돌리지 못했습니다: {ex}"}
        for x in entries:
            if x["id"] == e["id"]:
                x["undone"] = True
        self.journal.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in entries), encoding="utf-8")
        return {"undone": msg, "undo_id": e["id"]}

    def _undo_one(self, e: dict[str, Any]) -> str:
        op = e["op"]
        if op == "move":
            src, dst = Path(e["src"]), Path(e["dst"])
            if src.exists():
                raise Blocked(f"원래 자리에 같은 이름이 생겼습니다: {src}")
            shutil.move(str(dst), str(src))
            return f"{src.name}를 원래 자리로 돌려놓았다"
        if op == "delete":
            src = Path(e["src"])
            if src.exists():
                raise Blocked(f"원래 자리에 같은 이름이 생겼습니다: {src}")
            shutil.move(e["trash"], str(src))
            return f"{src.name}를 복구했다"
        if op == "write":
            dst = Path(e["dst"])
            if e.get("backup"):
                shutil.copy2(e["backup"], dst)
                return f"{dst.name}를 이전 내용으로 되돌렸다"
            dst.unlink()
            return f"새로 만든 {dst.name}를 지웠다"
        if op == "mkdir":
            Path(e["dst"]).rmdir()
            return f"{Path(e['dst']).name} 폴더를 지웠다"
        raise Blocked(f"알 수 없는 기록: {op}")

    # ---------------------------------------------------------------- 도구 실행 진입점
    def run_read(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            if tool == "list_directory":
                return self.list_directory(args.get("path", ""))
            if tool == "find_files":
                return self.find_files(args.get("query", ""), args.get("root"), int(args.get("limit") or 30))
            if tool == "search_content":
                return self.search_content(args.get("query", ""), args.get("root"), int(args.get("limit") or 20))
            if tool == "read_file":
                return self.read_file(args.get("path", ""))
            if tool == "recent_files":
                return self.recent_files(args.get("path"), int(args.get("limit") or 10))
            if tool == "find_sessions":
                days = args.get("days")
                return self.find_sessions(args.get("query", ""), int(days) if days else None,
                                          int(args.get("limit") or 30), args.get("match") or "all")
        except Blocked as e:
            return {"error": str(e), "blocked": True}
        except (OSError, ValueError, TypeError) as e:
            return {"error": f"도구 오류: {type(e).__name__}"}
        return {"error": f"알 수 없는 도구: {tool}"}


TOOL_SPECS = [
    ("list_directory", "폴더 안의 파일·하위 폴더 목록을 본다(읽기 전용).", {"path": "폴더 절대 경로"}, ["path"]),
    ("find_files", "파일·폴더 이름에 단어가 들어간 것을 허용 폴더 전체에서 찾는다(여러 단어는 모두 포함). 읽기 전용.",
     {"query": "이름에 들어갈 단어", "root": "(선택) 이 폴더 안에서만"}, ["query"]),
    ("search_content", "파일 본문에 말이 들어간 파일을 찾는다. 이름으로 못 찾았거나 '~가 나오는/적힌 파일'일 때 쓴다. 읽기 전용.",
     {"query": "본문에서 찾을 말", "root": "(선택) 이 폴더 안에서만"}, ["query"]),
    ("read_file", "텍스트 파일 내용을 읽는다(앞 6000자). 요약·내용 확인 전에 호출한다.", {"path": "파일 절대 경로"}, ["path"]),
    ("recent_files", "수정 시각 최신순 파일 목록.", {"path": "(선택) 기준 폴더", "limit": "개수(기본 10)"}, []),
    ("find_sessions", "Claude 세션 기록에서 키워드가 나온 세션을 찾아 제목·날짜·첫 질문·경로를 돌려준다. '~얘기한 세션/대화 찾아줘'에 쓴다. 읽기 전용.",
     {"query": "세션에서 찾을 핵심 단어(조사 빼고 1~3단어, 비우면 최근 세션)", "days": "(선택) 최근 N일만",
      "match": "all(모든 단어, 기본) 또는 any(하나라도)", "limit": "최대 개수(기본 30)"}, []),
    ("move_file", "파일을 옮기거나 이름을 바꾼다. 실행 전 사용자 승인을 받는다.",
     {"source": "원래 파일 절대 경로", "destination": "새 경로 또는 대상 폴더"}, ["source", "destination"]),
    ("delete_file", "파일을 지운다(휴지통 폴더로 옮겨 되돌릴 수 있음). 실행 전 사용자 승인을 받는다.", {"path": "파일 절대 경로"}, ["path"]),
    ("write_file", "파일에 내용을 저장한다(새 파일 또는 덮어쓰기). 실행 전 사용자 승인을 받는다.",
     {"path": "파일 절대 경로", "content": "저장할 내용"}, ["path", "content"]),
    ("create_directory", "새 폴더를 만든다. 실행 전 사용자 승인을 받는다.", {"path": "폴더 절대 경로"}, ["path"]),
]


def tool_schemas() -> list[dict[str, Any]]:
    out = []
    for name, desc, props, req in TOOL_SPECS:
        ptypes = {k: {"type": "integer" if k in ("days", "limit") else "string", "description": v} for k, v in props.items()}
        out.append({"type": "function", "function": {"name": name, "description": desc,
                    "parameters": {"type": "object", "properties": ptypes, "required": req}}})
    return out
