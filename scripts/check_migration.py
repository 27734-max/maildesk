"""Verify that an existing 1.1.0 database upgrades in place.

Copies the live database (never opens it for writing) into a temporary data
directory, runs the same startup path the app uses, and reports what changed.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

LIVE = Path(
    os.environ.get("MAILDESK_DATA_DIR") or os.path.expandvars(r"%LOCALAPPDATA%\MailDesk")
)
source_db = LIVE / "maildesk.db"
if not source_db.is_file():
    raise SystemExit(
        f"没有找到可迁移的数据库：{source_db}\n"
        "请先确认数据目录（或设置 MAILDESK_DATA_DIR 指向真实数据目录）。"
    )

temp_dir = Path(tempfile.mkdtemp(prefix="maildesk-migrate-"))
copied = False
for name in ("maildesk.db", "maildesk.db-wal", "maildesk.db-shm"):
    source = LIVE / name
    if source.exists():
        shutil.copy2(source, temp_dir / name)
        if name == "maildesk.db":
            copied = True
if not copied or not (temp_dir / "maildesk.db").is_file():
    shutil.rmtree(temp_dir, ignore_errors=True)
    raise SystemExit(f"复制数据库失败：{source_db}")

os.environ["MAILDESK_DATA_DIR"] = str(temp_dir)

from app import db  # noqa: E402
from app.config import reset_ensure_cache  # noqa: E402

reset_ensure_cache()
db.init_db()

with db.connection() as conn:
    columns = {
        table: {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        for table in ("messages", "folders")
    }
    accounts = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    messages = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    fts_rows = conn.execute(
        "SELECT COUNT(*) FROM messages_fts WHERE messages_fts MATCH 'the'"
    ).fetchone()[0]
    meta = {
        row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM meta")
    }

print("data dir:", temp_dir)
print("accounts:", accounts, "messages:", messages)
print("inline_json present:", "inline_json" in columns["messages"])
print("hidden present:", "hidden" in columns["folders"])
print("fts enabled:", db.FTS_ENABLED)
print("fts meta:", meta)
print("fts substring probe rows:", fts_rows)

# A second init must be a no-op (no rebuild, no errors).
db.init_db()
print("second init ok")

shutil.rmtree(temp_dir, ignore_errors=True)
