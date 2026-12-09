#!/usr/bin/env python3
"""데모 직전 1분 점검: python3 web-demo/preflight.py [--qr http://IP:8790/] [--no-examples]

확인하는 것
1. 서비스·내부 서버(127.0.0.1:PORT) 응답
2. 공개 주소(터널, data/public_url.txt) 응답과 첫 화면
3. QR 주소(IP)가 지금 공개 주소로 넘기는지
4. 예시 버튼 4개를 공개 주소의 /api/chat/stream(관객 화면과 같은 경로)으로 보내 답·승인 칩이 오는지, 승인 칩은 [승인]→[되돌리기]로 폴더가 원상복구되는지,
   첫 이벤트·끝 시간과 5초 넘으면 경고(명령 4번을 쓴다)
5. 남은 하루 한도
6. 서버 로그 크기·남은 디스크·최근 5분 서버 재시작 횟수(10번 이상 = 3초 재시작 반복, 배포 몇 번은 괜찮음)
7. 최근 10분 server.log의 관객이 본 오류(turn-error·Traceback·5xx, HEAD 501 제외)와 AI 재시도·폴백 줄 수
   (지금 서버 프로세스가 뜬 뒤 줄만 실패로 센다. 배포 전 옛 오류는 개수만 보여 줌)
8. AI가 모두 끊겼을 때 쓰는 녹화 답의 유사 매칭 회귀 표(네트워크 없이, --replay-only로 이것만)
끝에 '모두 통과' 또는 실패 항목과 고치는 법을 한 줄씩 보여 준다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import shutil
import time
from datetime import datetime, timedelta
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
PORT = int(os.environ.get("PORT", "8790"))
DEFAULT_QR = os.environ.get("DEMO_QR_URL", "http://188.245.215.42:8790/")

# index.html 예시 버튼과 같은 문장(앞 두 개는 바로 답, 뒤 두 개는 승인 칩)
EXAMPLES = [
    ("12월 회의록 요약", False),
    ("과제 최신본 찾기", False),
    ("종류별로 정리", True),
    ("안 쓴 파일 삭제", True),
]

FIXES = {
    "service": "systemctl --user restart symbio-demo  (30초 뒤 이 점검을 다시 돌린다)",
    "local": "systemctl --user restart symbio-demo",
    "tunnel": "터널만 새로: pkill -f '^/.*cloudflared tunnel .*--url http://127.0.0.1:8790'  (30초 뒤 다시 점검, QR은 IP라 그대로)",
    "qr": "QR 주소가 서버 IP:8790인지, 방화벽(8790) 열림 확인",
    "example": "data/server.log 끝부분 확인(AI 키·한도), 계속 실패하면 서비스 재시작",
    "loop": "data/server.log 끝 30줄에서 Traceback 확인 → 직전 커밋으로 되돌리고 ./deploy.sh",
    "log": "로그 비우기(서버 무중단): : > data/server.log; : > data/tunnel.log",
    "errors": "data/server.log에서 grep -nE 'turn-error|Traceback| 5[0-9][0-9] -$' 로 원인 확인 → 코드 탓이면 직전 커밋으로 되돌리고 ./deploy.sh",
    "replay": "server.py의 _REPLAY_INTENTS·_REPLAY_NEGATION·_REPLAY_COMPOUND 키워드 표를 위 실패 문장에 맞게 고친 뒤 ./deploy.sh",
    "quota": "한도 늘리기: symbio-demo.service에 DEMO_LIMIT_GLOBAL 등 올리고 재시작",
}

# 관객이 칠 법한 변형 → 기대 녹화 원문 앞 글자(None = 녹화 답을 쓰면 안 됨: 다른 달·부정·복합·질문·잡담)
REPLAY_CASES: list[tuple[str, str | None]] = [
    ("회의록 요약해줘", "12월 회의록"), ("12월 회의록 내용 알려줘", "12월 회의록"), ("회의록 핵심만", "12월 회의록"),
    ("최신 과제 뭐야", "과제 파일"), ("과제 최신본 찾아줘", "과제 파일"), ("마지막 과제 파일 뭐야?", "과제 파일"),
    ("파일 종류별로 정리해줘", "다운로드 폴더"), ("다운로드 폴더 정리해줘", "다운로드 폴더"), ("확장자별로 나눠줘", "다운로드 폴더"),
    ("쓸데없는 파일 지워줘", "중복되거나"), ("중복 파일 삭제해줘", "중복되거나"), ("오래된 파일 치워줘", "중복되거나"),
    ("11월 회의록 요약해줘", None), ("1월 회의록 요약해줘", None), ("회의록 지워줘", None), ("과제 정리해줘", None),
    ("과제 삭제해줘", None), ("파일 삭제해줘", None), ("삭제하지마", None), ("삭제 말고 정리해줘", None),
    ("정리하는 법 알려줘", None), ("어떻게 쓰는 거야?", None), ("되돌려줘", None), ("안녕", None),
    ("회의록 요약하고 과제 최신본도 알려줘", None), ("정리하고 중복 파일 삭제해줘", None),
    ("회의록이랑 과제 최신본 알려줘", None), ("12월 회의록 요약 말고 과제 알려줘", None),
]


def check_replay() -> None:
    """server.py의 녹화 매칭을 표와 맞춰 본다. 표의 기대 원문이 replay.json에 실제로 있는지도 본다."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("demo_server", HERE / "server.py")
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)  # type: ignore[union-attr]
    keys = list(json.loads((HERE / "replay.json").read_text(encoding="utf-8")))
    missing = [cmd for cmd, _, _ in srv._REPLAY_INTENTS if cmd not in keys]
    ok(not missing, f"녹화 원문 {len(keys)}개 · 매칭 대상이 녹화에 없음 {missing or '0'}", "replay")
    wrong = []
    for text, want in REPLAY_CASES:
        got = srv._replay_intent(text)
        if (got is None) != (want is None) or (want and not got.startswith(want)):
            wrong.append(f"'{text}' → {got or '없음'} (기대 {want or '없음'})")
    ok(not wrong, f"관객 변형 {len(REPLAY_CASES)}개 중 기대와 다름 {len(wrong)}개"
       + "".join(f"\n     {w}" for w in wrong), "replay")


results: list[tuple[bool, str, str]] = []  # (통과, 항목, 고치는 법 키)


def ok(passed: bool, label: str, fix: str = "") -> bool:
    results.append((passed, label, fix))
    print(("  ✅ " if passed else "  ❌ ") + label, flush=True)
    return passed


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # noqa: D401
        return None


def fetch(url: str, *, data: dict | None = None, sid: str = "", timeout: float = 15, follow: bool = True):
    headers = {"User-Agent": "symbio-preflight"}
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    if sid:
        headers["X-Session-Id"] = sid
    req = urllib.request.Request(url, data=body, headers=headers)
    opener = urllib.request.build_opener() if follow else urllib.request.build_opener(NoRedirect)
    t0 = time.time()
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read(), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read(), time.time() - t0
    except Exception as e:  # 연결 실패·시간 초과
        return 0, {}, str(e).encode(), time.time() - t0


def fetch_stream(url: str, *, data: dict, sid: str = "", timeout: float = 40):
    """관객 화면과 같은 /api/chat/stream으로 보내고 (코드, 첫 이벤트 초, 끝 초, 마지막 이벤트, 내용)을 돌려준다."""
    headers = {"User-Agent": "symbio-preflight", "Content-Type": "application/json", "Accept": "text/event-stream"}
    if sid:
        headers["X-Session-Id"] = sid
    req = urllib.request.Request(url, data=json.dumps(data).encode(), headers=headers)
    t0 = time.time()
    first = None
    ev, last = "", ("", {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if "text/event-stream" not in (r.headers.get("Content-Type") or ""):
                body = r.read()
                return r.status, None, time.time() - t0, "", {"error": body[:120].decode("utf-8", "ignore")}
            for raw in r:
                line = raw.decode("utf-8", "ignore").rstrip("\r\n")
                if first is None and line:
                    first = time.time() - t0
                if line.startswith("event:"):
                    ev = line[6:].strip()
                elif line.startswith("data:"):
                    try:
                        last = (ev, json.loads(line[5:].strip()))
                    except Exception:
                        last = (ev, {"error": line[5:65]})
                    if ev in ("done", "error"):
                        break
            return r.status, first, time.time() - t0, last[0], last[1]
    except urllib.error.HTTPError as e:
        try:
            res = json.loads(e.read())
        except Exception:
            res = {"error": f"HTTP {e.code}"}
        return e.code, first, time.time() - t0, "", res
    except Exception as e:  # 연결 실패·시간 초과
        return 0, first, time.time() - t0, "", {"error": str(e)[:120]}


SLOW_SEC = 5.0  # 관객이 기다림을 느끼는 경계


def tree_of(raw: bytes) -> list | None:
    """/api/state·approve·undo 응답의 파일 트리(비교용)."""
    try:
        files = json.loads(raw).get("files")
        # highlighted는 방금 바뀐/복원된 파일 강조 표시라 비교에서 뺀다
        return [{k: v for k, v in f.items() if k != "highlighted"} for f in files]
    except Exception:
        return None


def approve_then_undo(base: str, sid: str, before: list | None) -> tuple[bool, str]:
    """승인 칩의 [승인] → [되돌리기]를 눌러 폴더가 바뀌었다가 명령 전 그대로 돌아오는지 본다."""
    code, _, raw, dt1 = fetch(base + "/api/approve", data={"decision": "approve"}, sid=sid)
    try:
        a = json.loads(raw)
    except Exception:
        a = {}
    if code != 200 or not a.get("ok") or not a.get("can_undo"):
        return False, f"  └ 승인 버튼: {code} · {a.get('error') or raw[:60]!r}"
    if tree_of(raw) == before:
        return False, "  └ 승인 버튼: ok인데 폴더가 그대로"
    code, _, raw, dt2 = fetch(base + "/api/undo", data={}, sid=sid)
    try:
        u = json.loads(raw)
    except Exception:
        u = {}
    if code != 200 or not u.get("ok"):
        return False, f"  └ 되돌리기 버튼: {code} · {u.get('error') or raw[:60]!r}"
    if before is not None and tree_of(raw) != before:
        return False, "  └ 되돌리기 뒤 폴더가 명령 전과 다름"
    return True, f"  └ 승인 {dt1:.1f}초 → 되돌리기 {dt2:.1f}초, 폴더 원상복구"


AUDIENCE_CMDS = 600  # 관객 60~100명 × 5~10번의 중간값: 남은 명령이 이보다 적으면 실패로 알린다


def is_test_ip(ip: str) -> bool:
    """서버 자신·로컬·부하 시험(10.9.9.x)에서 온 사용분인지."""
    return ip in ("127.0.0.1", "::1") or ip.startswith("10.9.9.") or ip in own_ips()


def own_ips() -> set[str]:
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=2).stdout
        return set(out.split())
    except Exception:
        return set()


def server_limits() -> dict[str, int]:
    """서버 코드의 기본값을 읽고, 실행 중인 서버 프로세스 환경변수가 있으면 그걸 쓴다."""
    src = (HERE / "server.py").read_text(encoding="utf-8")
    names = {"DEMO_LIMIT_GLOBAL": 0, "DEMO_LIMIT_LLM": 0, "DEMO_LIMIT_PER_SESSION": 0}
    for k in names:
        m = re.search(rf'"{k}",\s*"(\d+)"', src)
        names[k] = int(m.group(1)) if m else 0
    try:
        pids = subprocess.run(["pgrep", "-f", f"^python3 server\\.py .*--port {PORT}"], capture_output=True, text=True).stdout.split()
        for pid in pids:
            env = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
            for item in env:
                k, _, v = item.decode(errors="ignore").partition("=")
                if k in names and v.isdigit():
                    names[k] = int(v)
    except Exception:
        pass
    return names


EXIT_RE = re.compile(r"^\[(\w{3} \w{3} +\d+ \d+:\d+:\d+(?: [AP]M)?) \w+ (\d{4})\] server exited")


def recent_server_exits(log: Path, minutes: int = 5) -> int:
    """run-public.sh가 남긴 'server exited' 줄 중 최근 minutes분 안의 수(배포 1번 = 1)."""
    if not log.exists():
        return 0
    since = datetime.now() - timedelta(minutes=minutes)
    n = 0
    with log.open("rb") as f:
        f.seek(max(0, log.stat().st_size - 200_000))  # 끝부분만 읽는다
        for raw in f.read().decode("utf-8", "ignore").splitlines():
            m = EXIT_RE.match(raw)
            if not m:
                continue
            for fmt in ("%a %b %d %I:%M:%S %p %Y", "%a %b %d %H:%M:%S %Y"):
                try:
                    t = datetime.strptime(f"{' '.join(m.group(1).split())} {m.group(2)}", fmt)
                except ValueError:
                    continue
                n += t >= since
                break
    return n


TIME_RE = re.compile(r"^\[(\d{2}):(\d{2}):(\d{2})\] ")
STATUS_RE = re.compile(r'"(\w+) [^"]*" (\d{3}) ')


def recent_errors(log: Path, minutes: int = 10, now: datetime | None = None,
                  started: datetime | None = None) -> dict:
    """최근 minutes분 로그에서 관객이 본 오류와 AI 재시도 줄을 센다.

    요청 줄은 [HH:MM:SS]만 있고 [turn-error]·Traceback 줄은 시각이 없어 바로 앞 요청 줄의 시각을 쓴다.
    HEAD 501(링크 미리보기)·404(엉뚱한 주소)는 관객 화면과 무관해 뺀다.
    started(지금 서버 프로세스 시작 시각)를 주면 그 전 줄은 실패로 세지 않고 old(옛 프로세스 오류 수)에만 더한다.
    배포 직후 이미 고친 옛 Traceback이 거짓 실패로 남지 않게 하려는 것.
    """
    out = {"user": 0, "exc": 0, "http5": 0, "retry": 0, "last": "", "old": 0}
    if not log.exists():
        return out
    now = now or datetime.now()
    since = now - timedelta(minutes=minutes)
    last_t: datetime | None = None
    with log.open("rb") as f:
        f.seek(max(0, log.stat().st_size - 300_000))
        lines = f.read().decode("utf-8", "ignore").splitlines()
    for raw in lines:
        m = TIME_RE.match(raw)
        if m:
            t = now.replace(hour=int(m[1]), minute=int(m[2]), second=int(m[3]), microsecond=0)
            if t > now + timedelta(minutes=1):  # 자정을 넘긴 어제 줄
                t -= timedelta(days=1)
            last_t = t
        if last_t is None or last_t < since:
            continue
        if started is not None and last_t < started:
            if raw.startswith(("[turn-error]", "[replay]", "Traceback")) or (
                    m and (s := STATUS_RE.search(raw)) and s[2].startswith("5") and s[1] != "HEAD"):
                out["old"] += 1
            continue
        if raw.startswith("[turn-error]") or raw.startswith("[replay]"):  # replay = AI 전체 장애로 녹화 답을 씀
            out["user"] += 1
        elif raw.startswith("Traceback"):
            out["exc"] += 1
        elif raw.startswith("[llm]") or raw.startswith("[fallback]"):
            out["retry"] += 1
            continue
        elif m and (s := STATUS_RE.search(raw)) and s[2].startswith("5") and s[1] != "HEAD":
            out["http5"] += 1
        else:
            continue
        out["last"] = raw[:120]
    return out


def server_age() -> int:
    """지금 서버 프로세스가 뜬 지 몇 초인지(-1 = 없음)."""
    pid = subprocess.run(["pgrep", "-f", f"^python3 server\\.py .*--port {PORT}( |$)"], capture_output=True, text=True).stdout.split()
    if not pid:
        return -1
    out = subprocess.run(["ps", "-o", "etimes=", "-p", pid[0]], capture_output=True, text=True).stdout.strip()
    return int(out) if out.isdigit() else -1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--qr", default=DEFAULT_QR, help="포스터 QR이 가리키는 주소")
    ap.add_argument("--no-examples", action="store_true", help="예시 명령을 보내지 않는다(한도 아끼기)")
    ap.add_argument("--replay-only", action="store_true", help="녹화 답 매칭 회귀 표만 본다(네트워크 없음)")
    args = ap.parse_args()
    t_start = time.time()
    warns: list[str] = []
    if args.replay_only:
        print("8) 비상 녹화 답 매칭")
        check_replay()
        bad = [r for r in results if not r[0]]
        print(f"\n{'모두 통과' if not bad else f'실패 {len(bad)}개'} ({len(results)}개)")
        return 1 if bad else 0

    print("1) 서버")
    st = subprocess.run(["systemctl", "--user", "is-active", "symbio-demo"], capture_output=True, text=True).stdout.strip()
    ok(st == "active", f"서비스 상태: {st or '알 수 없음'}", "service")
    code, _, body, dt = fetch(f"http://127.0.0.1:{PORT}/api/health", timeout=5)
    ok(code == 200, f"내부 서버 health {code} ({dt:.1f}초)", "local")

    print("2) 공개 주소(터널)")
    pub_file = DATA / "public_url.txt"
    pub = pub_file.read_text(encoding="utf-8").strip() if pub_file.exists() else ""
    if not ok(pub.startswith("https://"), f"공개 주소: {pub or '없음(터널 준비 중)'}", "tunnel"):
        pub = ""
    if pub:
        code, _, body, dt = fetch(pub + "/api/health")
        ok(code == 200, f"공개 주소 health {code} ({dt:.1f}초)", "tunnel")
        code, _, body, dt = fetch(pub + "/")
        page = body.decode("utf-8", "ignore")
        ok(code == 200 and "quick-pill" in page and "__SYMBIO_" not in page, f"첫 화면 {code}, 예시 버튼 {page.count('class=\"quick-pill\"')}개 ({dt:.1f}초)", "tunnel")
        og = f'content="{pub.rstrip("/")}/og.png"'
        code, hdr, body, dt = fetch(pub + "/og.png")
        ok(og in page and code == 200 and body[:8] == b"\x89PNG\r\n\x1a\n", f"링크 미리보기 그림 {code} {len(body)//1024}KB, og:image 절대 주소 {'맞음' if og in page else '틀림'}", "tunnel")

    print("3) QR 주소")
    code, hdr, _, dt = fetch(args.qr, follow=False, timeout=8)
    loc = (hdr.get("Location") or hdr.get("location") or "").rstrip("/")
    if pub:
        ok(code == 302 and loc == pub.rstrip("/"), f"{args.qr} → {code} {loc or '(넘김 없음)'}", "qr")
    else:
        # 터널이 없으면 IP 주소가 직접 화면을 준다(음성 입력만 안 됨)
        ok(code == 200, f"{args.qr} → {code} (터널 없음: IP로 직접 화면)", "qr")

    base = pub or args.qr.rstrip("/")
    if args.no_examples:
        print("4) 예시 명령: 건너뜀")
    else:
        print("4) 예시 명령 4개 (공개 주소로 관객 화면과 같은 스트림 경로로 실제 전송)")
        html = fetch(base + "/")[2].decode("utf-8", "ignore")
        prompts = dict((lbl, p) for p, lbl in re.findall(r'data-prompt="([^"]+)">.*?</svg>([^<]+)</button>', html))
        sid = f"preflight-{int(time.time())}"
        for label, needs_approval in EXAMPLES:
            prompt = prompts.get(label)
            if not prompt:
                ok(False, f"{label}: 화면에서 예시 버튼을 못 찾음", "example")
                continue
            time.sleep(1.1)  # 세션 연타 방지(1초)에 걸리지 않게
            before = tree_of(fetch(base + "/api/state", sid=sid)[2])
            code, first, dt, ev, res = fetch_stream(base + "/api/chat/stream", data={"message": prompt}, sid=sid)
            reply = (res.get("reply") or "").replace("\n", " ")
            pending = bool(res.get("pending"))
            good = code == 200 and ev == "done" and reply and not res.get("error") and (pending == needs_approval)
            extra = " +승인 칩" if pending else ""
            short = reply[:30] + ("…" if len(reply) > 30 else "")
            slow = good and ((first or 0) > SLOW_SEC or dt > SLOW_SEC)
            timing = f"첫 이벤트 {first:.1f}초·끝 {dt:.1f}초" if first is not None else f"{dt:.1f}초"
            ok(bool(good), f"{label}: {code} {timing}{extra}{' ⚠느림' if slow else ''} · {short or res.get('error') or ev or '이벤트 없음'}", "example")
            if slow:
                warns.append(f"{label} {SLOW_SEC:g}초 넘음(첫 이벤트 {first or 0:.1f}·끝 {dt:.1f}초)")
            if pending and good:  # 관객이 누르는 승인·되돌리기 버튼도 끝까지 눌러 본다
                ok(*approve_then_undo(base, sid, before), "example")
            if pending:  # 다음 예시가 같은 가상 폴더에서 돌게 승인 대기를 지운다
                fetch(base + "/api/reset", data={}, sid=sid)

    print("5) 남은 하루 한도")
    lim = server_limits()
    try:
        b = json.loads((DATA / "usage.json").read_text(encoding="utf-8"))["usage"]
    except Exception:
        b = {"cmds": 0, "llm": 0, "day": "?"}
    left_cmd = lim["DEMO_LIMIT_GLOBAL"] - b.get("cmds", 0)
    left_llm = lim["DEMO_LIMIT_LLM"] - b.get("llm", 0)
    test_cmds = sum(n for ip, n in b.get("ips", {}).items() if is_test_ip(ip))
    ok(left_cmd >= AUDIENCE_CMDS and left_llm >= AUDIENCE_CMDS * 2,
       f"명령 {b.get('cmds', 0)}/{lim['DEMO_LIMIT_GLOBAL']} (남음 {left_cmd}, 관객 몫 {AUDIENCE_CMDS} 필요) · 그중 점검·시험 {test_cmds} · AI 호출 {b.get('llm', 0)}/{lim['DEMO_LIMIT_LLM']} (남음 {left_llm}) · 1인 {lim['DEMO_LIMIT_PER_SESSION']}번",
       "quota")

    print("6) 서버 안정성·로그")
    exits = recent_server_exits(DATA / "server.log")
    age = server_age()
    ok(age >= 0 and exits < 10, f"서버 프로세스 {'없음' if age < 0 else f'{age}초째'} · 최근 5분 재시작 {exits}번", "loop")
    sizes = {n: (DATA / n).stat().st_size if (DATA / n).exists() else 0 for n in ("server.log", "tunnel.log")}
    free_gb = shutil.disk_usage(DATA).free / 1e9
    ok(max(sizes.values()) < 50e6 and free_gb > 1,
       f"로그 server {sizes['server.log'] / 1e3:.0f}KB · tunnel {sizes['tunnel.log'] / 1e3:.0f}KB · 디스크 남음 {free_gb:.0f}GB", "log")

    print("7) 최근 10분 오류")
    started = datetime.now().replace(microsecond=0) - timedelta(seconds=age) if age >= 0 else None
    e = recent_errors(DATA / "server.log", started=started)
    hard = e["user"] + e["exc"] + e["http5"]
    ok(hard == 0 and e["retry"] < 10,
       f"관객 오류 {e['user']} · 예외 {e['exc']} · 5xx {e['http5']} · AI 재시도·폴백 {e['retry']}"
       + (f" (서버 시작 {started:%H:%M:%S} 뒤만 셈, 그 전 옛 오류 {e['old']}개 제외)" if started and e["old"] else "")
       + (f"\n     마지막: {e['last']}" if e["last"] else ""), "errors")

    print("8) 비상 녹화 답 매칭")
    check_replay()

    fails = [r for r in results if not r[0]]
    print(f"\n점검 {time.time() - t_start:.0f}초 · ", end="")
    if not fails:
        print(f"모두 통과 ({len(results)}개). QR로 들어가면 {pub or args.qr} 화면이 뜹니다.")
        for w in warns:
            print(f"  ⚠ 경고: {w} — 실패는 아니지만 관객이 기다림을 느낄 수 있음(AI 응답 지연 확인)")
        return 0
    print(f"실패 {len(fails)}개")
    for w in warns:
        print(f"  ⚠ 경고: {w}")
    for key in dict.fromkeys(f[2] for f in fails if f[2]):
        print(f"  → {FIXES[key]}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
