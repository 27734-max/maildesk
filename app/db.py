from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from app.config import DB_PATH, ensure_dirs

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    email TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '#0e6b5b',
    auth_type TEXT NOT NULL,
    secret_enc TEXT NOT NULL,
    imap_host TEXT NOT NULL,
    imap_port INTEGER NOT NULL,
    imap_ssl INTEGER NOT NULL DEFAULT 1,
    smtp_host TEXT NOT NULL,
    smtp_port INTEGER NOT NULL,
    smtp_security TEXT NOT NULL DEFAULT 'ssl',
    username TEXT NOT NULL,
    signature TEXT NOT NULL DEFAULT '',
    save_sent INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_sync_at TEXT,
    sync_error TEXT
);

CREATE TABLE IF NOT EXISTS folders (
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    delimiter TEXT,
    flags_json TEXT NOT NULL DEFAULT '[]',
    special_use TEXT,
    selectable INTEGER NOT NULL DEFAULT 1,
    hidden INTEGER NOT NULL DEFAULT 0,
    uidvalidity INTEGER,
    last_sync_at TEXT,
    PRIMARY KEY (account_id, name)
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    folder TEXT NOT NULL,
    uid INTEGER NOT NULL,
    uidvalidity INTEGER NOT NULL,
    message_id TEXT,
    in_reply_to TEXT,
    references_header TEXT,
    subject TEXT NOT NULL DEFAULT '',
    from_json TEXT NOT NULL DEFAULT '[]',
    to_json TEXT NOT NULL DEFAULT '[]',
    cc_json TEXT NOT NULL DEFAULT '[]',
    reply_to_json TEXT NOT NULL DEFAULT '[]',
    date_ts INTEGER NOT NULL,
    internal_date_ts INTEGER,
    snippet TEXT NOT NULL DEFAULT '',
    flags_json TEXT NOT NULL DEFAULT '[]',
    is_seen INTEGER NOT NULL DEFAULT 0,
    is_flagged INTEGER NOT NULL DEFAULT 0,
    is_answered INTEGER NOT NULL DEFAULT 0,
    size INTEGER NOT NULL DEFAULT 0,
    has_attachments INTEGER NOT NULL DEFAULT 0,
    body_cached INTEGER NOT NULL DEFAULT 0,
    body_html TEXT,
    body_text TEXT,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    inline_json TEXT NOT NULL DEFAULT '[]',
    raw_path TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(account_id, folder, uidvalidity, uid)
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_folder_date
    ON messages(account_id, folder, date_ts DESC);
CREATE INDEX IF NOT EXISTS idx_messages_account_date
    ON messages(account_id, date_ts DESC);
CREATE INDEX IF NOT EXISTS idx_messages_thread ON messages(message_id);
CREATE INDEX IF NOT EXISTS idx_messages_unread ON messages(account_id, is_seen);
CREATE INDEX IF NOT EXISTS idx_folders_account ON folders(account_id);

CREATE TABLE IF NOT EXISTS oauth_clients (
    provider TEXT PRIMARY KEY,
    client_id TEXT NOT NULL,
    client_secret_enc TEXT,
    tenant TEXT,
    updated_at TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA synchronous = NORMAL")
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


# Set once by init_db(); guards searches that need the FTS index.
FTS_ENABLED = False
FTS_SCHEMA_VERSION = "2"

_FTS_DROP = """
DROP TRIGGER IF EXISTS messages_fts_ai;
DROP TRIGGER IF EXISTS messages_fts_ad;
DROP TRIGGER IF EXISTS messages_fts_au;
DROP TABLE IF EXISTS messages_fts;
"""

# `snippet` is indexed too: messages that have not been opened yet have no
# body_text, and the list preview is the only searchable text they carry.
_FTS_SCHEMA = """
CREATE VIRTUAL TABLE messages_fts USING fts5(
    subject, body_text, snippet, from_json, to_json,
    content='messages', content_rowid='rowid', tokenize='trigram'
);
CREATE TRIGGER messages_fts_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, subject, body_text, snippet, from_json, to_json)
    VALUES (new.rowid, new.subject, new.body_text, new.snippet, new.from_json, new.to_json);
END;
CREATE TRIGGER messages_fts_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, subject, body_text, snippet, from_json, to_json)
    VALUES ('delete', old.rowid, old.subject, old.body_text, old.snippet, old.from_json, old.to_json);
END;
CREATE TRIGGER messages_fts_au
AFTER UPDATE OF subject, body_text, snippet, from_json, to_json ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, subject, body_text, snippet, from_json, to_json)
    VALUES ('delete', old.rowid, old.subject, old.body_text, old.snippet, old.from_json, old.to_json);
    INSERT INTO messages_fts(rowid, subject, body_text, snippet, from_json, to_json)
    VALUES (new.rowid, new.subject, new.body_text, new.snippet, new.from_json, new.to_json);
END;
"""


def _ensure_columns(conn: sqlite3.Connection) -> None:
    """Additive migrations for data directories created by older versions."""
    wanted = {
        "folders": {"hidden": "INTEGER NOT NULL DEFAULT 0"},
        "messages": {"inline_json": "TEXT NOT NULL DEFAULT '[]'"},
    }
    for table, columns in wanted.items():
        existing = {
            row["name"] for row in conn.execute(f"PRAGMA table_info({table})")
        }
        for column, ddl in columns.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _ensure_fts(conn: sqlite3.Connection) -> None:
    """Create or upgrade the full-text index when the trigram tokenizer exists.

    Trigram tokenization allows substring matches on Chinese text without a
    word segmenter, at the cost of requiring at least three characters. The
    schema version is bumped whenever the indexed columns change, so an older
    index is rebuilt once on upgrade instead of silently missing matches.
    """
    global FTS_ENABLED
    try:
        conn.execute(
            "CREATE VIRTUAL TABLE temp.__maildesk_fts_probe USING fts5(x, tokenize='trigram')"
        )
        conn.execute("DROP TABLE temp.__maildesk_fts_probe")
    except sqlite3.Error:
        FTS_ENABLED = False
        return
    try:
        version_row = conn.execute(
            "SELECT value FROM meta WHERE key = 'fts_version'"
        ).fetchone()
        current = str(version_row["value"]) if version_row else ""
        table_row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'messages_fts'"
        ).fetchone()
        if current != FTS_SCHEMA_VERSION or not table_row:
            conn.executescript(_FTS_DROP)
            conn.executescript(_FTS_SCHEMA)
            total = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            if total:
                conn.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('fts_version', ?)",
                (FTS_SCHEMA_VERSION,),
            )
        FTS_ENABLED = True
    except sqlite3.Error:
        FTS_ENABLED = False


def init_db() -> None:
    ensure_dirs()
    with connection() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        _ensure_columns(conn)
        _ensure_fts(conn)


def message_local_id(account_id: str, folder: str, uidvalidity: int, uid: int) -> str:
    raw = f"{account_id}\x1f{folder}\x1f{uidvalidity}\x1f{uid}".encode()
    return hashlib.sha256(raw).hexdigest()[:24]


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------


def list_accounts() -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT a.*,
                   (SELECT COUNT(*) FROM messages m
                     JOIN folders f ON f.account_id = m.account_id AND f.name = m.folder
                     WHERE m.account_id = a.id AND m.folder = 'INBOX'
                       AND f.hidden = 0 AND m.is_seen = 0) AS inbox_unread,
                   (SELECT COUNT(*) FROM messages m
                     JOIN folders f ON f.account_id = m.account_id AND f.name = m.folder
                     WHERE m.account_id = a.id AND f.hidden = 0
                       AND m.is_seen = 0) AS total_unread
            FROM accounts a
            ORDER BY a.created_at ASC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def get_account(account_id: str) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
    return _row_to_dict(row)


def account_unread(account_id: str) -> dict[str, int]:
    with connection() as conn:
        row = conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM messages m
                  JOIN folders f ON f.account_id = m.account_id AND f.name = m.folder
                  WHERE m.account_id = ? AND m.folder = 'INBOX'
                    AND f.hidden = 0 AND m.is_seen = 0) AS inbox_unread,
                (SELECT COUNT(*) FROM messages m
                  JOIN folders f ON f.account_id = m.account_id AND f.name = m.folder
                  WHERE m.account_id = ? AND f.hidden = 0
                    AND m.is_seen = 0) AS total_unread
            """,
            (account_id, account_id),
        ).fetchone()
    return {
        "inbox_unread": int(row["inbox_unread"] or 0),
        "total_unread": int(row["total_unread"] or 0),
    }


def find_account_by_email(email: str) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM accounts WHERE lower(email) = lower(?) ORDER BY created_at ASC LIMIT 1",
            (email.strip(),),
        ).fetchone()
    return _row_to_dict(row)


def create_account(data: dict[str, Any]) -> dict[str, Any]:
    account_id = data.get("id") or uuid.uuid4().hex
    timestamp = now_iso()
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO accounts
                (id, provider, email, display_name, color, auth_type, secret_enc,
                 imap_host, imap_port, imap_ssl, smtp_host, smtp_port, smtp_security,
                 username, signature, save_sent, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                account_id,
                data["provider"],
                data["email"],
                data.get("display_name", ""),
                data.get("color", "#0e6b5b"),
                data["auth_type"],
                data["secret_enc"],
                data["imap_host"],
                int(data["imap_port"]),
                1 if data.get("imap_ssl", True) else 0,
                data["smtp_host"],
                int(data["smtp_port"]),
                data.get("smtp_security", "ssl"),
                data["username"],
                data.get("signature", ""),
                1 if data.get("save_sent", False) else 0,
                timestamp,
                timestamp,
            ),
        )
        row = conn.execute(
            "SELECT * FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
    assert row is not None
    return dict(row)


def update_account(account_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
    allowed = {
        "display_name",
        "color",
        "secret_enc",
        "imap_host",
        "imap_port",
        "imap_ssl",
        "smtp_host",
        "smtp_port",
        "smtp_security",
        "username",
        "signature",
        "save_sent",
        "sync_error",
        "last_sync_at",
    }
    updates: list[str] = []
    values: list[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        if key == "save_sent":
            value = 1 if value else 0
        if key == "imap_ssl":
            value = 1 if value else 0
        updates.append(f"{key} = ?")
        values.append(value)
    if not updates:
        return get_account(account_id)
    updates.append("updated_at = ?")
    values.append(now_iso())
    values.append(account_id)
    with connection() as conn:
        conn.execute(f"UPDATE accounts SET {', '.join(updates)} WHERE id = ?", values)
        row = conn.execute(
            "SELECT * FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
    return _row_to_dict(row)


def delete_account(account_id: str) -> None:
    with connection() as conn:
        conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))


# ---------------------------------------------------------------------------
# Folders
# ---------------------------------------------------------------------------


def replace_folders(account_id: str, folders: Sequence[dict[str, Any]]) -> None:
    """Upsert folder metadata and hide (never delete) folders that vanished.

    An IMAP LIST can come back incomplete after a network hiccup. Deleting the
    rows for "missing" folders used to throw away every cached message body in
    them, so vanished folders are only marked hidden and their cache is kept.
    If the folder reappears, the upsert clears the flag again.
    """
    names = [folder["name"] for folder in folders]
    now = now_iso()
    with connection() as conn:
        for folder in folders:
            conn.execute(
                """
                INSERT INTO folders
                    (account_id, name, delimiter, flags_json, special_use, selectable, hidden, last_sync_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, NULL)
                ON CONFLICT(account_id, name) DO UPDATE SET
                    delimiter = excluded.delimiter,
                    flags_json = excluded.flags_json,
                    special_use = excluded.special_use,
                    selectable = excluded.selectable,
                    hidden = 0
                """,
                (
                    account_id,
                    folder["name"],
                    folder.get("delimiter"),
                    json.dumps(folder.get("flags", []), ensure_ascii=False),
                    folder.get("special_use"),
                    1 if folder.get("selectable", True) else 0,
                ),
            )
        if names:
            placeholders = ",".join("?" for _ in names)
            conn.execute(
                f"UPDATE folders SET hidden = 1 "
                f"WHERE account_id = ? AND name NOT IN ({placeholders})",
                (account_id, *names),
            )
        conn.execute(
            "UPDATE accounts SET last_sync_at = COALESCE(last_sync_at, ?), sync_error = NULL WHERE id = ?",
            (now, account_id),
        )


def list_folders(account_id: str, *, include_hidden: bool = False) -> list[dict[str, Any]]:
    hidden_clause = "" if include_hidden else " AND f.hidden = 0"
    with connection() as conn:
        rows = conn.execute(
            f"""
            SELECT f.*,
                   COUNT(m.id) AS total,
                   COALESCE(SUM(CASE WHEN m.id IS NOT NULL AND m.is_seen = 0 THEN 1 ELSE 0 END), 0) AS unread
            FROM folders f
            LEFT JOIN messages m
              ON m.account_id = f.account_id AND m.folder = f.name
            WHERE f.account_id = ?{hidden_clause}
            GROUP BY f.account_id, f.name
            ORDER BY f.name COLLATE NOCASE ASC
            """,
            (account_id,),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["flags"] = json.loads(item.pop("flags_json") or "[]")
        item["selectable"] = bool(item["selectable"])
        item["hidden"] = bool(item.get("hidden"))
        result.append(item)
    return result


def get_folder(account_id: str, name: str) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM folders WHERE account_id = ? AND name = ?",
            (account_id, name),
        ).fetchone()
    return _row_to_dict(row)


def set_folder_uidvalidity(account_id: str, name: str, uidvalidity: int) -> None:
    with connection() as conn:
        conn.execute(
            "UPDATE folders SET uidvalidity = ? WHERE account_id = ? AND name = ?",
            (uidvalidity, account_id, name),
        )


def set_folder_synced(account_id: str, name: str) -> None:
    now = now_iso()
    with connection() as conn:
        conn.execute(
            "UPDATE folders SET last_sync_at = ? WHERE account_id = ? AND name = ?",
            (now, account_id, name),
        )
        conn.execute(
            "UPDATE accounts SET last_sync_at = ?, sync_error = NULL WHERE id = ?",
            (now, account_id),
        )


def clear_folder_messages(account_id: str, name: str) -> None:
    with connection() as conn:
        conn.execute(
            "DELETE FROM messages WHERE account_id = ? AND folder = ?",
            (account_id, name),
        )


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------

_UPSERT_SQL = """
INSERT INTO messages
    (id, account_id, folder, uid, uidvalidity, message_id, in_reply_to,
     references_header, subject, from_json, to_json, cc_json, reply_to_json,
     date_ts, internal_date_ts, snippet, flags_json, is_seen, is_flagged,
     is_answered, size, has_attachments, body_cached, attachments_json,
     created_at, updated_at)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '[]', ?, ?)
ON CONFLICT(account_id, folder, uidvalidity, uid) DO UPDATE SET
    message_id = excluded.message_id,
    in_reply_to = excluded.in_reply_to,
    references_header = excluded.references_header,
    subject = excluded.subject,
    from_json = excluded.from_json,
    to_json = excluded.to_json,
    cc_json = excluded.cc_json,
    reply_to_json = excluded.reply_to_json,
    date_ts = excluded.date_ts,
    internal_date_ts = excluded.internal_date_ts,
    snippet = CASE WHEN messages.body_cached = 1 THEN messages.snippet ELSE excluded.snippet END,
    flags_json = excluded.flags_json,
    is_seen = excluded.is_seen,
    is_flagged = excluded.is_flagged,
    is_answered = excluded.is_answered,
    size = excluded.size,
    has_attachments = CASE WHEN messages.body_cached = 1 THEN messages.has_attachments ELSE excluded.has_attachments END,
    updated_at = excluded.updated_at
"""


def upsert_messages(messages: Iterable[dict[str, Any]]) -> tuple[int, int]:
    added = 0
    updated = 0
    timestamp = now_iso()
    items = list(messages)
    if not items:
        return added, updated
    with connection() as conn:
        # One lookup per chunk instead of one SELECT per message.
        existing: set[str] = set()
        ids = [str(message["id"]) for message in items]
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            existing.update(
                row[0]
                for row in conn.execute(
                    f"SELECT id FROM messages WHERE id IN ({placeholders})", chunk
                )
            )
        for message in items:
            values = (
                message["id"],
                message["account_id"],
                message["folder"],
                int(message["uid"]),
                int(message["uidvalidity"]),
                message.get("message_id"),
                message.get("in_reply_to"),
                message.get("references_header"),
                message.get("subject", ""),
                json.dumps(message.get("from", []), ensure_ascii=False),
                json.dumps(message.get("to", []), ensure_ascii=False),
                json.dumps(message.get("cc", []), ensure_ascii=False),
                json.dumps(message.get("reply_to", []), ensure_ascii=False),
                int(message.get("date_ts") or 0),
                message.get("internal_date_ts"),
                message.get("snippet", ""),
                json.dumps(message.get("flags", []), ensure_ascii=False),
                1 if message.get("is_seen") else 0,
                1 if message.get("is_flagged") else 0,
                1 if message.get("is_answered") else 0,
                int(message.get("size") or 0),
                1 if message.get("has_attachments") else 0,
                timestamp,
                timestamp,
            )
            conn.execute(_UPSERT_SQL, values)
            if message["id"] in existing:
                updated += 1
            else:
                added += 1
    return added, updated


def get_message(message_id: str) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM messages WHERE id = ?", (message_id,)
        ).fetchone()
    return _row_to_dict(row)


def update_message_flags(
    message_id: str, flags: Sequence[str]
) -> dict[str, Any] | None:
    normalized = sorted(set(str(flag) for flag in flags))
    lowered = {flag.lower() for flag in normalized}
    with connection() as conn:
        conn.execute(
            """
            UPDATE messages SET flags_json = ?, is_seen = ?, is_flagged = ?,
                is_answered = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                json.dumps(normalized, ensure_ascii=False),
                1 if "\\seen" in lowered else 0,
                1 if "\\flagged" in lowered else 0,
                1 if "\\answered" in lowered else 0,
                now_iso(),
                message_id,
            ),
        )
        row = conn.execute(
            "SELECT * FROM messages WHERE id = ?", (message_id,)
        ).fetchone()
    return _row_to_dict(row)


def count_accounts() -> int:
    with connection() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0])


def recent_message_uids(account_id: str, folder: str, limit: int = 30) -> list[int]:
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT uid FROM messages
            WHERE account_id = ? AND folder = ?
            ORDER BY uid DESC LIMIT ?
            """,
            (account_id, folder, max(1, min(int(limit), 200))),
        ).fetchall()
    return [int(row["uid"]) for row in rows]


def update_flags_by_uid(
    account_id: str, folder: str, flags_by_uid: dict[int, Sequence[str]]
) -> int:
    """Apply server-side flag changes to cached messages. Returns rows changed."""
    if not flags_by_uid:
        return 0
    uids = list(flags_by_uid)
    changed = 0
    timestamp = now_iso()
    with connection() as conn:
        for start in range(0, len(uids), 400):
            chunk = uids[start : start + 400]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"""
                SELECT id, uid, flags_json FROM messages
                WHERE account_id = ? AND folder = ? AND uid IN ({placeholders})
                """,
                (account_id, folder, *chunk),
            ).fetchall()
            updates: list[tuple[str, int, int, int, str, str]] = []
            for row in rows:
                incoming = sorted({str(flag) for flag in flags_by_uid.get(int(row["uid"]), [])})
                current = sorted(
                    {str(flag) for flag in json.loads(row["flags_json"] or "[]")}
                )
                if incoming == current:
                    continue
                lowered = {flag.lower() for flag in incoming}
                updates.append(
                    (
                        json.dumps(incoming, ensure_ascii=False),
                        1 if "\\seen" in lowered else 0,
                        1 if "\\flagged" in lowered else 0,
                        1 if "\\answered" in lowered else 0,
                        timestamp,
                        row["id"],
                    )
                )
            if updates:
                conn.executemany(
                    """
                    UPDATE messages SET flags_json = ?, is_seen = ?, is_flagged = ?,
                        is_answered = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    updates,
                )
                changed += len(updates)
    return changed


def unread_uids(account_id: str, folder: str) -> list[int]:
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT uid FROM messages
            WHERE account_id = ? AND folder = ? AND is_seen = 0
            ORDER BY uid ASC
            """,
            (account_id, folder),
        ).fetchall()
    return [int(row["uid"]) for row in rows]


def mark_folder_seen(account_id: str, folder: str) -> int:
    """Mark every unread message in a folder as seen locally.

    Returns the number of messages that changed. The caller is responsible for
    the matching IMAP flag update.
    """
    timestamp = now_iso()
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT id, flags_json FROM messages
            WHERE account_id = ? AND folder = ? AND is_seen = 0
            """,
            (account_id, folder),
        ).fetchall()
        updates: list[tuple[str, str, str]] = []
        for row in rows:
            flags = [
                str(flag)
                for flag in json.loads(row["flags_json"] or "[]")
                if str(flag).lower() != "\\seen"
            ]
            flags.append("\\Seen")
            updates.append(
                (json.dumps(sorted(set(flags)), ensure_ascii=False), timestamp, row["id"])
            )
        if updates:
            conn.executemany(
                "UPDATE messages SET is_seen = 1, flags_json = ?, updated_at = ? WHERE id = ?",
                updates,
            )
    return len(updates)


def save_message_body(
    message_id: str,
    *,
    body_html: str | None,
    body_text: str,
    attachments: list[dict[str, Any]],
    inline_images: list[dict[str, Any]] | None = None,
    snippet: str,
    has_attachments: bool,
    raw_path: str | None,
) -> None:
    with connection() as conn:
        conn.execute(
            """
            UPDATE messages SET
                body_cached = 1, body_html = ?, body_text = ?, attachments_json = ?,
                inline_json = ?, snippet = ?, has_attachments = ?, raw_path = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                body_html,
                body_text,
                json.dumps(attachments, ensure_ascii=False),
                json.dumps(inline_images or [], ensure_ascii=False),
                snippet,
                1 if has_attachments else 0,
                raw_path,
                now_iso(),
                message_id,
            ),
        )


def save_raw_path(message_id: str, raw_path: str) -> None:
    with connection() as conn:
        conn.execute(
            "UPDATE messages SET raw_path = ?, updated_at = ? WHERE id = ?",
            (raw_path, now_iso(), message_id),
        )


def _fts_expression(query: str) -> str | None:
    """Build a safe FTS5 MATCH expression, or None when FTS cannot help.

    The trigram tokenizer only matches three or more characters, so shorter
    queries fall back to LIKE.
    """
    terms = [term for term in re.split(r"\s+", query.strip()) if term]
    if not terms or any(len(term) < 3 for term in terms):
        return None
    return " AND ".join('"' + term.replace('"', '""') + '"' for term in terms)


def _like_pattern(query: str) -> str:
    escaped = (
        query.strip()
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )
    return f"%{escaped}%"


def message_filter_clause(
    *,
    query: str = "",
    message_filter: str = "all",
    alias: str = "m",
) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if query.strip():
        expression = _fts_expression(query) if FTS_ENABLED else None
        if expression:
            clauses.append(
                f"{alias}.rowid IN "
                "(SELECT rowid FROM messages_fts WHERE messages_fts MATCH ?)"
            )
            params.append(expression)
        else:
            like = _like_pattern(query)
            clauses.append(
                f"({alias}.subject LIKE ? ESCAPE '\\' OR {alias}.from_json LIKE ? ESCAPE '\\' "
                f"OR {alias}.snippet LIKE ? ESCAPE '\\' OR {alias}.body_text LIKE ? ESCAPE '\\' "
                f"OR {alias}.to_json LIKE ? ESCAPE '\\')"
            )
            params.extend([like, like, like, like, like])
    if message_filter == "unread":
        clauses.append(f"{alias}.is_seen = 0")
    elif message_filter == "flagged":
        clauses.append(f"{alias}.is_flagged = 1")
    elif message_filter == "attachments":
        clauses.append(f"{alias}.has_attachments = 1")
    return clauses, params


def list_messages(
    *,
    account_id: str | None,
    folder: str | None = "INBOX",
    query: str = "",
    message_filter: str = "all",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    clauses, params = message_filter_clause(query=query, message_filter=message_filter)
    if account_id:
        clauses.insert(0, "m.account_id = ?")
        params.insert(0, account_id)
    if folder:
        clauses.append("m.folder = ?")
        params.append(folder)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    base = "FROM messages m JOIN accounts a ON a.id = m.account_id" + where
    with connection() as conn:
        total = conn.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT m.*, a.email AS account_email, a.display_name AS account_display_name,
                   a.color AS account_color, a.provider AS account_provider
            {base}
            ORDER BY m.date_ts DESC, m.uid DESC
            LIMIT ? OFFSET ?
            """,
            (*params, max(1, min(limit, 200)), max(0, offset)),
        ).fetchall()
    return [dict(row) for row in rows], int(total)


def unread_total() -> int:
    with connection() as conn:
        return int(
            conn.execute(
                """
                SELECT COUNT(*) FROM messages m
                JOIN folders f ON f.account_id = m.account_id AND f.name = m.folder
                WHERE m.is_seen = 0 AND f.hidden = 0
                """
            ).fetchone()[0]
        )


def get_message_bounds(account_id: str, folder: str) -> dict[str, int]:
    with connection() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS count, MIN(uid) AS min_uid, MAX(uid) AS max_uid
            FROM messages WHERE account_id = ? AND folder = ?
            """,
            (account_id, folder),
        ).fetchone()
    return {
        "count": int(row["count"] or 0),
        "min_uid": int(row["min_uid"] or 0),
        "max_uid": int(row["max_uid"] or 0),
    }


# ---------------------------------------------------------------------------
# OAuth client registrations
# ---------------------------------------------------------------------------


def get_oauth_client(provider: str) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_clients WHERE provider = ?", (provider,)
        ).fetchone()
    return _row_to_dict(row)


def save_oauth_client(
    provider: str,
    client_id: str,
    client_secret_enc: str | None,
    tenant: str | None,
) -> None:
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO oauth_clients (provider, client_id, client_secret_enc, tenant, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(provider) DO UPDATE SET
                client_id = excluded.client_id,
                client_secret_enc = excluded.client_secret_enc,
                tenant = excluded.tenant,
                updated_at = excluded.updated_at
            """,
            (provider, client_id, client_secret_enc, tenant, now_iso()),
        )
