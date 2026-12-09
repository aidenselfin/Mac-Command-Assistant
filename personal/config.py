"""개인용 서버판 Symbio 설정. 허용 폴더·토큰·기록 위치를 한곳에서 정한다."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
HOME = Path(os.environ.get("PERSONAL_HOME", str(Path.home())))
DATA_DIR = Path(os.environ.get("PERSONAL_DATA_DIR", str(HERE / "data")))
HOST = "127.0.0.1"  # 바꾸지 않는다: 개인 파일을 다루므로 공개 주소에 올리지 않는다
PORT = int(os.environ.get("PERSONAL_PORT", "8795"))

# 읽고 쓸 수 있는 폴더 / 읽기만 되는 폴더
_default_rw = [
    HOME / "interview_me" / "notes",
    HOME / "interview_me" / "data" / "inbox",
    HOME / "interview_me" / "me",
    HOME / "interview_me" / "blog",
    HOME / "projects",
]
_default_ro = [HOME / ".claude" / "projects"]


def _paths(env: str, default: list[Path]) -> list[Path]:
    raw = os.environ.get(env)
    items = [Path(p).expanduser() for p in raw.split(":") if p] if raw else default
    return [p.resolve() for p in items]


RW_ROOTS = _paths("PERSONAL_RW_ROOTS", _default_rw)
RO_ROOTS = _paths("PERSONAL_RO_ROOTS", _default_ro)
SESSIONS_ROOT = RO_ROOTS[0] if RO_ROOTS else HOME / ".claude" / "projects"

# 이름이 이렇게 생긴 파일은 열지 않는다(키·토큰·비밀번호가 들어 있을 수 있다)
SECRET_NAME_PARTS = (".env", ".pem", ".key", "id_rsa", "id_ed25519", "config.env", "credentials",
                     "secret", ".netrc", ".npmrc", ".pypirc", "token", ".kdbx", ".p12", ".pfx")
SKIP_DIRS = {".git", "node_modules", ".build", "__pycache__", ".venv", "venv", "dist", ".next", ".cache", ".overnight"}

MAX_READ_CHARS = 6000
MAX_RESULTS = 40
MAX_MESSAGE_CHARS = 500
LLM_MAX_STEPS = 6
FIND_TIME_BUDGET = 4.0  # 초: 파일 찾기가 이보다 오래 걸리면 지금까지 찾은 것만 낸다

USAGE_LOG = DATA_DIR / "usage.jsonl"
UNDO_JOURNAL = DATA_DIR / "undo" / "journal.jsonl"
TRASH_DIR = DATA_DIR / "undo" / "trash"
LESSONS_FILE = HERE / "lessons.md"
TOKEN_FILE = DATA_DIR / "token"


def ensure_data_dir() -> None:
    for d in (DATA_DIR, DATA_DIR / "undo", TRASH_DIR):
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)


def load_token() -> str:
    """토큰은 파일(권한 600)에 한 번 만들어 둔다. 환경변수 PERSONAL_TOKEN이 있으면 그것을 쓴다."""
    env = os.environ.get("PERSONAL_TOKEN", "").strip()
    if env:
        return env
    ensure_data_dir()
    if not TOKEN_FILE.exists():
        fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(32) + "\n")
    return TOKEN_FILE.read_text().strip()


def load_llm_env() -> dict[str, str]:
    """AI 키: 환경변수 → personal/.env → 공개 체험판 .env(읽기만) 순서. 값은 어디에도 기록하지 않는다."""
    env: dict[str, str] = {}
    for p in (HERE / ".env", REPO / ".env", HOME / "symbio-web-demo" / "web-demo" / ".env"):
        try:
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        except OSError:
            continue
    for k in ("GROQ_API_KEY", "SCHOOL_QWEN_BASE_URL", "SCHOOL_QWEN_API_KEY", "SCHOOL_QWEN_MODEL"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env
