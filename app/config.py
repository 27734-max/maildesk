from __future__ import annotations

import logging
import os
import secrets
import shutil
import sys
import threading
from pathlib import Path

from app import __version__

APP_NAME = "MailDesk"
APP_NAME_CN = "邮枢"
APP_VERSION = __version__

BASE_DIR = Path(__file__).resolve().parent.parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))


def _default_data_dir() -> Path:
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return root / "MailDesk"
    return Path.home() / ".maildesk"


DATA_DIR = (
    Path(os.environ.get("MAILDESK_DATA_DIR") or _default_data_dir())
    .expanduser()
    .resolve()
)
DB_PATH = DATA_DIR / "maildesk.db"
RAW_DIR = DATA_DIR / "raw"
KEY_PATH = DATA_DIR / "key.bin"
LOG_PATH = DATA_DIR / "maildesk.log"

HOST = "127.0.0.1"
PORT = int(os.environ.get("MAILDESK_PORT", "8765"))
DESKTOP_MODE = os.environ.get("MAILDESK_DESKTOP", "").lower() in {"1", "true", "yes"}


def current_port() -> int:
    """Return the active loopback port, reflecting runtime MAILDESK_PORT overrides."""
    raw = os.environ.get("MAILDESK_PORT")
    if raw:
        try:
            value = int(raw)
            if 1 <= value <= 65535:
                return value
        except ValueError:
            pass
    return PORT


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
# Inline (CID) images are stored next to the raw message instead of inside the
# database; these caps keep a single message from writing gigabytes to disk.
MAX_INLINE_IMAGE_BYTES = 8 * 1024 * 1024
MAX_INLINE_TOTAL_BYTES = 24 * 1024 * 1024
# Per-process secret used to sign short-lived inline image URLs. The stored
# HTML keeps `cid:` references, so a restart only invalidates in-flight URLs.
INLINE_URL_SECRET = secrets.token_urlsafe(32)

ACCOUNT_COLORS = [
    "#0e6b5b",
    "#c75b44",
    "#3d6b99",
    "#6f5a96",
    "#5b6b78",
    "#2d7d8a",
    "#b34f6c",
    "#5d7b3c",
]


def _legacy_data_candidates() -> list[Path]:
    candidates = [
        BASE_DIR / "data",
        Path(sys.executable).resolve().parent / "data",
        Path.cwd() / "data",
    ]
    result: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved == DATA_DIR or str(resolved) in seen:
            continue
        seen.add(str(resolved))
        result.append(resolved)
    return result


def _migrate_legacy_data() -> None:
    """Copy accounts from a pre-1.1 portable data directory on first launch.

    The desktop app stores data under %LOCALAPPDATA%\\MailDesk. Older source
    launches kept it in a `data` folder next to the project or executable.
    Copying (never moving) preserves already configured mailboxes.
    """
    if os.environ.get("MAILDESK_DATA_DIR"):
        return
    if (DATA_DIR / "maildesk.db").exists():
        return
    if (DATA_DIR / "key.bin").exists():
        # Never pair a new local key with an old encrypted database.
        return
    for legacy in _legacy_data_candidates():
        if not (legacy / "maildesk.db").is_file():
            continue
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
            for item in legacy.iterdir():
                if item.name in {"webview", "maildesk.log"}:
                    continue
                target = DATA_DIR / item.name
                if item.is_dir():
                    shutil.copytree(item, target, dirs_exist_ok=True)
                else:
                    shutil.copy2(item, target)
            logging.getLogger("maildesk").info(
                "Migrated existing account data from %s to %s", legacy, DATA_DIR
            )
            return
        except OSError:
            logging.getLogger("maildesk").exception(
                "Could not migrate existing account data from %s", legacy
            )


_ENSURED = False
_ENSURE_LOCK = threading.Lock()


def ensure_dirs() -> None:
    """Create the data directories once per process.

    The migration check used to run on every database call; caching it keeps
    the hot path free of repeated `stat`/`mkdir` syscalls.
    """
    global _ENSURED
    if _ENSURED:
        return
    with _ENSURE_LOCK:
        if _ENSURED:
            return
        _migrate_legacy_data()
        DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        RAW_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        _ENSURED = True


def reset_ensure_cache() -> None:
    """Only used by tests that switch data directories at runtime."""
    global _ENSURED
    _ENSURED = False
