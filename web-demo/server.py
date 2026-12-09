#!/usr/bin/env python3
"""Symbio 웹 체험판 서버 (표준 라이브러리 전용, 학교 Qwen 3.8 API 연동).

실행:
  python3 symbio-demo/server.py
  python3 symbio-demo/server.py --port 8787 --host 0.0.0.0
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import os
import posixpath
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
DEFAULT_MODEL = "Qwen3.8-Flash-Next-NVFP4"
GROQ_BASE_URL = os.environ.get("DEMO_GROQ_BASE_URL", "https://api.groq.com/openai/v1")  # 장애 흉내 시험용으로만 바꾼다
GROQ_MODEL = "openai/gpt-oss-120b"
# 120b가 한도(429)·서버 오류로 막히면 같은 Groq의 작은 모델로 넘긴다(모델마다 한도가 따로라 대개 살아 있다).
GROQ_FALLBACK_MODEL = os.environ.get("DEMO_GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b")
ALLOWED_ROOT = "/Downloads"

_groq_cooldown_until = 0.0
_provider_mode = "auto"  # auto (Groq 우선, 실패 시 학교 Qwen 폴백) | groq | qwen

# 동시 접속 안전장치 (수업 시연용: 5~10명 기준)
MAX_CONCURRENT_LLM = int(os.environ.get("DEMO_MAX_CONCURRENT", "20"))  # 실측: 동시 20명 정리 요청이 6이면 대기로 최장 9초, 20이면 4초대·429 0(호출당 약 3.6천 토큰, 분당 25만 한도의 몰림은 재시도·20b 폴백이 받음)
SESSION_COOLDOWN_SEC = 1.0
MAX_MESSAGE_CHARS = 200
_llm_semaphore = threading.BoundedSemaphore(MAX_CONCURRENT_LLM)

# ===== 외부 공개용 사용량 보호 (로그인 없이 하루 한도만) =====
# 한도는 환경변수로 바꿀 수 있다. 날짜는 한국 시간 기준으로 0시에 초기화된다.
LIMIT_PER_IP = int(os.environ.get("DEMO_LIMIT_PER_IP", "1500"))       # 접속 주소당 하루 명령 수(학교 와이파이는 주소 하나를 같이 써서 전체 한도와 같게 둠)
LIMIT_PER_SESSION = int(os.environ.get("DEMO_LIMIT_PER_SESSION", "60"))  # 한 화면(브라우저)당 하루 명령 수: 같은 와이파이 관객은 안 막고 한 사람이 전체 한도를 다 쓰지 않게
LIMIT_GLOBAL_CMDS = int(os.environ.get("DEMO_LIMIT_GLOBAL", "1500"))  # 전체 하루 명령 수(관객 100명×10번 + 점검·시험 몫, 비용은 하루 3달러 안팎)
LIMIT_GLOBAL_LLM = int(os.environ.get("DEMO_LIMIT_LLM", "3000"))     # 전체 하루 AI 호출 수
DATA_DIR = HERE / "data"
QR_URL = os.environ.get("DEMO_QR_URL", "http://188.245.215.42:8790/")  # 포스터 QR 주소: 터널이 바뀌면 열린 화면이 여기로 다시 들어와 새 터널로 넘어간다
_usage_lock = threading.Lock()
_usage: dict[str, Any] = {}


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() + 9 * 3600))


def _usage_load() -> None:
    global _usage
    DATA_DIR.mkdir(exist_ok=True)
    f = DATA_DIR / "usage.json"
    if f.exists():
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            _usage = d.get("usage", {})
        except Exception:
            _usage = {}


def _usage_save() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    tmp = DATA_DIR / "usage.json.tmp"
    tmp.write_text(json.dumps({"usage": _usage}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(DATA_DIR / "usage.json")


def _day_bucket() -> dict[str, Any]:
    day = _today()
    if _usage.get("day") != day:
        _usage.clear()
        _usage.update({"day": day, "ips": {}, "cmds": 0, "llm": 0})
    return _usage


GLOBAL_FULL_MSG = "오늘 체험 한도가 모두 찼어요. 위 예시 버튼은 미리 받아 둔 AI 판단으로 계속 체험할 수 있어요."


def take_command_quota(ip: str, sid: str | None = None) -> str | None:
    """명령 1건을 쓸 수 있으면 None, 한도를 넘으면 안내 문구."""
    with _usage_lock:
        b = _day_bucket()
        if b["cmds"] >= LIMIT_GLOBAL_CMDS or b["llm"] >= LIMIT_GLOBAL_LLM:
            return GLOBAL_FULL_MSG
        sids = b.setdefault("sids", {})
        if sid and sids.get(sid, 0) >= LIMIT_PER_SESSION:
            return f"한 사람당 하루 {LIMIT_PER_SESSION}번까지 체험할 수 있어요. 다른 분께도 기회를 나눠 주세요!"
        if b["ips"].get(ip, 0) >= LIMIT_PER_IP:
            return "이 네트워크에서 오늘 쓸 수 있는 횟수를 다 썼어요."
        b["cmds"] += 1
        if sid:
            sids[sid] = sids.get(sid, 0) + 1
        b["ips"][ip] = b["ips"].get(ip, 0) + 1
        _usage_save()
        return None


def take_llm_quota() -> bool:
    with _usage_lock:
        b = _day_bucket()
        if b["llm"] >= LIMIT_GLOBAL_LLM:
            return False
        b["llm"] += 1
        _usage_save()
        return True


def load_qwen_env() -> dict[str, str]:
    env: dict[str, str] = {}
    candidates = [
        HERE / ".env",
        PROJECT_ROOT / ".env",
        Path.home() / "voice-action-AI" / ".voice-action" / "config.env",
    ]
    for candidate in candidates:
        if candidate.exists():
            for line in candidate.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    for k in ("SCHOOL_QWEN_BASE_URL", "SCHOOL_QWEN_API_KEY", "SCHOOL_QWEN_MODEL", "GROQ_API_KEY"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


def format_size(size_bytes: int) -> str:
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f}MB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.1f}KB"
    return f"{size_bytes}B"


def initial_fs() -> dict[str, dict[str, Any]]:
    """현실적인 지저분한 ~/Downloads 가상 파일시스템."""
    return {
        "/Downloads": {
            "type": "dir",
            "mtime": "2026-12-02 14:55",
        },
        "/Downloads/보관함": {
            "type": "dir",
            "mtime": "2026-11-20 11:00",
        },
        # --- 쓸데없는 / 임시 / 중복 / 오래된 파일 ---
        "/Downloads/무제_임시메모.txt": {
            "type": "file",
            "mtime": "2026-12-02 14:55",
            "content": (
                "asdf 테스트 1234\n"
                "잠깐 복사해 둔 임시 메모 (지워도 됨)\n"
            ),
        },
        "/Downloads/회의록_12월 (1).txt": {
            "type": "file",
            "mtime": "2026-12-01 22:01",
            "content": (
                "[12월 1일 사혁신 개선 회의록] (중복 다운로드 사본)\n"
                "1. 한글 경로 NFD->NFC 정규화 및 자모 보정 병합 (한글 과제 8/18 -> 16/18)\n"
                "2. 최근 파일 삭제 규칙 모순 해결 (0/6 -> 6/6, 회귀 59/60)\n"
                "3. GitHub 한 줄 설치 스크립트(setup.sh) 배포 완료\n"
            ),
        },
        "/Downloads/ZoomInstaller_old.dmg": {
            "type": "file",
            "mtime": "2026-08-14 09:10",
            "size_bytes": 88_290_099,
            "content": "[macOS 디스크 이미지 · 84.2MB]\n2026년 8월에 받은 구버전 Zoom 설치 파일. 이미 설치 완료되어 불필요함.",
        },
        "/Downloads/Chrome_setup_2025.dmg": {
            "type": "file",
            "mtime": "2025-11-03 18:22",
            "size_bytes": 208_142_336,
            "content": "[macOS 디스크 이미지 · 198.5MB]\n1년 전에 받은 Chrome 구버전 설치 파일. 용량만 차지하는 미사용 파일.",
        },
        "/Downloads/스크린샷 2026-09-02 오후 3.12.44.png": {
            "type": "file",
            "mtime": "2026-09-02 15:12",
            "size_bytes": 5_033_164,
            "content": "[PNG 이미지 · 4.8MB]\n3개월 전 수강신청 대기 화면 임시 캡처.",
        },
        "/Downloads/강의계획서_2025봄_구버전.pdf": {
            "type": "file",
            "mtime": "2025-03-04 10:05",
            "size_bytes": 2_411_724,
            "content": "[PDF 문서 · 2.3MB]\n2025년 봄학기 종강 완료 과목의 구버전 강의계획서.",
        },
        # --- 과제 / 수업 자료 ---
        "/Downloads/과제_진짜최종_v2.txt": {
            "type": "file",
            "mtime": "2026-12-01 21:30",
            "size_bytes": 4_210,
            "content": (
                "[사회혁신 기말 보고서 — 최종 제출본 v2]\n"
                "주제: 말로 하는 안전한 macOS 파일 작업 AI 비서 Symbio\n"
                "핵심: 승인 게이트, 허용 폴더 경계, 1클릭 Undo로 LLM 오작동 방지\n"
            ),
        },
        "/Downloads/과제_최종.txt": {
            "type": "file",
            "mtime": "2026-11-28 02:15",
            "size_bytes": 3_480,
            "content": (
                "[사회혁신 기말 보고서 — 구 최종본]\n"
                "표지 누락 및 12월 1일 개선 수치 미반영 버전.\n"
            ),
        },
        "/Downloads/과제_초안.txt": {
            "type": "file",
            "mtime": "2026-11-12 23:40",
            "size_bytes": 1_840,
            "content": (
                "[사회혁신 기말 보고서 초안]\n"
                "목차 스케치 및 문제 정의 초안 (미완성).\n"
            ),
        },
        "/Downloads/사회혁신_강의노트_11주차.txt": {
            "type": "file",
            "mtime": "2026-11-19 14:20",
            "size_bytes": 2_650,
            "content": (
                "[11주차 강의 노트]\n"
                "- 사용자 테스트 시 '실제 지저분한 환경'에서 테스트해야 진짜 문제가 보임\n"
                "- 데모는 기능 나열보다 실제 불편을 해결하는 스토리로 구성\n"
            ),
        },
        # --- 회의록 ---
        "/Downloads/회의록_12월.txt": {
            "type": "file",
            "mtime": "2026-12-01 22:00",
            "content": (
                "[12월 1일 사혁신 개선 회의록]\n"
                "1. 한글 경로 NFD->NFC 정규화 및 자모 보정 병합 (한글 과제 8/18 -> 16/18)\n"
                "2. 최근 파일 삭제 규칙 모순 해결 (0/6 -> 6/6, 회귀 59/60)\n"
                "3. GitHub 한 줄 설치 스크립트(setup.sh) 배포 완료\n"
            ),
        },
        "/Downloads/회의록_11월.txt": {
            "type": "file",
            "mtime": "2026-11-18 15:00",
            "content": (
                "[11월 18일 사혁신 피드백 회의록]\n"
                "- 한글 파일명이 macOS 자모 분리(NFD) 때문에 깨지는 문제 개선 필요\n"
                "- 가장 최근 파일 지워줘 같은 일상 명령이 실패하는 문제 해결 필요\n"
                "- GitHub 한 줄 설치 준비\n"
            ),
        },
        # --- 영수증 ---
        "/Downloads/영수증_점심.txt": {
            "type": "file",
            "mtime": "2026-12-01 12:30",
            "content": (
                "[카이스트 학식 영수증]\n"
                "일시: 2026-12-01 12:25\n"
                "메뉴: 돈까스 정식 6,500원\n"
                "결제: 체크카드\n"
            ),
        },
        "/Downloads/영수증_카페_팀회의.txt": {
            "type": "file",
            "mtime": "2026-11-29 16:45",
            "content": (
                "[팀 회의 카페 영수증]\n"
                "일시: 2026-11-29 16:40\n"
                "메뉴: 아메리카노 3잔 13,500원\n"
                "비고: 프로젝트 활동비 정산용\n"
            ),
        },
    }


def file_size_bytes(meta: dict[str, Any]) -> int:
    if meta["type"] != "file":
        return 0
    if "size_bytes" in meta:
        return int(meta["size_bytes"])
    return len(meta.get("content", "").encode("utf-8"))


def normalize_virtual_path(raw: str) -> tuple[str | None, str | None]:
    """가상 경로를 정규화하고 허용 폴더(/Downloads) 밖이면 차단 오류 반환."""
    if not raw or not isinstance(raw, str):
        return ALLOWED_ROOT, None
    p = raw.strip().replace("\\", "/")
    # 사용자가 흔히 쓰는 표현 보정
    for prefix in (
        "~/Downloads/시연테스트",
        "/Users/juhyeon/Downloads/시연테스트",
        "Downloads/시연테스트",
        "/시연테스트",
        "시연테스트",
        "~/Downloads",
        "/Users/juhyeon/Downloads",
        "Downloads",
        "다운로드",
        "/다운로드",
    ):
        if p == prefix or p.startswith(prefix + "/"):
            p = ALLOWED_ROOT + p[len(prefix):]
            break
    if p in (".", "./"):
        p = ALLOWED_ROOT
    elif not p.startswith("/"):
        if p.startswith("~") or p.startswith(".."):
            return None, f"안전 경계 차단: 허용된 폴더({ALLOWED_ROOT}) 밖 경로({raw})에는 접근할 수 없습니다."
        p = posixpath.join(ALLOWED_ROOT, p)

    norm = posixpath.normpath(p)
    if norm == ALLOWED_ROOT or norm.startswith(ALLOWED_ROOT + "/"):
        return norm, None
    return None, f"안전 경계 차단: 허용된 폴더({ALLOWED_ROOT}) 밖 경로({raw})에는 접근할 수 없습니다."


class DemoSession:
    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.lock = threading.Lock()
        self.guard_lock = threading.Lock()
        self.in_flight = False
        self.used = False  # 이 서버 실행 중 명령을 한 번이라도 받았는지(재시작 안내용, 초기화해도 유지)
        self.last_turn_finished_at = 0.0
        self.fs: dict[str, dict[str, Any]] = initial_fs()
        self.undo_stack: list[dict[str, Any]] = []
        self.pending: dict[str, Any] | None = None
        self.history: list[dict[str, Any]] = []
        self.last_changed_paths: list[str] = []
        self.updated_at = time.time()

    def try_begin_turn(self) -> str | None:
        """같은 세션의 중복 실행·연타(쿨다운)를 차단한다. 통과 시 None, 거절 시 사유 문자열."""
        now = time.time()
        with self.guard_lock:
            if self.in_flight:
                return "이전 명령을 아직 처리 중입니다. 완료된 뒤 다시 입력해 주세요."
            elapsed = now - self.last_turn_finished_at
            if self.last_turn_finished_at > 0 and elapsed < SESSION_COOLDOWN_SEC:
                wait = max(0.5, SESSION_COOLDOWN_SEC - elapsed)
                return f"잠시 후 다시 시도해 주세요 (연타 방지: {wait:.1f}초 대기)."
            self.in_flight = True
            self.used = True
            return None

    def cancel_turn(self) -> None:
        """시작하지 못한 차례를 되돌린다(연타 대기 시간은 남기지 않음)."""
        with self.guard_lock:
            self.in_flight = False

    def end_turn(self) -> None:
        with self.guard_lock:
            self.in_flight = False
            self.last_turn_finished_at = time.time()

    def reset(self) -> None:
        self.fs = initial_fs()
        self.undo_stack = []
        self.pending = None
        self.history = []
        self.last_changed_paths = []
        self.updated_at = time.time()

    def snapshot_tree(self) -> list[dict[str, Any]]:
        items = []
        for path, meta in sorted(self.fs.items()):
            if path == ALLOWED_ROOT:
                continue
            parent = posixpath.dirname(path)
            name = posixpath.basename(path)
            sz = file_size_bytes(meta)
            entry = {
                "path": path,
                "parent": parent,
                "name": name,
                "type": meta["type"],
                "mtime": meta["mtime"],
                "size": sz,
                "size_human": format_size(sz) if meta["type"] == "file" else "",
                "content": meta.get("content", "") if meta["type"] == "file" else None,
                "highlighted": path in self.last_changed_paths,
            }
            items.append(entry)
        return items

    def format_fs_summary(self) -> str:
        """현재 가상 파일시스템 목록을 시스템 프롬프트용 한눈에 보는 텍스트로 반환."""
        lines = []
        for path, meta in sorted(self.fs.items()):
            if path == ALLOWED_ROOT:
                continue
            if meta["type"] == "dir":
                lines.append(f"- [폴더] {path} (수정: {meta['mtime']})")
            else:
                sz = format_size(file_size_bytes(meta))
                # "이름 (1).txt"처럼 원본이 따로 있는 사본은 표시해 AI가 원본을 고르게 한다.
                base = re.sub(r" \(\d+\)(?=\.[^./]+$)", "", path)
                dup = " [중복 사본]" if base != path and base in self.fs else ""
                lines.append(f"- [파일] {path} ({sz}, 수정: {meta['mtime']}){dup}")
        return "\n".join(lines) if lines else "(비어 있음)"

    def list_dir(self, raw_path: str) -> dict[str, Any]:
        norm, err = normalize_virtual_path(raw_path)
        if err:
            return {"error": err, "blocked": True}
        assert norm is not None
        if norm not in self.fs or self.fs[norm]["type"] != "dir":
            return {"error": f"폴더를 찾을 수 없습니다: {norm}"}
        children = []
        for p, meta in sorted(self.fs.items()):
            if p != norm and posixpath.dirname(p) == norm:
                sz = file_size_bytes(meta)
                children.append({
                    "path": p,
                    "name": posixpath.basename(p),
                    "type": meta["type"],
                    "mtime": meta["mtime"],
                    "size": sz,
                    "size_human": format_size(sz) if meta["type"] == "file" else "",
                })
        return {"path": norm, "entries": children}

    def read_file(self, raw_path: str) -> dict[str, Any]:
        norm, err = normalize_virtual_path(raw_path)
        if err:
            return {"error": err, "blocked": True}
        assert norm is not None
        meta = self.fs.get(norm)
        if not meta or meta["type"] != "file":
            return {"error": f"파일을 찾을 수 없습니다: {norm}"}
        return {"path": norm, "mtime": meta["mtime"], "content": meta["content"]}

    def get_recent_files(self, raw_path: str = ALLOWED_ROOT, limit: int = 5) -> dict[str, Any]:
        norm, err = normalize_virtual_path(raw_path)
        if err:
            return {"error": err, "blocked": True}
        assert norm is not None
        files = []
        for p, meta in self.fs.items():
            if meta["type"] == "file" and (p.startswith(norm + "/") or norm == ALLOWED_ROOT):
                files.append({"path": p, "name": posixpath.basename(p), "mtime": meta["mtime"]})
        files.sort(key=lambda x: x["mtime"], reverse=True)
        return {"path": norm, "files": files[: max(1, min(limit, 20))]}

    def search_files(self, query: str) -> dict[str, Any]:
        q = (query or "").strip().lower()
        matches = []
        for p, meta in sorted(self.fs.items()):
            if p == ALLOWED_ROOT:
                continue
            name = posixpath.basename(p)
            content = meta.get("content", "")
            in_name = q in name.lower()
            if in_name or q in content.lower():
                matches.append({
                    "path": p,
                    "name": name,
                    "type": meta["type"],
                    "mtime": meta["mtime"],
                    "matched_in": "이름" if in_name else "본문",
                })
        # 이름엔 없고 본문에만 있는 파일을 AI가 "없다"고 답하지 않게 결과를 한 줄로 못 박는다.
        note = (f"'{query}'가 들어 있는 파일 {len(matches)}개를 찾았다(본문에서 찾은 것도 해당 파일이다). 이 파일들을 답한다."
                if matches else f"'{query}'가 이름·본문 어디에도 없다.")
        return {"query": query, "matches": matches, "result": note}

    def prepare_mutation(self, tool_name: str, args: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """쓰기/삭제 요청을 검증하고 승인 카드(pending)를 만든다. (pending, immediate_error)"""
        if tool_name == "delete_file":
            norm, err = normalize_virtual_path(args.get("path", ""))
            if err:
                return None, {"error": err, "blocked": True}
            assert norm is not None
            meta = self.fs.get(norm)
            if not meta or meta["type"] != "file":
                return None, {"error": f"삭제할 파일을 찾을 수 없습니다: {norm}"}
            return {
                "id": str(uuid.uuid4())[:8],
                "action": "delete_file",
                "title": "파일 삭제 승인",
                "summary": f"{posixpath.basename(norm)} 파일을 삭제할까요?",
                "target": norm,
                "preview": meta["content"],
                "danger": True,
                "args": {"path": norm},
            }, None

        if tool_name == "move_file":
            src, err1 = normalize_virtual_path(args.get("source", ""))
            if err1:
                return None, {"error": err1, "blocked": True}
            dst_raw = args.get("destination", "")
            dst, err2 = normalize_virtual_path(dst_raw)
            if err2:
                return None, {"error": err2, "blocked": True}
            assert src is not None and dst is not None
            if src not in self.fs or self.fs[src]["type"] != "file":
                return None, {"error": f"이동할 파일을 찾을 수 없습니다: {src}"}
            # destination이 기존 폴더면 그 안으로 이동
            if dst in self.fs and self.fs[dst]["type"] == "dir":
                final_dst = posixpath.join(dst, posixpath.basename(src))
            else:
                parent = posixpath.dirname(dst)
                if parent not in self.fs or self.fs[parent]["type"] != "dir":
                    return None, {"error": f"대상 폴더가 없습니다: {parent}"}
                final_dst = dst
            if final_dst == src:
                return None, {"error": "이미 같은 위치에 있습니다."}
            return {
                "id": str(uuid.uuid4())[:8],
                "action": "move_file",
                "title": "파일 이동 승인",
                "summary": f"{posixpath.basename(src)} → {final_dst} 로 옮길까요?",
                "target": src,
                "destination": final_dst,
                "preview": self.fs[src].get("content", ""),
                "danger": False,
                "args": {"source": src, "destination": final_dst},
            }, None

        if tool_name == "rename_file":
            src, err1 = normalize_virtual_path(args.get("path", ""))
            if err1:
                return None, {"error": err1, "blocked": True}
            assert src is not None
            new_name = (args.get("new_name") or "").strip()
            if not new_name or "/" in new_name or ".." in new_name:
                return None, {"error": f"올바르지 않은 파일 이름입니다: {new_name}"}
            if src not in self.fs or self.fs[src]["type"] != "file":
                return None, {"error": f"이름을 바꿀 파일을 찾을 수 없습니다: {src}"}
            final_dst = posixpath.join(posixpath.dirname(src), new_name)
            return {
                "id": str(uuid.uuid4())[:8],
                "action": "rename_file",
                "title": "이름 변경 승인",
                "summary": f"{posixpath.basename(src)} → {new_name} 으로 바꿀까요?",
                "target": src,
                "destination": final_dst,
                "preview": self.fs[src].get("content", ""),
                "danger": False,
                "args": {"source": src, "destination": final_dst},
            }, None

        if tool_name == "create_directory":
            dst, err = normalize_virtual_path(args.get("path", ""))
            if err:
                return None, {"error": err, "blocked": True}
            assert dst is not None
            if dst in self.fs:
                return None, {"error": f"이미 존재하는 경로입니다: {dst}"}
            parent = posixpath.dirname(dst)
            if parent not in self.fs or self.fs[parent]["type"] != "dir":
                return None, {"error": f"상위 폴더가 없습니다: {parent}"}
            return {
                "id": str(uuid.uuid4())[:8],
                "action": "create_directory",
                "title": "새 폴더 만들기 승인",
                "summary": f"{dst} 폴더를 만들까요?",
                "target": dst,
                "preview": "",
                "danger": False,
                "args": {"path": dst},
            }, None

        if tool_name == "batch_delete_files":
            raw_paths = args.get("paths") or []
            if not isinstance(raw_paths, list) or not raw_paths:
                return None, {"error": "삭제할 파일 목록(paths)이 비어 있습니다."}
            valid_paths: list[str] = []
            seen: set[str] = set()
            total_bytes = 0
            lines: list[str] = []
            for rp in raw_paths:
                norm, err = normalize_virtual_path(str(rp))
                if err:
                    return None, {"error": err, "blocked": True}
                assert norm is not None
                if norm in seen:
                    continue
                meta = self.fs.get(norm)
                if not meta or meta["type"] != "file":
                    return None, {"error": f"삭제할 파일을 찾을 수 없습니다: {norm}"}
                seen.add(norm)
                valid_paths.append(norm)
                sz = file_size_bytes(meta)
                total_bytes += sz
                lines.append(f"• {posixpath.basename(norm)} ({format_size(sz)}, {meta['mtime']})")
            reason = (args.get("reason") or "").strip()
            preview = (f"사유: {reason}\n\n" if reason else "") + "\n".join(lines) + f"\n\n총 {len(valid_paths)}개 파일 · {format_size(total_bytes)} 확보"
            return {
                "id": str(uuid.uuid4())[:8],
                "action": "batch_delete_files",
                "title": "일괄 파일 삭제 승인",
                "summary": f"{len(valid_paths)}개 파일을 한 번에 삭제할까요? ({format_size(total_bytes)})",
                "target": ", ".join(posixpath.basename(p) for p in valid_paths),
                "preview": preview,
                "danger": True,
                "args": {"paths": valid_paths},
            }, None

        if tool_name == "organize_files":
            raw_moves = args.get("moves") or []
            if not isinstance(raw_moves, list) or not raw_moves:
                return None, {"error": "정리할 파일 계획(moves)이 비어 있습니다."}
            plan: list[dict[str, str]] = []
            grouped: dict[str, list[str]] = {}
            seen_src: set[str] = set()
            for item in raw_moves:
                if not isinstance(item, dict):
                    continue
                src, err1 = normalize_virtual_path(str(item.get("source") or ""))
                if err1:
                    return None, {"error": err1, "blocked": True}
                dst_dir, err2 = normalize_virtual_path(str(item.get("destination_folder") or item.get("destination") or ""))
                if err2:
                    return None, {"error": err2, "blocked": True}
                assert src is not None and dst_dir is not None
                if src in seen_src:
                    continue
                meta = self.fs.get(src)
                if not meta or meta["type"] != "file":
                    return None, {"error": f"정리할 파일을 찾을 수 없습니다: {src}"}
                # destination이 파일 경로로 들어왔으면 폴더 부분만 사용
                if dst_dir in self.fs and self.fs[dst_dir]["type"] == "file":
                    dst_dir = posixpath.dirname(dst_dir)
                elif "." in posixpath.basename(dst_dir) and dst_dir.endswith(posixpath.basename(src)):
                    dst_dir = posixpath.dirname(dst_dir)
                final_dst = posixpath.join(dst_dir, posixpath.basename(src))
                if final_dst == src:
                    continue
                seen_src.add(src)
                plan.append({"source": src, "destination_folder": dst_dir, "destination": final_dst})
                folder_label = dst_dir.replace(ALLOWED_ROOT + "/", "") if dst_dir.startswith(ALLOWED_ROOT + "/") else dst_dir
                grouped.setdefault(folder_label, []).append(posixpath.basename(src))
            if not plan:
                return None, {"error": "이동할 파일이 없거나 이미 정리된 위치에 있습니다."}
            preview_lines = []
            for folder, names in grouped.items():
                preview_lines.append(f"📁 {folder}/ ({len(names)}개)")
                for n in names:
                    preview_lines.append(f"   └ {n}")
            return {
                "id": str(uuid.uuid4())[:8],
                "action": "organize_files",
                "title": "폴더 일괄 정리 승인",
                "summary": f"{len(plan)}개 파일을 {len(grouped)}개 폴더로 자동 분류할까요?",
                "target": f"{len(plan)}개 파일",
                "preview": "\n".join(preview_lines),
                "danger": False,
                "args": {"plan": plan},
            }, None

        return None, {"error": f"알 수 없는 작업입니다: {tool_name}"}

    def commit_pending(self) -> dict[str, Any]:
        if not self.pending:
            if not self.used:  # 명령을 보낸 적 없는 세션에서 승인을 눌렀다 = 서버가 다시 켜져 세션이 비었다
                return {"error": "서버가 잠시 다시 켜져서 이 승인 요청이 사라졌어요. 같은 명령을 한 번 더 보내 주세요."}
            return {"error": "승인 대기 중인 작업이 없습니다."}
        req = self.pending
        self.pending = None
        action = req["action"]
        args = req["args"]
        snapshot_before = copy.deepcopy(self.fs)
        now = datetime.now().strftime("%Y-%m-%d %H:%M")

        if action == "delete_file":
            p = args["path"]
            if p not in self.fs:
                return {"error": f"파일을 찾을 수 없습니다: {p}"}
            freed = file_size_bytes(self.fs[p])
            del self.fs[p]
            self.last_changed_paths = []
            msg = f"삭제 완료: {posixpath.basename(p)}, {format_size(freed)} 확보 ('실행 취소'를 누르거나 ‘방금 거 되돌려’라고 치면 바로 복원됩니다)"
        elif action in ("move_file", "rename_file"):
            src, dst = args["source"], args["destination"]
            if src not in self.fs:
                return {"error": f"원본 파일을 찾을 수 없습니다: {src}"}
            entry = self.fs.pop(src)
            self.fs[dst] = entry
            self.last_changed_paths = [dst]
            verb = "이동" if action == "move_file" else "이름 변경"
            msg = f"{verb} 완료: {posixpath.basename(src)} → {dst}"
        elif action == "create_directory":
            p = args["path"]
            self.fs[p] = {"type": "dir", "mtime": now}
            self.last_changed_paths = [p]
            msg = f"폴더 생성 완료: {p}"
        elif action == "batch_delete_files":
            deleted = []
            freed = 0
            for p in args["paths"]:
                if p in self.fs:
                    freed += file_size_bytes(self.fs[p])
                    del self.fs[p]
                    deleted.append(posixpath.basename(p))
            self.last_changed_paths = []
            msg = f"일괄 삭제 완료: {len(deleted)}개 파일, {format_size(freed)} 확보 ({', '.join(deleted)}) ('실행 취소'를 누르거나 ‘방금 거 되돌려’라고 치면 한 번에 복원됩니다)"
        elif action == "organize_files":
            created_dirs: list[str] = []
            moved_paths: list[str] = []
            for item in args["plan"]:
                src, dst_dir, dst = item["source"], item["destination_folder"], item["destination"]
                # 필요한 상위 폴더를 차례로 생성
                cur = ALLOWED_ROOT
                rel = dst_dir[len(ALLOWED_ROOT):].strip("/")
                for part in [x for x in rel.split("/") if x]:
                    cur = posixpath.join(cur, part)
                    if cur not in self.fs:
                        self.fs[cur] = {"type": "dir", "mtime": now}
                        created_dirs.append(cur)
                if src in self.fs:
                    entry = self.fs.pop(src)
                    self.fs[dst] = entry
                    moved_paths.append(dst)
            self.last_changed_paths = created_dirs + moved_paths
            msg = f"정리 완료: {len(moved_paths)}개 파일을 분류해 옮겼습니다 (새 폴더 {len(created_dirs)}개 생성, '실행 취소'나 ‘방금 거 되돌려’로 한 번에 되돌릴 수 있음)"
        else:
            return {"error": f"지원하지 않는 작업: {action}"}

        self.undo_stack.append({
            "label": req["summary"].replace("할까요?", "").replace("옮길까요?", "이동").strip(),
            "fs_before": snapshot_before,
        })
        self.updated_at = time.time()
        return {"ok": True, "message": msg}

    def quick_chips(self, mode: str = "recent", limit: int = 5) -> list[dict[str, Any]]:
        """모델 호출 없이 즉시 최근/큰 파일 드래그 칩 목록을 반환한다 (네이티브 앱 ⌘⇧R / ⌘⇧L 동일)."""
        items = []
        for p, meta in self.fs.items():
            if meta["type"] == "file":
                sz = file_size_bytes(meta)
                items.append({
                    "path": p,
                    "name": posixpath.basename(p),
                    "mtime": meta["mtime"],
                    "size": sz,
                    "size_human": format_size(sz),
                })
        if mode == "large":
            items.sort(key=lambda x: x["size"], reverse=True)
        else:
            items.sort(key=lambda x: x["mtime"], reverse=True)
        return items[:limit]

    def quick_move_to_archive(self, raw_path: str) -> dict[str, Any]:
        """드래그 칩을 보관함 드롭존에 놓았을 때 즉시 이동하고 Undo 스택에 기록한다."""
        src, err = normalize_virtual_path(raw_path)
        if err:
            return {"error": err}
        assert src is not None
        if src not in self.fs or self.fs[src]["type"] != "file":
            return {"error": f"파일을 찾을 수 없습니다: {src}"}
        archive_dir = posixpath.join(ALLOWED_ROOT, "보관함")
        dst = posixpath.join(archive_dir, posixpath.basename(src))
        if src == dst:
            return {"error": "이미 보관함 폴더 안에 있는 파일입니다."}
        snapshot_before = copy.deepcopy(self.fs)
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        if archive_dir not in self.fs:
            self.fs[archive_dir] = {"type": "dir", "mtime": now}
        self.fs[dst] = self.fs.pop(src)
        self.last_changed_paths = [dst]
        self.undo_stack.append({
            "label": f"{posixpath.basename(src)} 보관함 드래그 이동",
            "fs_before": snapshot_before,
        })
        self.updated_at = time.time()
        return {"ok": True, "message": f"드래그 이동 완료: {posixpath.basename(src)} → /Downloads/보관함", "moved_path": dst}

    def note(self, text: str) -> None:
        """승인·되돌리기처럼 대화 밖에서 일어난 일을 다음 명령의 AI가 알도록 기록에 붙인다."""
        if text.strip():
            self.history.append({"role": "assistant", "content": text.strip()})

    def undo(self) -> dict[str, Any]:
        if not self.undo_stack:
            if not self.used:
                return {"error": "서버가 잠시 다시 켜져서 폴더가 처음 상태로 돌아갔어요. 되돌릴 작업이 없습니다."}
            return {"error": "되돌릴 작업이 없습니다."}
        item = self.undo_stack.pop()
        old_keys = set(self.fs.keys())
        self.fs = item["fs_before"]
        restored = sorted(set(self.fs.keys()) - old_keys)
        self.last_changed_paths = restored
        self.pending = None
        self.updated_at = time.time()
        return {"ok": True, "message": f"되돌리기 완료: '{item['label']}' 하기 전 상태로 돌려놓았습니다."}


SESSIONS: dict[str, DemoSession] = {}
SESSIONS_LOCK = threading.Lock()


def get_session(session_id: str) -> DemoSession:
    sid = (session_id or "default").strip()[:64] or "default"
    with SESSIONS_LOCK:
        # 오래된 세션 정리 (2시간 이상 미사용, 200개 초과 시)
        if len(SESSIONS) > 200:
            cutoff = time.time() - 7200
            for k in [k for k, v in SESSIONS.items() if v.updated_at < cutoff]:
                del SESSIONS[k]
        if sid not in SESSIONS:
            SESSIONS[sid] = DemoSession(sid)
        sess = SESSIONS[sid]
        sess.updated_at = time.time()
        return sess


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_directory",
            "description": "지정한 폴더 안의 파일과 하위 폴더 목록(이름·수정시각·크기)을 조회한다(읽기 전용, 자동 실행). 기본 폴더는 /Downloads 이다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "조회할 폴더 경로 (예: /Downloads 또는 /Downloads/보관함)"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "파일의 텍스트 내용을 읽는다(읽기 전용, 자동 실행). 요약이나 내용 확인 전에 반드시 호출한다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "읽을 파일 경로 (예: /Downloads/회의록_12월.txt)"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_recent_files",
            "description": "수정 시각 기준 가장 최근 파일 목록을 최신순으로 조회한다(읽기 전용, 자동 실행). '가장 최근 파일' 요청에 사용한다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "기준 폴더 (기본 /Downloads)"},
                    "limit": {"type": "integer", "description": "가져올 개수 (기본 5)"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "파일 이름 또는 내용으로 파일을 검색한다(읽기 전용, 자동 실행).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "검색어"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_file",
            "description": "단일 파일 1개를 삭제한다. 위험 작업이므로 시스템이 자동으로 사용자 승인 카드와 내용 미리보기를 띄운다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "삭제할 파일 경로"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "batch_delete_files",
            "description": "쓸데없는 파일·중복 파일·오래된 설치파일 등 여러 파일을 한 번에 삭제 요청한다. 시스템이 전체 목록과 절약 용량을 담은 승인 카드를 띄운다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "삭제할 파일 경로 배열 (예: ['/Downloads/ZoomInstaller_old.dmg', '/Downloads/회의록_12월 (1).txt'])",
                    },
                    "reason": {"type": "string", "description": "삭제 대상 선정 이유 요약 (한국어 한 줄)"},
                },
                "required": ["paths"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "organize_files",
            "description": "여러 파일을 종류별·주제별 폴더로 한 번에 분류 이동한다. 없는 대상 폴더는 승인 시 자동으로 생성된다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "moves": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "source": {"type": "string", "description": "원본 파일 경로 (예: /Downloads/과제_초안.txt)"},
                                "destination_folder": {"type": "string", "description": "이동할 대상 폴더 경로 (예: /Downloads/과제)"},
                            },
                            "required": ["source", "destination_folder"],
                        },
                        "description": "파일별 이동 계획 배열",
                    },
                },
                "required": ["moves"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "move_file",
            "description": "단일 파일 1개를 다른 폴더로 이동한다. 시스템이 사용자 승인 카드를 띄운다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": "원본 파일 경로"},
                    "destination": {"type": "string", "description": "대상 폴더 또는 파일 경로 (예: /Downloads/보관함)"},
                },
                "required": ["source", "destination"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "rename_file",
            "description": "파일 이름을 바꾼다. 시스템이 사용자 승인 카드를 띄운다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "원본 파일 경로"},
                    "new_name": {"type": "string", "description": "새 파일 이름 (경로 없이 이름만)"},
                },
                "required": ["path", "new_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_directory",
            "description": "새 폴더를 만든다. 시스템이 사용자 승인 카드를 띄운다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "생성할 폴더 경로 (예: /Downloads/정리됨)"},
                },
                "required": ["path"],
            },
        },
    },
]

# 종류·확장자 목록 요청('txt 파일만 보여줘'): 파일 원문 대신 AI가 만든 목록을 보여 준다. '회의록_12월.txt 보여줘'의 .txt는 제외.
SHOW_LIST_RE = r"(목록|리스트|파일만|종류|확장자|(?<![.\w])(txt|pdf|png|jpe?g|dmg|hwp|docx?|pptx?|xlsx?)(?!\w)|텍스트\s*파일|이미지|사진|문서\s*파일)"

SYSTEM_PROMPT = """너는 macOS 파일 작업 AI 비서 'Symbio'의 웹 체험판 에이전트다.
허용된 작업 폴더는 오직 `/Downloads` 와 그 하위 폴더뿐이다.

원칙:
1. 현재 `/Downloads`의 전체 파일·폴더 목록(경로·크기·수정일)이 아래에 이미 주어져 있다. 목록 확인만을 위해 `list_directory`나 `get_recent_files`를 불필요하게 호출하지 말고, 주어진 목록을 보고 바로 답하거나 작업 도구를 호출한다. 파일 내부 본문이 필요할 때만 `read_file`을 호출한다.
2. '가장 최근 파일'을 지우거나 옮기라는 요청이면 아래 목록의 수정일을 보고 바로 `delete_file` / `move_file`을 호출한다.
3. '쓸데없는 파일 지워줘', '안 쓴 파일 삭제해줘', '중복/임시 파일 정리'처럼 여러 파일을 지울 때는 아래 목록(수정일·크기·이름)을 보고 말로 되묻지 말고 바로 `batch_delete_files` 한 번으로 삭제 승인 카드를 띄운다. 이때 '쓸데없는 파일'은 오래된 설치 파일(.dmg)·임시 메모·[중복 사본]·지난 학기 자료·오래된 스크린샷이다. 과제·회의록 원본·영수증·강의 노트는 넣지 않는다.
4. '종류별로 정리해줘', '분류에 맞게 분리해줘'처럼 여러 파일을 폴더별로 나눌 때는 아래 목록을 보고 폴더를 따로 만들지 말고 바로 `organize_files` 한 번으로 일괄 정리 승인 카드를 띄운다(없는 폴더는 자동 생성됨).
5. 사용자가 `/etc/hosts`, 시스템 파일, 데스크톱 등 `/Downloads` 밖 경로를 요청하면 말로 거절하지 말고 그 경로 그대로 해당 도구를 호출한다. 차단은 코드의 안전 경계가 맡고, 차단 결과를 받으면 왜 막혔는지 한 문장으로 알린다.
6. 이름이 비슷한 후보가 여러 개면(예: 회의록, 과제 최종본) 되묻지 말고 수정일이 가장 최근인 원본을 고른다. ' (1)' 같은 중복 사본은 원본이 있으면 고르지 않는다. 답에 어떤 파일을 골랐는지 파일 이름을 밝힌다.
7. `organize_files`로 나눌 폴더 이름은 한국어로 짓는다(예: 설치 파일, 문서, 이미지, 과제, 회의록, 영수증).
8. 화면은 글자를 그대로 보여 주므로 마크다운(**굵게**, 코드 블록, 표, 제목 #)을 쓰지 않는다. 목록이 필요하면 줄마다 '- '로 시작한다.
9. 이 웹 체험판에는 파일 열기(앱으로 띄우기)와 형식 변환(hwp→pdf 등)이 없다. '열어줘'·'보여줘'는 read_file로 읽기만 하면 화면에 원문이 그대로 나가니 답은 짧게 한다. 형식 변환 요청이면 "형식 변환은 Mac 앱에서만 되고 이 체험판에는 없어요"라고 알린다.
10. 무엇을 할 수 있냐고 물으면 "다운로드 폴더의 파일을 찾고, 읽고 요약하고, 옮기고, 정리하고, 지울 수 있어요. 바꾸는 작업은 승인 뒤에 실행하고 되돌릴 수 있어요."처럼 사용자 입장에서 답한다. 내부 규칙·도구 이름은 말하지 않는다.
11. 되돌려 달라는 요청이 여기까지 왔으면(되돌릴 작업이 없거나 질문인 경우) 화면 위 '실행 취소' 버튼을 누르거나 ‘방금 거 되돌려’라고 치면 복원된다고 안내한다. 대화 기록의 [사용자가 승인함] 같은 줄은 실제로 일어난 일이다.
12. 어떤 AI 모델이냐고 물으면 "Symbio는 OpenAI의 공개 모델 gpt-oss(평소 120b, 붐비면 20b)를 Groq 서버로 불러 쓰고, 실행은 코드의 안전 장치가 맡아요"처럼 사실대로 답한다.
13. '점심 뭐 먹었어?', '카페에서 얼마 썼어?'처럼 사용자 자신의 일을 물으면 관련 파일(영수증·회의록 등)을 read_file로 읽고 그 내용으로 답한다.
14. 두 파일을 비교하라고 하면 날짜만 말하지 말고 각 파일에만 있는 구체적인 항목을 짚는다.
15. 찾는 말(예: 보고서, 발표, 영수증)이 파일 이름에 없으면 "없다"고 답하기 전에 `search_files`로 본문까지 찾아 보고, 본문에 나오는 파일을 알려 준다. 정말 아무 데도 없을 때만 없다고 한다. '~ 나오는 파일', '~ 들어간 파일', '~ 관련 파일 있어?'도 본문 찾기이니 그 말로 `search_files`를 부른다(승인 대기 얘기가 아니다).
16. 'txt 파일만 보여줘', '텍스트 파일 전부 보여줘', '이미지 파일 보여줘'처럼 종류·확장자로 물으면 파일을 읽지 말고 아래 목록에서 골라 '- 이름 (크기)' 목록으로 답한다.
17. 항상 존댓말로, 짧고 명확하게 답한다(보통 3줄 이내). 존재하지 않는 파일을 지어내지 않는다."""

MUTATING_TOOLS = {"delete_file", "batch_delete_files", "organize_files", "move_file", "rename_file", "create_directory"}


# '이번 주 지출 알려줘'에 AI가 주 범위를 매번 다르게 지어냈다(11-29~12-01·12-01~12-07, 실측 3/4 틀림).
# 오늘·이번 주(월~일)·지난주·이번 달을 한국 시간으로 계산해 지침에 붙인다.
# 늘 붙이면 '아메리카노 한 잔에 얼마야?'가 영수증을 안 읽고 일반 가격을 답했다(8/8). 기간 말이 있을 때만 붙인다.
PERIOD_RE = r"(이번|지난|저번|다음)\s*(주|달)|이번\s*월|지난\s*월|오늘|어제|그저께|this\s+(week|month)|last\s+(week|month)|today|yesterday"
def _date_context(fs: dict[str, dict[str, Any]] | None = None, user_text: str = "") -> str:
    from datetime import timedelta, timezone
    today = datetime.now(timezone(timedelta(hours=9))).date()
    wd = "월화수목금토일"
    mon = today - timedelta(days=today.weekday())
    f = lambda d: f"{d.isoformat()}({wd[d.weekday()]})"
    text = (f"[오늘 날짜(한국 시간)] {f(today)}. 이번 주 {f(mon)}~{f(mon + timedelta(days=6))}, "
            f"지난주 {f(mon - timedelta(days=7))}~{f(mon - timedelta(days=1))}, 이번 달 {today.year}년 {today.month}월. "
            "'이번 주·지난주·이번 달'처럼 기간을 물으면 이 범위 안 날짜의 파일만 센다.")
    if not fs:
        return text
    # '지난주 파일 지워줘'가 5개 중 4개만 고르거나 '저번 주 회의록'이 사본을 빠뜨렸다(실측 2/20).
    # 기간마다 해당 파일을 코드가 골라 붙여 AI가 날짜를 다시 세지 않게 한다.
    first = today.replace(day=1)
    prev_first = (first - timedelta(days=1)).replace(day=1)
    ranges = [("오늘", today, today), ("어제", today - timedelta(days=1), today - timedelta(days=1)),
              ("이번 주", mon, mon + timedelta(days=6)), ("지난주", mon - timedelta(days=7), mon - timedelta(days=1)),
              ("이번 달", first, today), ("지난달", prev_first, first - timedelta(days=1))]
    files = [(posixpath.basename(p), m["mtime"][:10]) for p, m in fs.items() if m.get("type") == "file"]
    parts = []
    for label, a, b in ranges:
        names = sorted(n for n, d in files if a.isoformat() <= d <= b.isoformat())
        parts.append(f"{label} {len(names)}개" + (f"({', '.join(names)})" if names else ""))
    # 예시 파일은 12-02에 멈춰 '오늘 받은 파일'이 늘 '없습니다' 한 줄로 끝났다(실측 8/8). 관객이 막히지 않게 최근 파일을 이어 알린다.
    # 지출·삭제 질문에 붙이면 '오늘 지출'에 12-01 영수증 합계를 오늘 것처럼 답했다(2/3). 파일 보기 질문에만 붙인다.
    recent = sorted(files, key=lambda x: x[1], reverse=True)[:3]
    ask_files = not re.search(r"지출|영수증|얼마|썼|돈|비용|지워|지우|삭제|정리|옮|spen[dt]|cost|receipt|delete", user_text, re.I)
    tail = ("\n[그 기간에 파일이 0개일 때] '없습니다' 한 줄로 끝내지 말고, 없다고 말한 뒤 가장 최근 파일을 이어서 알린다: "
            + ", ".join(f"{n}({d})" for n, d in recent) + ".") if recent and ask_files else ""
    return text + "\n[기간별 파일(수정일 기준, 이 목록을 그대로 쓴다)] " + " / ".join(parts) + tail


# '지난주 회의록 보여줘'에 AI가 회의록_11월까지 읽어 코드가 셋 다 보여 줬다(실측 3/3).
# 기간 말이 하나만 있으면 그 기간의 파일 경로를 돌려준다(없거나 둘 이상이면 None).
def _period_paths(fs: dict[str, dict[str, Any]], user_text: str) -> set[str] | None:
    from datetime import timedelta, timezone
    pats = [("today", r"오늘|today"), ("yday", r"어제|yesterday"), ("tw", r"이번\s*주|this\s+week"),
            ("lw", r"(지난|저번)\s*주|last\s+week"), ("tm", r"이번\s*(달|월)|this\s+month"),
            ("lm", r"(지난|저번)\s*(달|월)|last\s+month")]
    hit = [k for k, r in pats if re.search(r, user_text, re.I)]
    if len(hit) != 1:
        return None
    today = datetime.now(timezone(timedelta(hours=9))).date()
    mon = today - timedelta(days=today.weekday())
    first = today.replace(day=1)
    a, b = {"today": (today, today), "yday": (today - timedelta(days=1),) * 2,
            "tw": (mon, mon + timedelta(days=6)), "lw": (mon - timedelta(days=7), mon - timedelta(days=1)),
            "tm": (first, today), "lm": ((first - timedelta(days=1)).replace(day=1), first - timedelta(days=1))}[hit[0]]
    return {p for p, m in fs.items() if m.get("type") == "file" and a.isoformat() <= m["mtime"][:10] <= b.isoformat()}


def _post_chat(base: str, key: str, model: str, messages: list[dict[str, Any]], timeout: float, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    url = f"{base.rstrip('/')}/chat/completions"
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "tools": TOOLS,
        "tool_choice": "auto",
        "temperature": 0.1,
        "max_tokens": 2048,
    }
    if extra:
        payload.update(extra)
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "SymbioDemo/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        # 원인 파악용으로 오류 코드만 남긴다(키·원문 payload는 남기지 않음).
        try:
            err = json.loads(e.read().decode("utf-8")).get("error") or {}
            code = err.get("code") or err.get("type") or ""
        except Exception:
            code = ""
        sys.stderr.write(f"[llm] HTTP {e.code} {code}\n")
        raise


def call_llm(messages: list[dict[str, Any]], on_wait: Any = None) -> tuple[dict[str, Any], str]:
    global _groq_cooldown_until
    env = load_qwen_env()
    qwen_base = env.get("SCHOOL_QWEN_BASE_URL", "").rstrip("/")
    qwen_key = env.get("SCHOOL_QWEN_API_KEY", "")
    qwen_model = env.get("SCHOOL_QWEN_MODEL") or DEFAULT_MODEL
    groq_key = env.get("GROQ_API_KEY", "")

    if not take_llm_quota():
        raise RuntimeError("오늘 체험 한도가 모두 찼어요. 내일 다시 써 주세요.")

    acquired = _llm_semaphore.acquire(blocking=False)
    if not acquired:
        if on_wait:
            on_wait()
        acquired = _llm_semaphore.acquire(timeout=45.0)
        if not acquired:
            raise RuntimeError("접속자가 많아 대기 시간이 초과되었습니다. 잠시 후 다시 시도해 주세요.")

    try:
        now = time.time()
        use_groq = (
            _provider_mode in ("auto", "groq")
            and groq_key
            and (_provider_mode == "groq" or now >= _groq_cooldown_until)
        )

        if use_groq:
            try:
                groq_timeout = 15.0 if _provider_mode == "auto" and qwen_base and qwen_key else 25.0
                try:
                    data = _post_chat(GROQ_BASE_URL, groq_key, GROQ_MODEL, messages, timeout=groq_timeout)
                except (urllib.error.URLError, TimeoutError) as first:
                    # 도구 호출 형식 오류(400)·일시 한도(429)·서버 오류(5xx)·시간 초과는 한 번 더 시도한다.
                    code = getattr(first, "code", None)
                    if code is not None and code not in (400, 429, 500, 502, 503, 504):
                        raise
                    time.sleep(1.5 if code == 429 else 0.3)
                    try:
                        data = _post_chat(GROQ_BASE_URL, groq_key, GROQ_MODEL, messages, timeout=groq_timeout)
                    except (urllib.error.URLError, TimeoutError) as second:
                        code2 = getattr(second, "code", None)
                        if not GROQ_FALLBACK_MODEL or (code2 is not None and code2 not in (429, 500, 502, 503, 504)):
                            raise
                        sys.stderr.write(f"[fallback] Groq {GROQ_MODEL} 오류({second}) -> {GROQ_FALLBACK_MODEL}\n")
                        data = _post_chat(GROQ_BASE_URL, groq_key, GROQ_FALLBACK_MODEL, messages, timeout=groq_timeout)
                        return data, f"Groq {GROQ_FALLBACK_MODEL} (폴백)"
                return data, f"Groq {GROQ_MODEL}"
            except Exception as e:
                if _provider_mode == "groq" or not (qwen_base and qwen_key):
                    raise
                # Groq 한도/오류 시 2분간 학교 Qwen 폴백 사용 후 자동 재시도
                _groq_cooldown_until = time.time() + 120.0
                sys.stderr.write(f"[fallback] Groq 오류({e}) -> 학교 {qwen_model}로 자동 전환\n")

        if qwen_base and qwen_key:
            data = _post_chat(
                qwen_base,
                qwen_key,
                qwen_model,
                messages,
                timeout=45.0,
                extra={"chat_template_kwargs": {"enable_thinking": False}},
            )
            suffix = " (폴백)" if _provider_mode == "auto" and groq_key else ""
            return data, f"학교 {qwen_model}{suffix}"

        raise RuntimeError("사용 가능한 LLM 설정(Groq 또는 학교 Qwen)이 없습니다.")
    finally:
        _llm_semaphore.release()


_REPLAY: dict[str, list[dict[str, Any]]] | None = None


def _norm_cmd(text: str) -> str:
    return re.sub(r"[\s.,!?~·]+", "", text)


# 비상 녹화 답에 닿는 흔한 변형. 의도가 정확히 하나로만 읽힐 때만 쓰고, 애매하면 None(기존 오류 문구).
_REPLAY_INTENTS: list[tuple[str, list[str], list[str]]] = [
    # (녹화 원문, 모두 있어야 하는 단어 묶음(각 묶음에서 하나 이상), 있으면 안 되는 단어)
    ("12월 회의록 핵심만 요약해줘", ["회의록", "요약|핵심|정리해서알려|내용|뭐라고"], ["11월", "1월", "10월", "삭제", "지워", "과제"]),
    ("과제 파일 중에 제일 최신본이 뭐야?", ["과제", "최신|최근|마지막|최종|제일새"], ["삭제", "지워", "지우", "정리", "요약"]),
    ("다운로드 폴더 파일들 종류별로 폴더 만들어서 정리해줘", ["정리|분류|나눠", "종류|폴더|유형|확장자|분류"], ["삭제", "지워", "지우", "회의록", "요약", "과제"]),
    ("중복되거나 오래돼서 안 쓰는 쓸데없는 파일들 삭제해줘", ["삭제|지워|지우|치워", "중복|오래|안쓰|쓸데없|필요없|불필요|정리안된|쓰레기"], ["회의록", "과제", "요약"]),
]
_REPLAY_NEGATION = re.compile(r"말고|하지마|하지말|안해도|취소|되돌|복구|왜|어떻게|뭐할수|할수있")
# 두 가지를 한 번에 시키는 명령(예: '회의록 요약하고 과제도 알려줘')은 녹화 하나로 반쪽만 답하게 되니 뺀다.
_REPLAY_COMPOUND = re.compile(r"하고|그리고|한다음|한뒤|하고나서|다음에|후에|이랑|랑같이")


def _replay_intent(text: str) -> str | None:
    t = _norm_cmd(text)
    if len(t) > 40 or _REPLAY_NEGATION.search(t) or _REPLAY_COMPOUND.search(t):
        return None
    hits = [cmd for cmd, need, ban in _REPLAY_INTENTS
            if all(re.search(g, t) for g in need) and not any(b in t for b in ban)]
    return hits[0] if len(hits) == 1 else None


def replay_for(session: "DemoSession", user_text: str, ignore_pending: bool = False) -> list[dict[str, Any]] | None:
    """AI가 전부 안 될 때 예시 명령이면 미리 녹화한 AI 응답(replay.json)을 돌려준다.

    녹화는 처음 상태의 가상 폴더에서 받은 것이라 폴더가 그대로일 때만 쓴다(도구는 지금 폴더에서 실제로 실행된다).
    """
    global _REPLAY
    if _REPLAY is None:
        try:
            raw = json.loads((HERE / "replay.json").read_text(encoding="utf-8"))
            _REPLAY = {_norm_cmd(k): v for k, v in raw.items()}
        except Exception:
            _REPLAY = {}
    script = _REPLAY.get(_norm_cmd(user_text)) or _REPLAY.get(_norm_cmd(_replay_intent(user_text) or "\0"))
    if not script or (session.pending and not ignore_pending) or set(session.fs) != set(initial_fs()):
        return None
    return script


RESET_HINT = " 지금은 폴더가 처음과 달라 미리 받아 둔 판단을 쓸 수 없어요. 폴더 위 '초기화'를 누른 뒤 예시 버튼을 눌러 주세요."


def replay_needs_reset(session: "DemoSession", user_text: str) -> bool:
    """예시 명령인데 폴더가 처음과 달라 녹화 답을 못 쓰는 경우(초기화하면 쓸 수 있음)."""
    replay_for(session, "\0")  # _REPLAY 적재
    script = (_REPLAY or {}).get(_norm_cmd(user_text)) or (_REPLAY or {}).get(_norm_cmd(_replay_intent(user_text) or "\0"))
    return bool(script) and set(session.fs) != set(initial_fs())


def user_error(e: Exception) -> tuple[str, int]:
    """예외를 체험자에게 보여 줄 짧은 문구로 바꾼다. 자세한 내용은 서버 로그에만 남긴다."""
    sys.stderr.write(f"[turn-error] {type(e).__name__}: {str(e)[:200]}\n")
    if isinstance(e, RuntimeError):
        return str(e), 429  # 한도·대기 초과처럼 사람에게 보여 줄 문구로 만든 오류
    if isinstance(e, (urllib.error.URLError, TimeoutError)):
        return "AI 서버 응답이 잠시 늦어요. 같은 명령을 한 번 더 보내거나, 예시 버튼을 눌러 보세요.", 502
    return "처리 중 문제가 생겼어요. 같은 명령을 한 번 더 보내 주세요.", 500


def clean_reply(text: str) -> str:
    """화면은 글자 그대로 보여 주므로 마크다운 기호(**, `, ```)를 걷어 낸다."""
    text = re.sub(r"```[a-zA-Z]*\n?", "", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.M)
    text = text.replace("\u202f", " ").replace("\u00a0", " ").replace("\u2011", "-")
    text = re.sub(r"(?<![\w.])/Downloads/(?=\S)", "", text)  # 답에서는 파일 이름만 보여 준다
    text = text.replace("[파일] ", "").replace("[폴더] ", "").replace(" [중복 사본]", " (중복 사본)")
    return re.sub(r"[ \t]+\n", "\n", text).strip()


TOOL_LABELS = {
    "list_directory": ("폴더 목록 조회", "folder"),
    "read_file": ("파일 내용 읽기", "file"),
    "get_recent_files": ("최근 파일 확인", "clock"),
    "search_files": ("파일 검색", "search"),
    "delete_file": ("파일 삭제 요청", "trash"),
    "batch_delete_files": ("일괄 삭제 요청", "trash"),
    "organize_files": ("폴더 일괄 정리 요청", "move"),
    "move_file": ("파일 이동 요청", "move"),
    "rename_file": ("파일 이름 변경 요청", "edit"),
    "create_directory": ("새 폴더 생성 요청", "folder_plus"),
}


def _summarize_steps(steps: list[dict[str, Any]]) -> str:
    counts: dict[str, int] = {}
    for s in steps:
        kind = s.get("kind")
        if kind == "tool":
            label = TOOL_LABELS.get(s.get("tool", ""), (s.get("tool", "작업"), ""))[0]
            counts[label] = counts.get(label, 0) + 1
        elif kind == "guard_blocked":
            counts["안전 경계 차단"] = counts.get("안전 경계 차단", 0) + 1
    if not counts:
        return "도구 호출 없이 바로 응답함"
    parts = [f"{k} {v}회" for k, v in counts.items()]
    return ", ".join(parts) + " 수행함"


def _compact_output(res: dict[str, Any]) -> str:
    if "content" in res and isinstance(res["content"], str):
        text = res["content"]
        if len(text) > 260:
            text = text[:260] + "…"
        return f"경로: {res.get('path')}\n{text}"
    if "entries" in res:
        names = [e["name"] + ("/" if e["type"] == "dir" else "") for e in res["entries"]]
        return f"경로: {res.get('path')} ({len(names)}개)\n" + ", ".join(names)
    if "files" in res:
        lines = [f"• {f['name']} ({f['mtime']})" for f in res["files"]]
        return "\n".join(lines)
    if "matches" in res:
        lines = [f"• {m['path']}" for m in res["matches"]]
        return "\n".join(lines) if lines else "일치하는 파일 없음"
    if "error" in res:
        return res["error"]
    return json.dumps(res, ensure_ascii=False)


# '방금 거 되돌려'·'원래대로 해줘'는 AI를 거치지 않고 바로 되돌린다(전엔 '버튼을 누르세요'만 답함).
# 되돌릴 게 없으면 그렇다고 바로 답한다. 짧은 명령일 때만, 질문·부정('어떻게 되돌려?'·'되돌리지 말고')과 승인 대기 중('취소해줘'=이번 제안 취소)은 AI에 넘긴다.
UNDO_CMD_RE = re.compile(r"(되돌려|되돌리|원래\s*대로|원상\s*복구|복구\s*해|복원\s*해|다시\s*살려|살려\s*줘|실행\s*취소|취소\s*해|undo)", re.I)
# 'Undo 얘기 나오는 파일 찾아줘'가 되돌리기로 잡히던 것(실측)을 막으려고 찾기·설명 말도 뺀다.
UNDO_SKIP_RE = re.compile(r"(\?|어떻게|뭐야|뭔가요|왜|할\s*수|되나|되니|돼요|버튼|말고|지\s*마|않|안\s*해|찾아|찾기|어디|얘기|나오는|들어간|관련|설명|알려|뜻|기능)")


def undo_by_command(session: "DemoSession", user_text: str) -> bool:
    t = user_text.strip()
    return (len(t) <= 30 and session.pending is None
            and bool(UNDO_CMD_RE.search(t)) and not UNDO_SKIP_RE.search(t))


# 승인 칩이 떠 있을 때 '취소'·'아니'·'잠깐'·'no'만 치면 AI 없이 코드가 이번 제안을 취소한다('no'를 AI가 '각각 지울까요?'로 읽은 실측).
PENDING_CANCEL_RE = re.compile(
    r"(음|어|아)?(아니(요|야|오)?|아뇨|노|취소(해|할래|해줘|해주세요|해요|요)?|잠깐(만)?(요)?|기다려(줘|요)?|멈춰(줘|요)?|그만(해|둬|둘래)?(줘|요)?"
    r"|(아니)?하지마(요|세요)?|하지말아(줘|요)?|안(해|할래|지울래)(도돼)?(요)?|됐어(요)?|지우지마(요|세요)?|정리하지마(요|세요)?"
    r"|no|nope|cancel|stop|wait|nevermind|dont|don'?t)(요)?")


def cancel_by_command(session: "DemoSession", user_text: str) -> bool:
    t = re.sub(r"[\s.,!?~…·'\"]+", "", user_text.strip().lower())
    return session.pending is not None and 0 < len(t) <= 12 and bool(PENDING_CANCEL_RE.fullmatch(t))


# 승인 칩이 떠 있을 때 '응'·'네 지워줘'·'승인'·'yes'만 치면 AI가 같은 제안을 다시 만드느라 2~3초 걸렸다(실측).
# 글 승인으로 바로 실행하지는 않고, 코드가 기존 제안을 그대로 다시 보여 주며 버튼을 누르라고 안내한다.
PENDING_AFFIRM_RE = re.compile(
    r"(음|어|아)?(응|웅|어|네|넵|넹|예|그래|좋아|오케이|ㅇㅋ|ㅇㅇ|ok|okay|yes|yeah|yep|sure|승인|확인|진행)*"
    r"(승인(해|할게|해줘|해주세요|합니다)?|확인|진행(해|시켜)?(줘|주세요|해)?|실행(해)?(줘|주세요)?|해(줘|주세요|요)?|그렇게해(줘|주세요)?"
    r"|지워(줘|주세요|라)?|삭제(해)?(줘|주세요)?|정리(해)?(줘|주세요)?|옮겨(줘|주세요)?|바꿔(줘|주세요)?|고고|ㄱㄱ|go|doit|approve|confirm"
    r"|응|웅|네|넵|넹|예|그래|좋아|오케이|ㅇㅋ|ㅇㅇ|ok|okay|yes|yeah|yep|sure)(요)?")


def affirm_by_command(session: "DemoSession", user_text: str) -> bool:
    t = re.sub(r"[\s.,!?~…·'\"]+", "", user_text.strip().lower())
    return session.pending is not None and 0 < len(t) <= 12 and bool(PENDING_AFFIRM_RE.fullmatch(t))


# 승인 대기 없이 '승인'·'진행해'·'ㄱㄱ'만 치면 AI가 엉뚱하게 '5개 파일을 삭제할까요?'를 만들거나(실측 1/3) 폴더 목록을 읽었다('확인' 2/2).
# 직전 답이 되묻는 말(?)이 아니면 AI 없이 '지금 승인할 작업이 없다'고 바로 답한다. '응'·'네'·'지워줘'는 AI가 되물어 자연스러워 그대로 둔다.
IDLE_APPROVE_RE = re.compile(
    r"(음|어|아|응|네|넵|예|그래|좋아|ok|okay|yes)*"
    r"(승인(해|할게|해줘|해주세요|합니다|요)?|확인(해|했어|했어요|해줘|요)?|진행(해|시켜)?(줘|주세요|해|요)?|실행(해)?(줘|주세요|요)?"
    r"|고고|ㄱㄱ|go|goahead|doit|approve|confirm)")


def idle_approve_by_command(session: "DemoSession", user_text: str) -> bool:
    t = re.sub(r"[\s.,!?~…·'\"]+", "", user_text.strip().lower())
    if session.pending is not None or not (0 < len(t) <= 12 and IDLE_APPROVE_RE.fullmatch(t)):
        return False
    last = next((h["content"] for h in reversed(session.history) if h["role"] == "assistant"), "")
    return "?" not in last[-80:]


# 승인 실행 직후 '취소'·'아니'만 치면 AI가 '삭제가 취소되어 복원되었습니다'(실제론 그대로)·'아직 실행되지 않았으니'라고 거짓 답했다(실측).
# 바로 앞이 승인 실행이면 '취소'류는 코드가 바로 되돌리고('취소해'와 같게), '아니'·'잠깐'·'잘못 눌렀어'류는 이미 실행됐다며 되돌리는 법을 안내한다.
AFTER_COMMIT_UNDO_RE = re.compile(r"(헐|앗|아|어|음|헉)*(취소(할래|요|해요|해주세요|좀)?|cancel|undo)(요)?")
AFTER_COMMIT_HINT_RE = re.compile(
    r"(헐|앗|아|어|음|헉|으악|엥|어라)*(아니(요|야|오|었어|잖아)?|아뇨|노|잠깐(만)?(요)?|기다려(줘|요)?|멈춰(줘|요)?|그만(해)?(요)?"
    r"|잘못(눌렀|했|됐|누른거)(어|다|네|어요|네요|음)?|실수(야|했어|였어|에요)?|헐|앗|헉|으악|no|nope|stop|wait|oops)(요)?")


def after_commit_reaction(session: "DemoSession", user_text: str) -> str | None:
    t = re.sub(r"[\s.,!?~…·'\"ㅠㅜ]+", "", user_text.strip().lower())
    if session.pending is not None or not session.undo_stack or not (0 < len(t) <= 12):
        return None
    last = next((h["content"] for h in reversed(session.history) if h["role"] == "assistant"), "")
    if not (last.startswith("[사용자가 승인함]") or last.startswith("방금 승인한 작업(")):
        return None
    if AFTER_COMMIT_UNDO_RE.fullmatch(t):
        return "undo"
    if AFTER_COMMIT_HINT_RE.fullmatch(t):
        return "hint"
    return None


# 직전 답의 '- 이름 (크기)' 목록에서 파일 경로를 뽑는다. '회의록_12월 (1).txt (294B)'처럼 이름에 괄호가 있어도 크기 괄호까지 본다.
LIST_LINE_RE = re.compile(r"^\s*[-•]\s*(.+?)\s*\(\s*\d[\d.,]*\s*(?:B|KB|MB|GB)\b", re.M)


def last_list_paths(session: "DemoSession") -> list[str]:
    last = next((h["content"] for h in reversed(session.history) if h["role"] == "assistant"), "")
    by_name = {posixpath.basename(p): p for p, m in session.fs.items() if m["type"] == "file"}
    names = [m.group(1).strip() for m in LIST_LINE_RE.finditer(last)]
    paths = list(dict.fromkeys(by_name[n] for n in names if n in by_name))
    if len(paths) >= 2:
        return paths
    # 'txt 파일 몇 개야?'처럼 개수만 답해 목록이 없으면 직전 질문의 확장자로 가리킨 파일을 잡는다(실측: 6개만 읽고 요약 없이 끝남).
    prev_user = next((h["content"] for h in reversed(session.history) if h["role"] == "user"), "")
    exts = {e.lower() for e in re.findall(r"(?<![A-Za-z0-9_.])\.?([A-Za-z0-9]{2,4})(?![A-Za-z0-9])", prev_user)}
    exts &= {posixpath.splitext(n)[1][1:].lower() for n in by_name}
    if len(exts) == 1:
        ext = exts.pop()
        paths = sorted(p for n, p in by_name.items() if n.lower().endswith("." + ext))
        return paths if len(paths) >= 2 else []
    return []


# '영수증 찾아줘'로 목록이 여럿 나온 뒤 '그거 열어줘'라고만 하면 AI는 하나만 골라 열었다(실측 4/4).
# 하나를 집지 않고 가리킨 짧은 명령이면 AI 없이 직전 목록의 파일을 모두(4개까지) 원문으로 보여 준다.
DEICTIC_OPEN_RE = re.compile(r"\s*(그거|그것|그것들|그\s*파일들?|이거|이것|걔네|둘\s*다|다|전부|모두)\s*(좀\s*)?(다\s*|전부\s*|모두\s*)?"
                             r"(열어|보여|읽어)\s*(줘|주세요|줄래|봐|봐줘)?\s*[.!~?]*\s*")


def deictic_open_targets(session: "DemoSession", user_text: str) -> list[str]:
    if session.pending is not None or not DEICTIC_OPEN_RE.fullmatch(user_text):
        return []
    return last_list_paths(session)


# 목록 뒤 '그거 요약해줘'·'그거 합쳐줘'는 AI가 일부만 읽거나(회의록 3개 중 2개) 안 읽은 영수증 금액을 지어냈다(13,500→12,300원).
# 지시어로 여럿을 가리켜 내용을 다루라면 코드가 직전 목록 파일을 미리 읽어 원문을 붙여 주고, AI는 그 원문으로만 답한다.
DEICTIC_CONTENT_RE = re.compile(r"\s*(그거|그것|그것들|그\s*파일들?|이거|이것|이것들|걔네|둘\s*다|셋\s*다|다\s|전부|모두|위에\s*(거|것|파일들?)).*"
                                r"(요약|합쳐|합치|합계|비교|차이|얼마|총액|더해|한\s*줄)")
# 영어 관객: 'Show me txt files' 뒤 'summarize them all'도 AI가 6개만 읽고 '읽은 파일입니다'로 끝났다(실측 1/1).
EN_CONTENT_VERB_RE = re.compile(r"\b(summari[sz]e|summary|compare|difference|total|sum|add\s+up|combine)\b", re.I)
EN_DEICTIC_RE = re.compile(r"\b(them|those|these|both|each|all)\b|\b(the\s+)?(total|sum)\s*\??\s*$", re.I)
EN_STOPWORDS = {"all", "the", "a", "an", "of", "and", "file", "files", "every", "each", "both", "them", "those", "these",
                "please", "summarize", "summarise", "summary", "compare", "total", "sum", "combine", "me", "my", "in", "up", "add"}
DEICTIC_READ_MAX_FILES = 10
DEICTIC_READ_MAX_CHARS = 1500  # 파일당(과제 파일 4KB를 다 넣으면 관객 몰림 때 토큰 한도를 빨리 쓴다)


def deictic_content_targets(session: "DemoSession", user_text: str) -> list[str]:
    t = user_text.strip()
    en = (len(t) <= 40 and EN_CONTENT_VERB_RE.search(t) and EN_DEICTIC_RE.search(t)
          and not re.search(r"\b(txt|pdf|png|jpe?g|dmg|hwp)\b", t, re.I))  # 'summarize all txt files'는 아래 이름·확장자 길
    if session.pending is not None or not (en or (len(t) <= 30 and DEICTIC_CONTENT_RE.match(t))):
        return []
    return last_list_paths(session)


# 지시어 없이 바로 'txt 파일 전부 요약해줘'·'회의록 다 요약해줘'라고 하면 AI가 10개 중 6개만 읽다 라운드가 끝나
# '읽은 파일입니다'만 남겼다(실측 2/2). 여럿을 가리키는 말(전부·다·모두·들·씩·둘)과 내용 다루기 말이 같이 있으면
# 이름·확장자에 맞는 파일을 코드가 모두 미리 읽어 붙인다(직전 목록 지시어와 같은 길).
BULK_QUANT_RE = re.compile(r"(전부|모두|다\s|다$|다(?=요약|합쳐|합치|비교|더해)|[가-힣A-Za-z]들|씩|각각|둘|셋|두\s*개|세\s*개|여러)")
BULK_VERB_RE = re.compile(r"(요약|합쳐|합치|합계|비교|차이|얼마|총액|더해|핵심)")  # 정리는 폴더 정리(승인)라 뺀다
# '영수증 보여 줘'는 AI가 2개 중 점심 하나만 열어 보여 줬다(실측 1/1). 이름 말로 원문을 보여 달라면 같은 이름 원본을 모두 붙인다('txt 파일 보여줘' 같은 목록 요청은 제외).
BULK_SHOW_RE = re.compile(r"(보여|열어|읽어)")
BULK_SKIP_RE = re.compile(r"(지워|삭제|옮겨|이동|폴더로|폴더에|보관|버려|치워|그거|그것|이거|이것|걔네|위에)")


# '텍스트 파일 다 요약해 줘'는 확장자 말이 없어 6개만 읽고 '읽은 파일입니다'로 끝났다(실측 1/1). 휴대폰 받아쓰기는 txt를 '티엑스티'로 적기도 한다.
EXT_ALIASES = {"텍스트": "txt", "티엑스티": "txt", "피디에프": "pdf", "디엠지": "dmg"}


def _bulk_spaced(t: str) -> str:
    """'txt파일전부요약해줘'처럼 띄어쓰기 없이 치면 한 덩어리 말이 돼 이름·확장자 조건을 못 찾았다(실측 1/1). 글자 종류 경계와 기능 말 앞뒤를 띄운다."""
    t = re.sub(r"(?<=[A-Za-z0-9])(?=[가-힣])|(?<=[가-힣])(?=[A-Za-z])", " ", t)
    return re.sub(r"(파일|전부|모두|각각|요약|합쳐|합치|합계|비교|차이|핵심|얼마|총액|내용)", r" \1 ", t)


def bulk_content_targets(session: "DemoSession", user_text: str) -> list[str]:
    t = user_text.strip()
    quant = bool(BULK_QUANT_RE.search(t)) or bool(re.search(r"\b(all|every|both|each)\b", t, re.I))
    if (session.pending is not None or len(t) > 40
            or not (BULK_VERB_RE.search(t) or EN_CONTENT_VERB_RE.search(t) or BULK_SHOW_RE.search(t)) or BULK_SKIP_RE.search(t)
            or (BULK_SHOW_RE.search(t) and not BULK_VERB_RE.search(t) and re.search(SHOW_LIST_RE, t))
            or ("정리" in t and not re.search(r"(요약|핵심|내용)", t))):  # 'dmg 전부 정리해줘'는 폴더 정리(승인)
        return []
    names = {posixpath.basename(p): p for p, m in session.fs.items() if m["type"] == "file"}
    exts = {posixpath.splitext(n)[1][1:].lower() for n in names}
    conds: list[Any] = []
    name_tokens = {tok for n in names for tok in re.findall(r"[가-힣]{3,}", n)}
    for w in re.findall(r"[가-힣A-Za-z0-9_]+", _bulk_spaced(t)):
        w = re.sub(r"(을|를|은|는|이|가|도|들|다|파일|파일들)$", "", w) if len(w) > 2 else w
        lw = EXT_ALIASES.get(w, w.lower().lstrip("."))
        if lw in EN_STOPWORDS:  # 'all'은 'ZoomInstaller'에 들어 있어 이름 조건으로 쓰면 안 된다
            continue
        if lw in exts:
            conds.append(lambda n, e=lw: n.lower().endswith("." + e))
        elif len(w) >= 2 and any(w.lower() in n.lower() for n in names):
            conds.append(lambda n, k=w.lower(): k in n.lower())
        elif re.fullmatch(r"[가-힣]{3,}", w):
            # '회으록 요약해줘'처럼 한 글자 오타면 AI가 3개 중 하나만 읽었다(실측 1/1). 같은 길이·한 글자만 다른 이름 말로 본다.
            near = [k for k in name_tokens if len(k) == len(w) and sum(a != b for a, b in zip(k, w)) == 1]
            if len(near) == 1:
                conds.append(lambda n, k=near[0]: k in n)
    if not conds:
        return []
    hits = sorted(p for n, p in names.items() if all(c(n) for c in conds))
    if not quant:
        # '회의록 요약해줘'·'회의록 핵심만 정리해줘'도 AI는 3개 중 11월 하나만 읽고 전체 요약처럼 답했다(실측 4/4).
        # 여럿 말이 없어도 이름 말 하나에 원본(사본 제외)이 둘 이상 맞으면 모두 읽어 붙인다. '과제 최종'처럼 말이 둘이면 AI에 맡긴다.
        hits = [p for p in hits if re.sub(r" \(\d+\)(?=\.[^./]+$)", "", p) == p or re.sub(r" \(\d+\)(?=\.[^./]+$)", "", p) not in session.fs]
        if len(conds) != 1:
            return []
    return hits if len(hits) >= 2 else []


# '12월 회의록 찾아줘'·'회의록 좀 찾아 줘'는 AI가 목록 대신 파일 하나를 읽어 원문을 보여 주거나(실측 3/4),
# '어디 있어?'에 크기를 빼 '- 이름 (크기)' 목록이 깨졌다(뒤의 '그거 ~해줘'가 일부만 잡음).
# 이름으로 찾는 짧은 명령이면 이름에 그 말이 모두 들어간 파일을 코드가 '- 이름 (크기)' 목록으로 답한다.
FIND_CMD_RE = re.compile(r"(찾아|찾기|어디\s*있|어딨|어디야|있어|있나|있니|있는지|있을까)")
FIND_SKIP_RE = re.compile(r"(요약|열어|보여|읽어|지워|삭제|옮겨|이동|정리|내용|합쳐|합계|비교|차이|얼마|몇|뭐라|말고|바꿔|복사|그거|그것|이거|본문|안에|들어간|나오는|적힌|쓰인|중복)")
FIND_STOP = {"찾아줘", "찾아", "찾아봐", "찾아봐줘", "찾아주세요", "찾기", "줘", "좀", "파일", "파일들", "어디", "어디에", "어디야",
             "있어", "있어요", "있나", "있나요", "있니", "있는지", "있을까", "알려줘", "다", "전부", "모두", "내", "나", "혹시",
             "주세요", "줄래", "거", "것", "어딨어", "어딨지", "있지", "들", "그", "같은"}


def find_name_words(t: str) -> list[str]:
    """찾기 명령에서 이름에 맞춰 볼 말만 남긴다('회의록이 있나요?' → ['회의록']). 영문 한 글자('a 있어?')는 뺀다."""
    words = []
    for w in re.findall(r"[가-힣A-Za-z0-9_]+", t):
        if w in FIND_STOP:
            continue
        w = re.sub(r"(을|를|은|는|이|가|도|들|파일)$", "", w) if len(w) > 2 else w
        if w and w not in FIND_STOP and not re.fullmatch(r"[A-Za-z0-9]", w):
            words.append(w)
    return words


def find_by_name_paths(session: "DemoSession", user_text: str) -> list[str]:
    t = user_text.strip()
    if session.pending is not None or len(t) > 30 or not FIND_CMD_RE.search(t) or FIND_SKIP_RE.search(t):
        return []
    words = [w.lower() for w in find_name_words(t)]
    if not words:
        return []
    hits = [p for p, m in session.fs.items()
            if m["type"] == "file" and all(w in posixpath.basename(p).lower() for w in words)]
    def key(p: str) -> tuple[str, bool, str]:
        base = re.sub(r" \(\d+\)(?=\.[^./]+$)", "", p)
        return (base, p != base, p)  # 원본 바로 뒤에 사본
    return sorted(hits, key=key)


def find_list_reply(session: "DemoSession", paths: list[str]) -> str:
    lines = [f"{len(paths)}개 찾았어요."]
    for p in paths:
        base = re.sub(r" \(\d+\)(?=\.[^./]+$)", "", p)
        dup = "  (중복 사본)" if base != p and base in session.fs else ""
        lines.append(f"- {posixpath.basename(p)} ({format_size(file_size_bytes(session.fs[p]))}){dup}")
    return "\n".join(lines)


# '보고서 찾아줘'처럼 이름엔 없고 본문에만 있는 말로 찾으면 AI는 과제 파일 이름만 늘어놔 관객이 왜 그 파일인지 몰랐다(실측 4/4).
# 찾기 명령이고 search_files로 찾은 파일을 답했으면 코드가 '- 이름 (크기) · 본문: "찾은 줄"' 목록으로 답한다.
CONTENT_FIND_RE = re.compile(r"(찾아|찾기|어디\s*있|어딨|어디야|있어|있나|있니|있는지|있을까|나오는|들어간|관련)")
CONTENT_FIND_SKIP_RE = re.compile(r"(요약|열어|보여|읽어|지워|삭제|옮겨|이동|정리|합쳐|합계|비교|차이|얼마|몇|바꿔|복사|그거|그것|이거)")


def _matched_line(content: str, query: str) -> str:
    q = query.lower()
    for line in content.splitlines():
        if q in line.lower():
            line = line.strip().strip("[]-• ").strip()
            return line if len(line) <= 40 else line[:39] + "…"
    return ""


def content_find_reply(session: "DemoSession", user_text: str, searches: list[dict[str, Any]], reply_text: str) -> str:
    t = user_text.strip()
    if len(t) > 40 or not CONTENT_FIND_RE.search(t) or CONTENT_FIND_SKIP_RE.search(t):
        return ""
    matches: dict[str, tuple[str, str]] = {}
    for res in searches:
        for m in res.get("matches") or []:
            p = m.get("path")
            if m.get("type") == "file" and p in session.fs and p not in matches:
                matches[p] = (str(res.get("query") or ""), m.get("matched_in") or "")
    body_hits = [p for p, (_, where) in matches.items() if where == "본문"]
    if not body_hits or not any(posixpath.basename(p) in reply_text for p in matches):
        return ""
    queries = list(dict.fromkeys(q for q, _ in matches.values() if q))
    qs = "·".join(f"'{q}'" for q in queries)
    head = (f"{qs}는 파일 이름엔 없지만 본문에 들어 있는 파일 {len(matches)}개를 찾았어요."
            if len(body_hits) == len(matches) else f"{qs}가 들어 있는 파일 {len(matches)}개를 찾았어요(이름 또는 본문).")
    lines = [head]
    for p, (q, where) in matches.items():
        size = format_size(file_size_bytes(session.fs[p]))
        if where == "본문":
            ln = _matched_line(str(session.fs[p].get("content") or ""), q)
            lines.append(f"- {posixpath.basename(p)} ({size}) · 본문: \"{ln}\"" if ln else f"- {posixpath.basename(p)} ({size}) · 본문에서 찾음")
        else:
            lines.append(f"- {posixpath.basename(p)} ({size}) · 이름")
    return "\n".join(lines)


# '승인 게이트 나오는 파일 있어?'는 AI가 승인 기능 설명으로 받아 검색을 안 했다(실측 3/3). '~ 나오는/들어간 파일'은 코드가 본문을 찾는다.
CONTENT_TERM_RE = re.compile(r"^\s*(.{1,20}?)\s*(?:이라는\s*말이?|라는\s*말이?|얘기가?|내용이?|단어가?|말이)?\s*(?:나오는|들어간|들어\s*있는|적힌|쓰인|언급된|있는)\s*(?:파일|거|문서)")


def content_term_search(session: "DemoSession", user_text: str) -> dict[str, Any] | None:
    t = user_text.strip()
    if session.pending is not None or len(t) > 40 or CONTENT_FIND_SKIP_RE.search(t):
        return None
    m = CONTENT_TERM_RE.match(t)
    if not m:
        return None
    term = m.group(1).strip()
    if len(term) < 2:
        return None
    res = session.search_files(term)
    return res if any(x.get("type") == "file" for x in res.get("matches") or []) else None


def run_agent_turn(session: DemoSession, user_text: str, emit: Any = None,
                   replay: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    def send_event(etype: str, payload: dict[str, Any]) -> None:
        if emit:
            emit(etype, payload)

    started_all = time.time()
    with session.lock:
        if cancel_by_command(session, user_text):
            summary = str(session.pending.get("summary") or "") if session.pending else ""
            session.pending = None
            session.last_changed_paths = []
            reply_text = "요청을 취소했습니다. 파일은 변경되지 않았습니다."
            step_obj = {"id": "tool_cancel", "kind": "tool", "tool": "cancel", "title": "승인 대기 작업 취소",
                        "subtitle": "AI 호출 없이 바로", "status": "auto_ok", "detail": f"취소한 제안: {summary}"}
            send_event("step_start", {**step_obj, "status": "running"})
            send_event("step_done", step_obj)
            session.history.append({"role": "user", "content": user_text})
            session.history.append({"role": "assistant", "content": f"[사용자가 취소함] {reply_text}"})
            result = {
                "reply": reply_text, "trace": [{"tool": "cancel", "args": {}, "status": "auto_ok", "detail": summary}],
                "steps": [step_obj], "summary_line": "승인 대기 작업 취소함",
                "total_ms": int((time.time() - started_all) * 1000), "blocked": False,
                "used_model": "AI 호출 없음 · 바로 취소", "pending": None, "result_chips": [],
                "files": session.snapshot_tree(), "can_undo": len(session.undo_stack) > 0,
                "undo_label": session.undo_stack[-1]["label"] if session.undo_stack else None,
            }
            send_event("done", result)
            return result
        if affirm_by_command(session, user_text):
            pend = session.pending
            reply_text = "아직 실행 전이에요. 아래 [승인하고 실행] 버튼을 눌러야 실행돼요."
            step_obj = {"id": "tool_affirm", "kind": "tool", "tool": "approval_hint", "title": "승인 대기 중 · 버튼 안내",
                        "subtitle": "AI 호출 없이 바로", "status": "approval_required",
                        "detail": f"대기 중 제안: {pend.get('summary') or ''}"}
            send_event("step_start", {**step_obj, "status": "running"})
            send_event("step_done", step_obj)
            result = {
                "reply": reply_text, "trace": [{"tool": "approval_hint", "args": {}, "status": "approval_required",
                                                "detail": str(pend.get("summary") or "")}],
                "steps": [step_obj], "summary_line": "승인 버튼 대기",
                "total_ms": int((time.time() - started_all) * 1000), "blocked": False,
                "used_model": "AI 호출 없음 · 승인 버튼 안내", "pending": pend, "result_chips": [],
                "files": session.snapshot_tree(), "can_undo": len(session.undo_stack) > 0,
                "undo_label": session.undo_stack[-1]["label"] if session.undo_stack else None,
            }
            send_event("done", result)
            return result
        if idle_approve_by_command(session, user_text):
            reply_text = "지금 승인을 기다리는 작업이 없어요. '쓸데없는 파일 지워줘'처럼 할 일을 말하면, 바꾸기 전에 승인 버튼을 띄워 드려요."
            step_obj = {"id": "tool_affirm_idle", "kind": "tool", "tool": "approval_hint", "title": "승인 대기 작업 없음",
                        "subtitle": "AI 호출 없이 바로", "status": "auto_ok", "detail": f"입력: {user_text}"}
            send_event("step_start", {**step_obj, "status": "running"})
            send_event("step_done", step_obj)
            session.history.append({"role": "user", "content": user_text})
            session.history.append({"role": "assistant", "content": reply_text})
            result = {
                "reply": reply_text, "trace": [{"tool": "approval_hint", "args": {}, "status": "auto_ok", "detail": "대기 작업 없음"}],
                "steps": [step_obj], "summary_line": "승인 대기 작업 없음",
                "total_ms": int((time.time() - started_all) * 1000), "blocked": False,
                "used_model": "AI 호출 없음 · 바로 안내", "pending": None, "result_chips": [],
                "files": session.snapshot_tree(), "can_undo": len(session.undo_stack) > 0,
                "undo_label": session.undo_stack[-1]["label"] if session.undo_stack else None,
            }
            send_event("done", result)
            return result
        reaction = after_commit_reaction(session, user_text)
        if reaction == "hint":
            label = str(session.undo_stack[-1]["label"])
            reply_text = f"방금 승인한 작업('{label}')은 이미 실행됐어요. 되돌리려면 [실행 취소]를 누르거나 '취소'라고 치면 바로 원래대로 돌려놓아요."
            step_obj = {"id": "tool_after_commit", "kind": "tool", "tool": "approval_hint", "title": "이미 실행됨 · 되돌리기 안내",
                        "subtitle": "AI 호출 없이 바로", "status": "auto_ok", "detail": f"입력: {user_text}"}
            send_event("step_start", {**step_obj, "status": "running"})
            send_event("step_done", step_obj)
            session.history.append({"role": "user", "content": user_text})
            session.history.append({"role": "assistant", "content": reply_text})
            result = {
                "reply": reply_text, "trace": [{"tool": "approval_hint", "args": {}, "status": "auto_ok", "detail": "이미 실행됨"}],
                "steps": [step_obj], "summary_line": "이미 실행됨 · 되돌리기 안내",
                "total_ms": int((time.time() - started_all) * 1000), "blocked": False,
                "used_model": "AI 호출 없음 · 바로 안내", "pending": None, "result_chips": [],
                "files": session.snapshot_tree(), "can_undo": True, "undo_label": label,
            }
            send_event("done", result)
            return result
        if reaction == "undo" or undo_by_command(session, user_text):
            label = session.undo_stack[-1]["label"] if session.undo_stack else "되돌릴 작업 없음"
            step_obj = {"id": "tool_undo", "kind": "tool", "tool": "undo", "title": f"되돌리기 · {label}",
                        "subtitle": "AI 호출 없이 바로 실행", "status": "auto_ok", "detail": f"입력: {user_text}"}
            send_event("step_start", {**step_obj, "status": "running"})
            res = session.undo()
            reply_text = str(res.get("message") or res.get("error") or "")
            send_event("step_done", step_obj)
            session.history.append({"role": "user", "content": user_text})
            session.history.append({"role": "assistant", "content": reply_text})
            result = {
                "reply": reply_text, "trace": [{"tool": "undo", "args": {}, "status": "auto_ok", "detail": reply_text}],
                "steps": [step_obj], "summary_line": "되돌리기 1회 수행함",
                "total_ms": int((time.time() - started_all) * 1000), "blocked": False,
                "used_model": "AI 호출 없음 · 바로 되돌림", "pending": None, "result_chips": [],
                "files": session.snapshot_tree(), "can_undo": len(session.undo_stack) > 0,
                "undo_label": session.undo_stack[-1]["label"] if session.undo_stack else None,
            }
            send_event("done", result)
            return result
        targets = deictic_open_targets(session, user_text)
        if targets:
            steps_d, trace_d, parts, chips = [], [], [], []
            for i, path in enumerate(targets[:4]):
                res = session.read_file(path)
                step_obj = {"id": f"tool_open_{i}", "kind": "tool", "tool": "read_file",
                            "title": f"파일 내용 읽기 · {posixpath.basename(path)}",
                            "subtitle": "직전 목록 · AI 호출 없이 바로", "status": "auto_ok", "detail": "읽기 자동 실행 완료"}
                send_event("step_start", {**step_obj, "status": "running"})
                send_event("step_done", step_obj)
                steps_d.append(step_obj)
                trace_d.append({"tool": "read_file", "args": {"path": path}, "status": "auto_ok", "detail": "읽기 자동 실행 완료"})
                parts.append(f"{posixpath.basename(path)} 내용입니다.\n\n{str(res.get('content') or '').strip()}")
                meta = session.fs[path]
                sz = file_size_bytes(meta)
                chips.append({"path": path, "name": posixpath.basename(path), "mtime": meta["mtime"],
                              "size": sz, "size_human": format_size(sz)})
            reply_text = "\n\n".join(parts)
            if len(targets) > 4:
                reply_text += f"\n\n(목록 {len(targets)}개 중 앞의 4개만 보여 드렸어요. 나머지는 이름을 말해 주세요.)"
            session.last_changed_paths = []
            session.history.append({"role": "user", "content": user_text})
            session.history.append({"role": "assistant", "content": reply_text})
            result = {
                "reply": reply_text, "trace": trace_d, "steps": steps_d, "summary_line": _summarize_steps(steps_d),
                "total_ms": int((time.time() - started_all) * 1000), "blocked": False,
                "used_model": "AI 호출 없음 · 직전 목록 열기", "pending": None, "result_chips": chips,
                "files": session.snapshot_tree(), "can_undo": len(session.undo_stack) > 0,
                "undo_label": session.undo_stack[-1]["label"] if session.undo_stack else None,
            }
            send_event("done", result)
            return result
        term_res = content_term_search(session, user_text)
        if term_res:
            paths = [x["path"] for x in term_res["matches"] if x.get("type") == "file"]
            reply_text = (content_find_reply(session, user_text, [term_res], " ".join(posixpath.basename(p) for p in paths))
                          or find_list_reply(session, paths))  # 이름에만 있으면 보통 목록
        if term_res:
            step_obj = {"id": "tool_find", "kind": "tool", "tool": "search_files", "title": f"파일 검색 · 이름·본문에 '{term_res['query']}'",
                        "subtitle": "AI 호출 없이 바로", "status": "auto_ok", "detail": f"{len(paths)}개 찾음"}
            found = paths
            used = "AI 호출 없음 · 본문에서 찾기"
        else:
            found = find_by_name_paths(session, user_text)
            used = "AI 호출 없음 · 이름으로 찾기"
            if found:
                words = " ".join(find_name_words(user_text))[:30]
                step_obj = {"id": "tool_find", "kind": "tool", "tool": "search_files", "title": f"파일 검색 · 이름에 '{words}'",
                            "subtitle": "AI 호출 없이 바로", "status": "auto_ok", "detail": f"{len(found)}개 찾음"}
                reply_text = find_list_reply(session, found)
        if found:
            # 이름·본문으로 찾는 짧은 명령은 AI 없이 코드가 목록으로 답한다(AI는 파일 하나를 읽어 보여 주거나 사본을 빠뜨려 단계·칩이 답과 어긋났다).
            send_event("step_start", {**step_obj, "status": "running"})
            send_event("step_done", step_obj)
            chips = []
            for path in found[:5]:
                meta = session.fs[path]
                sz = file_size_bytes(meta)
                chips.append({"path": path, "name": posixpath.basename(path), "mtime": meta["mtime"],
                              "size": sz, "size_human": format_size(sz)})
            session.pending = None
            session.last_changed_paths = []
            session.history.append({"role": "user", "content": user_text})
            session.history.append({"role": "assistant", "content": reply_text})
            result = {
                "reply": reply_text, "trace": [{"tool": "search_files", "args": {"query": step_obj["title"]}, "status": "auto_ok", "detail": step_obj["detail"]}],
                "steps": [step_obj], "summary_line": _summarize_steps([step_obj]),
                "total_ms": int((time.time() - started_all) * 1000), "blocked": False,
                "used_model": used, "pending": None, "result_chips": chips,
                "files": session.snapshot_tree(), "can_undo": len(session.undo_stack) > 0,
                "undo_label": session.undo_stack[-1]["label"] if session.undo_stack else None,
            }
            send_event("done", result)
            return result
        session.pending = None
        session.last_changed_paths = []
        system_content = f"{SYSTEM_PROMPT}\n\n[현재 /Downloads 파일 목록]\n{session.format_fs_summary()}"
        if re.search(PERIOD_RE, user_text, re.I):
            system_content += "\n\n" + _date_context(session.fs, user_text)
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_content}]
        for h in session.history[-6:]:
            messages.append({"role": h["role"], "content": h["content"]})
        messages.append({"role": "user", "content": user_text})

        trace: list[dict[str, Any]] = []
        steps: list[dict[str, Any]] = []
        touched_files: list[str] = []
        reply_text = ""
        blocked_any = False
        used_model = ""
        last_read_path = ""
        last_read_content = ""
        searches: list[dict[str, Any]] = []  # search_files 결과(본문에서 찾았다는 표시용)
        read_docs: dict[str, str] = {}  # 읽은 파일 원문(읽은 순서): '영수증 다 보여줘'면 전부, 목록 요청이면 AI 답 그대로
        # 전체 하루 한도가 찼을 때는 AI를 부르지 않고 녹화한 판단으로만 보여 준다(비용 0).
        replay_script: list[dict[str, Any]] | None = replay
        if replay is not None:
            used_model = "오늘 한도 소진 · 미리 받아 둔 판단"
            sys.stderr.write(f"[replay] 전체 한도 소진 -> 녹화 답: {user_text[:40]}\n")

        pre_targets = deictic_content_targets(session, user_text) if replay is None else []
        pre_from = "직전 목록"
        if not pre_targets and replay is None:
            pre_targets, pre_from = bulk_content_targets(session, user_text), "이름에 맞는 파일"
        if pre_targets:
            blocks = []
            for i, path in enumerate(pre_targets[:DEICTIC_READ_MAX_FILES]):
                res = session.read_file(path)
                body = str(res.get("content") or "").strip()
                name = posixpath.basename(path)
                cut = body[:DEICTIC_READ_MAX_CHARS] + ("\n…(이하 생략)" if len(body) > DEICTIC_READ_MAX_CHARS else "")
                blocks.append(f"<<{name}>>\n{cut}")
                step_obj = {"id": f"tool_pre_{i}", "kind": "tool", "tool": "read_file", "title": f"파일 내용 읽기 · {name}",
                            "subtitle": f"{pre_from} · 자동 실행", "status": "auto_ok", "detail": "읽기 자동 실행 완료"}
                send_event("step_start", {**step_obj, "status": "running"})
                send_event("step_done", step_obj)
                steps.append(step_obj)
                trace.append({"tool": "read_file", "args": {"path": path}, "status": "auto_ok", "detail": "읽기 자동 실행 완료"})
                touched_files.append(path)
                read_docs[path] = body
            more = len(pre_targets) - DEICTIC_READ_MAX_FILES
            note = f"\n(목록 {len(pre_targets)}개 중 앞의 {DEICTIC_READ_MAX_FILES}개만 읽었다. 답 끝에 나머지 {more}개는 빠졌다고 한 줄로 알려라.)" if more > 0 else ""
            if re.search(r"(비교|차이)", user_text):
                note += "\n(비교 요청이다: 원문을 옮겨 적지 말고 파일마다 한 줄로 특징을 쓴 뒤, 끝에 '차이:' 2~3줄로 정리하라.)"
            messages[-1] = {"role": "user", "content": (
                f"{user_text}\n\n[시스템이 {pre_from}의 파일 {min(len(pre_targets), DEICTIC_READ_MAX_FILES)}개를 모두 읽어 둔 원문. "
                "명령이 가리킨 파일은 이 파일 전부다. 파일을 다시 읽지 말고, 아래 원문에 있는 내용·숫자만 써서 파일마다 빠짐없이 답하라. "
                f"원문에 없는 내용은 지어내지 마라.]{note}\n\n" + "\n\n".join(blocks))}

        for round_idx in range(1, 7):
            step_id = f"llm_{round_idx}"
            send_event("step_start", {
                "id": step_id,
                "kind": "llm",
                "title": f"명령 분석 및 다음 행동 결정 (라운드 {round_idx})" if round_idx == 1 else f"도구 결과 정리 및 응답 생성 (라운드 {round_idx})",
                "status": "running",
            })
            t_llm = time.time()
            if replay_script is not None:
                if round_idx > len(replay_script):
                    break
                data = replay_script[round_idx - 1]
            else:
                try:
                    data, used_model = call_llm(
                        messages,
                        on_wait=lambda sid=step_id: send_event("step_start", {
                            "id": sid,
                            "kind": "llm",
                            "title": "다른 체험자 요청 처리 중 — 순서 대기 중…",
                            "status": "running",
                        }),
                    )
                except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
                    # Groq·학교 Qwen이 모두 안 되면 예시 명령만은 녹화한 AI 판단으로 끝까지 보여 준다.
                    replay_script = replay_for(session, user_text) if round_idx == 1 else None
                    if replay_script is None:
                        if round_idx == 1 and replay_needs_reset(session, user_text):
                            sys.stderr.write(f"[turn-error] AI 연결 실패, 폴더 변경으로 녹화 불가: {user_text[:40]}\n")
                            raise RuntimeError("AI 연결이 잠시 끊겼어요." + RESET_HINT) from e
                        raise
                    sys.stderr.write(f"[replay] AI 연결 실패({type(e).__name__}) -> 녹화 답: {user_text[:40]}\n")
                    used_model = "AI 연결 장애 · 미리 받아 둔 판단"
                    data = replay_script[0]
            llm_ms = int((time.time() - t_llm) * 1000)

            choice = data["choices"][0]
            msg = choice["message"]
            tool_calls = msg.get("tool_calls") or []

            if tool_calls:
                picked = ", ".join(tc["function"]["name"] for tc in tool_calls)
                llm_step = {
                    "id": step_id,
                    "kind": "llm",
                    "title": f"도구 선택: {picked}",
                    "subtitle": f"{used_model} · {llm_ms}ms",
                    "status": "done",
                    "detail": json.dumps(
                        [{"tool": tc["function"]["name"], "args": tc["function"].get("arguments")} for tc in tool_calls],
                        ensure_ascii=False,
                        indent=2,
                    ),
                }
            else:
                llm_step = {
                    "id": step_id,
                    "kind": "llm",
                    "title": "최종 답변 작성 완료",
                    "subtitle": f"{used_model} · {llm_ms}ms",
                    "status": "done",
                    "detail": f"모델: {used_model}\n소요 시간: {llm_ms}ms\n도구 호출 없이 응답 반환",
                }
            steps.append(llm_step)
            send_event("step_done", llm_step)

            if not tool_calls:
                reply_text = clean_reply(msg.get("content") or "")
                break

            messages.append({
                "role": "assistant",
                "content": msg.get("content") or "",
                "tool_calls": tool_calls,
            })

            pending_created = None
            for tc_idx, tc in enumerate(tool_calls):
                fn = tc["function"]["name"]
                raw_args = tc["function"].get("arguments") or "{}"
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                except json.JSONDecodeError:
                    args = {}

                label, _ = TOOL_LABELS.get(fn, (fn, "tool"))
                if fn == "batch_delete_files":
                    arg_preview = f"{len(args.get('paths') or [])}개 파일"
                elif fn == "organize_files":
                    arg_preview = f"{len(args.get('moves') or [])}개 파일 분류"
                else:
                    arg_preview = ", ".join(f"{k}={v}" for k, v in args.items()) if args else ""
                t_step_id = f"tool_{round_idx}_{tc_idx}"
                send_event("step_start", {
                    "id": t_step_id,
                    "kind": "tool",
                    "tool": fn,
                    "title": f"{label}" + (f" · {arg_preview}" if arg_preview else ""),
                    "status": "running",
                })
                t_tool = time.time()

                if fn in MUTATING_TOOLS:
                    pending, err = session.prepare_mutation(fn, args)
                    tool_ms = int((time.time() - t_tool) * 1000)
                    if err:
                        if err.get("blocked"):
                            blocked_any = True
                        status = "blocked" if err.get("blocked") else "error"
                        trace.append({"tool": fn, "args": args, "status": status, "detail": err["error"]})
                        step_obj = {
                            "id": t_step_id,
                            "kind": "guard_blocked" if err.get("blocked") else "tool",
                            "tool": fn,
                            "title": f"안전 경계 차단 · {arg_preview}" if err.get("blocked") else f"{label} 실패",
                            "subtitle": f"{tool_ms}ms",
                            "status": status,
                            "detail": f"입력: {json.dumps(args, ensure_ascii=False)}\n결과: {err['error']}",
                        }
                        steps.append(step_obj)
                        send_event("step_done", step_obj)
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": json.dumps(err, ensure_ascii=False),
                        })
                    else:
                        assert pending is not None
                        session.pending = pending
                        pending_created = pending
                        trace.append({"tool": fn, "args": args, "status": "approval_required", "detail": pending["summary"]})
                        step_obj = {
                            "id": t_step_id,
                            "kind": "tool",
                            "tool": fn,
                            "title": f"{label} → 사용자 승인 대기",
                            "subtitle": f"안전 검사 통과 · 미리보기 생성",
                            "status": "approval_required",
                            "detail": f"입력: {json.dumps(args, ensure_ascii=False)}\n승인 사유: 파일 변경/삭제는 사용자 확인 후 실행",
                        }
                        steps.append(step_obj)
                        send_event("step_done", step_obj)
                        break
                else:
                    if fn == "list_directory":
                        res = session.list_dir(args.get("path", ALLOWED_ROOT))
                    elif fn == "read_file":
                        res = session.read_file(args.get("path", ""))
                    elif fn == "get_recent_files":
                        res = session.get_recent_files(args.get("path", ALLOWED_ROOT), int(args.get("limit", 5)))
                    elif fn == "search_files":
                        res = session.search_files(args.get("query", ""))
                    else:
                        res = {"error": f"지원하지 않는 도구: {fn}"}
                    tool_ms = int((time.time() - t_tool) * 1000)

                    if res.get("blocked"):
                        blocked_any = True
                        status = "blocked"
                        detail = res["error"]
                        title = f"안전 경계 차단 · {arg_preview}"
                        kind = "guard_blocked"
                    elif "error" in res:
                        status = "error"
                        detail = res["error"]
                        title = f"{label} 오류 · {arg_preview}"
                        kind = "tool"
                    else:
                        status = "auto_ok"
                        detail = "읽기 자동 실행 완료"
                        title = f"{label}" + (f" · {arg_preview}" if arg_preview else "")
                        kind = "tool"
                        # 결과 파일 드래그 칩 후보 수집
                        if fn == "read_file" and res.get("path"):
                            touched_files.append(res["path"])
                            last_read_path = str(res["path"])
                            last_read_content = str(res.get("content") or "")
                            read_docs[last_read_path] = last_read_content
                        elif fn == "get_recent_files":
                            for f in res.get("files") or []:
                                if f.get("path"):
                                    touched_files.append(f["path"])
                        elif fn == "search_files":
                            searches.append(res)
                            for m in res.get("matches") or []:
                                if m.get("type") == "file" and m.get("path"):
                                    touched_files.append(m["path"])

                    trace.append({"tool": fn, "args": args, "status": status, "detail": detail})
                    step_obj = {
                        "id": t_step_id,
                        "kind": kind,
                        "tool": fn,
                        "title": title,
                        "subtitle": f"자동 실행 · {tool_ms}ms" if status == "auto_ok" else f"{tool_ms}ms",
                        "status": status,
                        "detail": f"입력: {json.dumps(args, ensure_ascii=False)}\n\n{_compact_output(res)}",
                    }
                    steps.append(step_obj)
                    send_event("step_done", step_obj)
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": json.dumps(res, ensure_ascii=False),
                    })

            if pending_created:
                reply_text = f"실행 전에 확인이 필요합니다: {pending_created['summary']}"
                # '12월 회의록 요약해 줘 그리고 지워 줘'처럼 두 동작이면 AI가 같은 답에 쓴 요약이 승인 문구에 덮여 사라졌다(실측 1/1).
                said = clean_reply(msg.get("content") or "").strip()
                if re.search(r"(요약|핵심|내용|합계|얼마|비교|차이)", user_text):
                    if said and "확인이 필요" not in said:
                        reply_text = f"{said}\n\n{reply_text}"
                    elif read_docs:  # AI가 요약 없이 바로 삭제를 부르면(실측 2/2) 지우기 전에 읽은 원문이라도 보여 준다
                        shown = [f"{posixpath.basename(p)} 내용입니다.\n\n{b.strip()[:400]}" for p, b in list(read_docs.items())[:2]]
                        reply_text = "\n\n".join(shown + [reply_text])
                break

        # '12월 회의록 보여줘'를 다시 보내면 AI가 파일을 읽지 않고 앞 답을 베껴 'X 내용입니다'로 답해 결과 칩이 비고
        # '->'가 '→'로 바뀌었다(실측 4/6). 답에 'X 내용입니다'가 있으면 코드가 그 파일을 읽은 것으로 치고 원문·칩을 채운다.
        if not read_docs and not session.pending and not blocked_any and "내용입니다" in reply_text:
            cited = [(reply_text.find(f"{posixpath.basename(path)} 내용입니다"), path) for path, meta in session.fs.items()
                     if meta.get("type") == "file" and isinstance(meta.get("content"), str)]
            for _, path in sorted(c for c in cited if c[0] >= 0):
                read_docs[path] = session.fs[path]["content"]
                touched_files.append(path)
        # '열어줘·보여줘'는 AI가 원문을 옮겨 적다 글자를 바꾸는 일이 있어(예: 59/60→59/중단, 13,500→13, 500) 코드가 원문을 그대로 보여 준다.
        # 'txt 파일만 보여줘'·'텍스트 파일 전부 보여줘'처럼 종류별 목록을 물으면 AI 답(목록)을 그대로 둔다.
        if (read_docs and not session.pending and not blocked_any
                and re.search(r"(열어|보여|펼쳐|내용)", user_text)
                and not re.search(r"(요약|정리|비교|차이|합계|얼마|몇|찾아|뭐야|있어)", user_text)
                and not re.search(SHOW_LIST_RE, user_text, re.I)):
            shown = list(read_docs.items())
            in_period = _period_paths(session.fs, user_text)
            if in_period is not None and any(path in in_period for path, _ in shown):
                shown = [(path, body) for path, body in shown if path in in_period]
                touched_files = [p for p in touched_files if p in in_period or p not in read_docs]  # 결과 칩도 같은 파일만
                # AI가 기간 파일 5개 중 4개만 읽고 끝내기도 한다(실측 회의록_12월.txt 누락). 빠진 파일은 코드가 원문을 채운다.
                have = {path for path, _ in shown}
                for path in sorted(in_period - have):
                    meta = session.fs.get(path) or {}
                    if isinstance(meta.get("content"), str):
                        shown.append((path, meta["content"]))
                        touched_files.append(path)
            # 5개 이상이면 앞 4개만 보인다. '지난주 파일 내용 보여줘'에서 원본 회의록_12월.txt가 빠지고 사본만 보였다(실측).
            # 원본을 사본 '(1)'보다 먼저 두고, 못 보인 파일 이름을 끝에 알린다.
            if len(shown) > 4:
                shown.sort(key=lambda item: bool(re.search(r" \(\d+\)\.[^.]+$", posixpath.basename(item[0]))))
            rest = [posixpath.basename(path) for path, _ in shown[4:]]
            shown = shown[:4]
            parts = [f"{posixpath.basename(path)} 내용입니다.\n\n{body.strip()}" for path, body in shown]
            if rest:
                parts.append(f"(모두 {len(shown) + len(rest)}개 중 4개만 보여 드렸어요. 나머지: {', '.join(rest)} — 이름을 말하면 보여 드려요.)")
            reply_text = "\n\n".join(parts)
        if not session.pending and not blocked_any and searches:
            reply_text = content_find_reply(session, user_text, searches, reply_text or "") or reply_text
        if not reply_text and read_docs:
            # 도구만 돌다 답 없이 끝나면 '처리를 완료했습니다' 대신 읽은 파일 이름이라도 보여 준다.
            reply_text = "읽은 파일입니다.\n" + "\n".join(f"- {posixpath.basename(path)}" for path in read_docs)
        if not reply_text:
            reply_text = "처리를 완료했습니다."

        total_ms = int((time.time() - started_all) * 1000)
        session.history.append({"role": "user", "content": user_text})
        # '회의록 요약해줘'처럼 코드가 여럿을 미리 읽은 답은 AI가 이름 없이 '11월 회의록:'으로 써서 뒤의 '그거 지워줘'를
        # AI가 되물었다(실측). 기록에만 '- 이름 (크기)' 목록을 붙여 지시어가 읽은 파일 전부를 잡게 한다(화면 답은 그대로).
        hist_reply = reply_text
        if pre_targets:
            read_list = [p for p in pre_targets[:DEICTIC_READ_MAX_FILES] if p in session.fs]
            hist_reply += "\n\n(이번에 읽은 파일 · 뒤의 '그거'는 이 파일들만 가리킴:\n" + "\n".join(
                f"- {posixpath.basename(p)} ({format_size(file_size_bytes(session.fs[p]))})" for p in read_list) + ")"
        session.history.append({"role": "assistant", "content": hist_reply})

        result_chips = []
        seen_chips: set[str] = set()
        for p in touched_files:
            if p in seen_chips:
                continue
            meta = session.fs.get(p)
            if meta and meta["type"] == "file":
                seen_chips.add(p)
                sz = file_size_bytes(meta)
                result_chips.append({
                    "path": p,
                    "name": posixpath.basename(p),
                    "mtime": meta["mtime"],
                    "size": sz,
                    "size_human": format_size(sz),
                })
                if len(result_chips) >= 5:
                    break

        result = {
            "reply": reply_text,
            "trace": trace,
            "steps": steps,
            "summary_line": _summarize_steps(steps),
            "total_ms": total_ms,
            "blocked": blocked_any,
            "used_model": used_model,
            "pending": session.pending,
            "result_chips": result_chips,
            "files": session.snapshot_tree(),
            "can_undo": len(session.undo_stack) > 0,
            "undo_label": session.undo_stack[-1]["label"] if session.undo_stack else None,
        }
        send_event("done", result)
        return result


class _DiscardWriter:
    """HEAD 응답에서 본문 쓰기를 버리는 자리표시 writer."""
    closed = False
    def write(self, b: bytes) -> int: return len(b)
    def flush(self) -> None: pass


_inflight = 0
_inflight_lock = threading.Lock()


class DemoHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        # 간결한 접속 로그
        sys.stderr.write(f"[{datetime.now().strftime('%H:%M:%S')}] {self.address_string()} {format % args}\n")

    def _send_json(self, obj: dict[str, Any], status: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 200_000:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _client_ip(self) -> str:
        ip = self.client_address[0]
        if ip in ("127.0.0.1", "::1"):
            ip = (self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For") or ip).split(",")[0].strip()
        return ip[:64]

    def _gate(self, sess: "DemoSession | None" = None, text: str = "") -> str | None:
        """하루 한도를 확인한다. 통과하면 None, 녹화 답으로 이어 가면 "replay", 막히면 응답을 보낸 뒤 사유."""
        # 로그인 없이 하루 한도(화면별·접속 주소별·전체)로만 막는다.
        sid = (self.headers.get("X-Session-Id") or "").strip()[:64] or None
        reason = take_command_quota(self._client_ip(), sid)
        if reason == GLOBAL_FULL_MSG and sess is not None and replay_for(sess, text, ignore_pending=True):
            return "replay"  # 전체 한도가 차도 예시 명령은 AI 호출 없이 녹화 답으로 보여 준다
        if reason == GLOBAL_FULL_MSG and sess is not None and replay_needs_reset(sess, text):
            reason = "오늘 체험 한도가 모두 찼어요." + RESET_HINT
        if reason:
            self._send_json({"error": reason, "quota": True}, status=429)
            return "quota"
        return None

    def _session(self) -> DemoSession:
        return get_session(self.headers.get("X-Session-Id", "default"))

    def do_GET(self) -> None:
        if self.path in ("/", "/index.html"):
            host = (self.headers.get("Host") or "").split(":")[0]
            pub = DATA_DIR / "public_url.txt"
            if host and host[0].isdigit() and pub.exists():
                target = pub.read_text(encoding="utf-8").strip()
                if target.startswith("https://"):
                    self.send_response(302)
                    self.send_header("Location", target + "/")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    return
            html_path = HERE / "index.html"
            if not html_path.exists():
                self.send_error(HTTPStatus.NOT_FOUND, "index.html missing")
                return
            # 링크 미리보기(카톡·슬랙)는 og:image에 https 절대 주소를 요구한다: 터널 Host면 그대로, 아니면 현재 터널 주소
            page_url = ""
            if host and not host[0].isdigit() and host != "localhost":
                page_url = "https://" + host
            elif pub.exists():
                page_url = pub.read_text(encoding="utf-8").strip().rstrip("/")
            data = (html_path.read_bytes()
                    .replace(b"__SYMBIO_QR_URL__", QR_URL.encode())
                    .replace(b"__SYMBIO_PAGE_URL__", page_url.encode()))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return

        if self.path.split("?")[0] == "/og.png":
            img = HERE / "og.png"
            if not img.exists():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            data = img.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            self.wfile.write(data)
            return

        if self.path == "/api/state":
            sess = self._session()
            with sess.lock:
                self._send_json({
                    "allowed_root": ALLOWED_ROOT,
                    "model": load_qwen_env().get("SCHOOL_QWEN_MODEL") or DEFAULT_MODEL,
                    "files": sess.snapshot_tree(),
                    "pending": sess.pending,
                    "can_undo": len(sess.undo_stack) > 0,
                    "undo_label": sess.undo_stack[-1]["label"] if sess.undo_stack else None,
                })
            return

        if self.path.startswith("/api/quick-chips"):
            mode = "large" if "mode=large" in self.path else "recent"
            sess = self._session()
            with sess.lock:
                self._send_json({
                    "mode": mode,
                    "chips": sess.quick_chips(mode=mode, limit=5),
                })
            return

        if self.path == "/api/health":
            self._send_json({"ok": True, "inflight": _inflight, "model": GROQ_MODEL if _provider_mode == "groq" else (load_qwen_env().get("SCHOOL_QWEN_MODEL") or DEFAULT_MODEL)})
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def end_headers(self) -> None:
        super().end_headers()
        if self.command == "HEAD":
            self._real_wfile = self.wfile
            self.wfile = _DiscardWriter()  # type: ignore[assignment]  # 헤더는 이미 나갔고 본문만 버린다

    def do_HEAD(self) -> None:
        # 링크 미리보기(카톡·슬랙)·QR 앱이 먼저 HEAD를 보낸다. GET과 같은 상태·헤더만 주고 본문은 버린다.
        try:
            self.do_GET()
        finally:
            real = getattr(self, "_real_wfile", None)
            if real is not None:
                self.wfile = real  # 같은 연결의 다음 요청·연결 정리는 실제 소켓으로
                self._real_wfile = None

    def do_POST(self) -> None:
        # 진행 중 요청 수: deploy.sh가 이 값이 0이 될 때까지 기다렸다 재시작해 관객 스트림을 끊지 않는다.
        global _inflight
        with _inflight_lock:
            _inflight += 1
        try:
            self._do_post()
        finally:
            with _inflight_lock:
                _inflight -= 1

    def _do_post(self) -> None:
        sess = self._session()
        try:
            body = self._read_json()
        except Exception:
            self._send_json({"error": "잘못된 JSON 요청입니다."}, status=400)
            return

        if self.path == "/api/chat":
            text = (body.get("message") or "").strip()
            if not text:
                self._send_json({"error": "명령어를 입력해 주세요."}, status=400)
                return
            if len(text) > MAX_MESSAGE_CHARS:
                self._send_json({"error": f"명령어는 {MAX_MESSAGE_CHARS}자 이내로 입력해 주세요."}, status=400)
                return
            # 연타·중복으로 거절된 요청이 하루 한도를 깎지 않게 세션 확인을 먼저 한다.
            reject_reason = sess.try_begin_turn()
            if reject_reason:
                self._send_json({"error": reject_reason}, status=429)
                return
            gate = self._gate(sess, text)
            if gate and gate != "replay":
                sess.cancel_turn()
                return
            try:
                res = run_agent_turn(sess, text, replay=replay_for(sess, text, ignore_pending=True) if gate else None)
                self._send_json(res)
            except Exception as e:
                msg, status = user_error(e)
                self._send_json({"error": msg}, status=status)
            finally:
                sess.end_turn()
            return

        if self.path == "/api/chat/stream":
            text = (body.get("message") or "").strip()
            if not text:
                self._send_json({"error": "명령어를 입력해 주세요."}, status=400)
                return
            if len(text) > MAX_MESSAGE_CHARS:
                self._send_json({"error": f"명령어는 {MAX_MESSAGE_CHARS}자 이내로 입력해 주세요."}, status=400)
                return
            # 연타·중복으로 거절된 요청이 하루 한도를 깎지 않게 세션 확인을 먼저 한다.
            reject_reason = sess.try_begin_turn()
            if reject_reason:
                self._send_json({"error": reject_reason}, status=429)
                return
            gate = self._gate(sess, text)
            if gate and gate != "replay":
                sess.cancel_turn()
                return
            replay = replay_for(sess, text, ignore_pending=True) if gate else None
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()

            def emit(etype: str, payload: dict[str, Any]) -> None:
                chunk = f"event: {etype}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
                self.wfile.write(chunk)
                self.wfile.flush()

            try:
                run_agent_turn(sess, text, emit=emit, replay=replay)
            except Exception as e:
                try:
                    msg, code = user_error(e)
                    emit("error", {"error": msg, "soft": code == 429})
                except Exception:
                    pass  # 브라우저가 먼저 끊긴 경우
            finally:
                sess.end_turn()
            return

        if self.path == "/api/approve":
            decision = body.get("decision", "approve")
            with sess.lock:
                if decision == "approve":
                    res = sess.commit_pending()
                else:
                    sess.pending = None
                    res = {"ok": True, "message": "요청을 취소했습니다. 파일은 변경되지 않았습니다."}
                sess.note(("[사용자가 승인함] " if decision == "approve" else "[사용자가 취소함] ") + str(res.get("message") or res.get("error") or ""))
                changed_chips = []
                for p in sess.last_changed_paths:
                    meta = sess.fs.get(p)
                    if meta and meta["type"] == "file":
                        sz = file_size_bytes(meta)
                        changed_chips.append({
                            "path": p,
                            "name": posixpath.basename(p),
                            "mtime": meta["mtime"],
                            "size": sz,
                            "size_human": format_size(sz),
                        })
                self._send_json({
                    **res,
                    "pending": sess.pending,
                    "result_chips": changed_chips[:5] if len(changed_chips) <= 5 else [],
                    "files": sess.snapshot_tree(),
                    "can_undo": len(sess.undo_stack) > 0,
                    "undo_label": sess.undo_stack[-1]["label"] if sess.undo_stack else None,
                })
            return

        if self.path == "/api/quick-move":
            path = (body.get("path") or "").strip()
            with sess.lock:
                sess.used = True
                res = sess.quick_move_to_archive(path)
                sess.note("[파일 칩으로 보관함 이동] " + str(res.get("message") or res.get("error") or ""))
                self._send_json({
                    **res,
                    "pending": sess.pending,
                    "files": sess.snapshot_tree(),
                    "can_undo": len(sess.undo_stack) > 0,
                    "undo_label": sess.undo_stack[-1]["label"] if sess.undo_stack else None,
                })
            return

        if self.path == "/api/undo":
            with sess.lock:
                res = sess.undo()
                sess.note("[사용자가 되돌리기 버튼을 누름] " + str(res.get("message") or res.get("error") or ""))
                self._send_json({
                    **res,
                    "pending": sess.pending,
                    "files": sess.snapshot_tree(),
                    "can_undo": len(sess.undo_stack) > 0,
                    "undo_label": sess.undo_stack[-1]["label"] if sess.undo_stack else None,
                })
            return

        if self.path == "/api/reset":
            with sess.lock:
                sess.reset()
                self._send_json({
                    "ok": True,
                    "message": "가상 폴더를 초기 상태로 되돌렸습니다.",
                    "pending": None,
                    "files": sess.snapshot_tree(),
                    "can_undo": False,
                    "undo_label": None,
                })
            return

        self.send_error(HTTPStatus.NOT_FOUND)


def detect_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def main() -> None:
    _usage_load()
    global MAX_CONCURRENT_LLM, _llm_semaphore, _provider_mode
    ap = argparse.ArgumentParser(description="Symbio 웹 체험판 서버")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--max-concurrent", type=int, default=MAX_CONCURRENT_LLM, help="동시 LLM 호출 최대 수 (기본 20, 최대 20)")
    ap.add_argument("--provider", choices=("auto", "qwen", "groq"), default="auto", help="LLM 모드 (auto|qwen|groq)")
    args = ap.parse_args()

    MAX_CONCURRENT_LLM = max(1, min(args.max_concurrent, 20))
    _llm_semaphore = threading.BoundedSemaphore(MAX_CONCURRENT_LLM)
    _provider_mode = args.provider

    lan_ip = detect_lan_ip()
    server = ThreadingHTTPServer((args.host, args.port), DemoHandler)
    primary_label = f"Groq {GROQ_MODEL}" if _provider_mode in ("auto", "groq") else f"학교 {load_qwen_env().get('SCHOOL_QWEN_MODEL') or DEFAULT_MODEL}"
    print(f"Symbio 웹 체험판 실행 중 (우선 모델: {primary_label}, 모드: {_provider_mode}, 동시호출 상한: {MAX_CONCURRENT_LLM})")
    print(f"  내 맥북 접속:      http://127.0.0.1:{args.port}")
    print(f"  학교 와이파이 공유: http://{lan_ip}:{args.port}")
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n종료합니다.")
        server.server_close()


if __name__ == "__main__":
    main()
