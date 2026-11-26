from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "MailDesk"
APP_NAME_CN = "邮枢"
APP_VERSION = "1.0.0"

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = (
    Path(os.environ.get("MAILDESK_DATA_DIR") or (BASE_DIR / "data"))
    .expanduser()
    .resolve()
)
DB_PATH = DATA_DIR / "maildesk.db"
RAW_DIR = DATA_DIR / "raw"
KEY_PATH = DATA_DIR / "key.bin"

HOST = "127.0.0.1"
PORT = int(os.environ.get("MAILDESK_PORT", "8765"))


# Google requires a loopback IP for desktop OAuth clients; Microsoft requires localhost.
def _public_base(host: str) -> str:
    return f"http://{host}:{PORT}"


GOOGLE_REDIRECT_URI = _public_base("127.0.0.1") + "/api/oauth/google/callback"
MICROSOFT_REDIRECT_URI = _public_base("localhost") + "/api/oauth/microsoft/callback"

MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
MAX_ATTACHMENTS = 10
MAX_BODY_CACHE_BYTES = 30 * 1024 * 1024
INITIAL_SYNC_LIMIT = 50
OLDER_SYNC_LIMIT = 40

ACCOUNT_COLORS = [
    "#0e6b5b",
    "#c4633f",
    "#3b6ea8",
    "#7a5aa6",
    "#a8762a",
    "#2d7d8a",
    "#b34f6c",
    "#5d7b3c",
]


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
