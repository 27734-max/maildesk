from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Self

from app import config, db
from app.mail import imap, service


class _FakeSession:
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> bool:
        return False


def _parsed_message(
    account_id: str,
    uid: int,
    *,
    folder: str = "INBOX",
    uidvalidity: int = 1,
    subject: str | None = None,
    is_seen: bool = False,
) -> dict[str, Any]:
    return {
        "id": db.message_local_id(account_id, folder, uidvalidity, uid),
        "account_id": account_id,
        "folder": folder,
        "uid": uid,
        "uidvalidity": uidvalidity,
        "message_id": f"<s2-{uid}@example.com>",
        "subject": subject or f"阶段二测试邮件 #{uid}",
        "from": [{"name": "Bob", "email": "bob@example.com"}],
        "to": [{"name": "Me", "email": "me@example.com"}],
        "cc": [],
        "reply_to": [],
        "date_ts": 1_700_000_000 + uid,
        "internal_date_ts": 1_700_000_000 + uid,
        "snippet": f"摘要内容 {uid}",
        "flags": ["\\Seen"] if is_seen else [],
        "is_seen": is_seen,
        "is_flagged": False,
        "is_answered": False,
        "size": 1024,
        "has_attachments": False,
    }


def _create_account(
    client,
    monkeypatch,
    *,
    email: str = "perf@example.com",
    folders: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    headers = {"x-maildesk-token": client.app.state.token}
    default_folders = folders or [
        {
            "name": "INBOX",
            "delimiter": "/",
            "flags": ["\\Inbox"],
            "special_use": "inbox",
            "selectable": True,
        }
    ]
    monkeypatch.setattr(service, "_probe_account", lambda _acc: default_folders)
    resp = client.post(
        "/api/accounts",
        headers=headers,
        json={
            "provider": "qq",
            "email": email,
            "display_name": "性能测试",
            "password": "app-password-123",
        },
    )
    assert resp.status_code == 200, resp.text
    return headers, resp.json()["account"]


# ---------------------------------------------------------------------------
# 1. SQLite list query column projection, indexes, FTS upsert & unified inbox
# ---------------------------------------------------------------------------


def test_list_messages_omits_large_body_columns(client, monkeypatch):
    _headers, account = _create_account(client, monkeypatch)
    msg = _parsed_message(account["id"], 1)
    db.upsert_messages([msg])
    db.save_message_body(
        msg["id"],
        body_html="<p>" + ("H" * 10000) + "</p>",
        body_text="T" * 10000,
        attachments=[{"filename": "big.pdf", "size": 99999}],
        inline_images=[{"cid": "img1", "file": "abc.inline0"}],
        snippet="缓存后摘要",
        has_attachments=True,
        raw_path="/tmp/fake.eml",
    )

    rows, total = db.list_messages(account_id=account["id"], folder="INBOX")
    assert total == 1
    row = rows[0]
    for large_col in (
        "body_html",
        "body_text",
        "attachments_json",
        "inline_json",
        "raw_path",
    ):
        assert large_col not in row, f"list_messages must not load {large_col}"
    assert row["subject"] == msg["subject"]
    assert row["snippet"] == "缓存后摘要"
    assert row["has_attachments"] == 1


def test_stage2_indexes_exist_and_idempotent(client):
    db.init_db()
    with db.connection() as conn:
        indexes = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }
    assert "idx_messages_unified_folder_date" in indexes
    assert "idx_messages_unread_folder" in indexes


def test_upsert_messages_skips_fts_trigger_when_text_unchanged(client, monkeypatch):
    _headers, account = _create_account(client, monkeypatch)
    msg = _parsed_message(account["id"], 2, subject="原始主题 Alpha", is_seen=False)
    db.upsert_messages([msg])

    # Install an audit trigger on the exact same columns as messages_fts_au.
    with db.connection() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS fts_audit (cnt INTEGER)")
        conn.execute("DELETE FROM fts_audit")
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_test_fts_audit
            AFTER UPDATE OF subject, body_text, snippet, from_json, to_json ON messages
            BEGIN
                INSERT INTO fts_audit(cnt) VALUES (1);
            END;
            """
        )

    try:
        # Update only flags/is_seen/size — text fields unchanged.
        changed_meta = {
            **msg,
            "is_seen": True,
            "flags": ["\\Seen"],
            "size": 2048,
        }
        added, updated = db.upsert_messages([changed_meta])
        assert (added, updated) == (0, 1)
        with db.connection() as conn:
            audit_count = conn.execute("SELECT COUNT(*) FROM fts_audit").fetchone()[0]
        assert audit_count == 0, "metadata-only conflict must not trigger FTS update"
        stored = db.get_message(msg["id"])
        assert stored is not None and stored["is_seen"] == 1 and stored["size"] == 2048

        # Now change subject — FTS trigger MUST fire.
        changed_text = {**changed_meta, "subject": "全新主题 Omega"}
        db.upsert_messages([changed_text])
        with db.connection() as conn:
            audit_count = conn.execute("SELECT COUNT(*) FROM fts_audit").fetchone()[0]
        assert audit_count == 1
        rows, total = db.list_messages(
            account_id=account["id"], folder="INBOX", query="Omega"
        )
        assert total == 1 and rows[0]["id"] == msg["id"]
    finally:
        with db.connection() as conn:
            conn.execute("DROP TRIGGER IF EXISTS trg_test_fts_audit")
            conn.execute("DROP TABLE IF EXISTS fts_audit")


def test_unified_inbox_matches_inbox_case_insensitively_and_excludes_hidden(
    client, monkeypatch
):
    _h1, acc1 = _create_account(
        client,
        monkeypatch,
        email="mixed@example.com",
        folders=[
            {
                "name": "Inbox",
                "delimiter": "/",
                "flags": ["\\Inbox"],
                "special_use": "inbox",
                "selectable": True,
            }
        ],
    )
    _h2, acc2 = _create_account(
        client,
        monkeypatch,
        email="hidden@example.com",
        folders=[
            {
                "name": "INBOX",
                "delimiter": "/",
                "flags": ["\\Inbox"],
                "special_use": "inbox",
                "selectable": True,
            }
        ],
    )
    m1 = _parsed_message(acc1["id"], 1, folder="Inbox", subject="小写收件箱邮件")
    m2 = _parsed_message(acc2["id"], 1, folder="INBOX", subject="隐藏收件箱邮件")
    db.upsert_messages([m1, m2])
    # Hide acc2's INBOX by replacing folders without INBOX.
    db.replace_folders(
        acc2["id"],
        [{"name": "Archive", "delimiter": "/", "flags": [], "special_use": "archive", "selectable": True}],
    )

    result = service.list_unified_inbox()
    ids = [item["id"] for item in result["messages"]]
    assert m1["id"] in ids
    assert m2["id"] not in ids


# ---------------------------------------------------------------------------
# 2. IMAP connection pool & async open_message \Seen writeback
# ---------------------------------------------------------------------------


def test_imap_pool_reuses_healthy_reconnects_dead_and_evicts(monkeypatch):
    pool = imap._ImapPool(idle_ttl=60.0, max_per_account=2)
    created: list[Any] = []

    class _FakeClient:
        def __init__(self, idx: int) -> None:
            self.idx = idx
            self.alive = True
            self.noop_calls = 0
            self.logout_calls = 0

        def noop(self):
            self.noop_calls += 1
            if not self.alive:
                raise OSError("connection reset")

        def logout(self):
            self.logout_calls += 1

    def fake_open(_account):
        c = _FakeClient(len(created) + 1)
        created.append(c)
        return c

    monkeypatch.setattr(imap, "open_imap", fake_open)
    monkeypatch.setattr(imap, "_IMAP_POOL", pool)

    account = {
        "id": "acc-pool-1",
        "imap_host": "imap.example.com",
        "imap_port": 993,
        "imap_ssl": True,
        "username": "u",
        "secret_enc": "enc-v1",
    }

    # 1. Reuse healthy connection.
    with imap.imap_session(account) as c1:
        assert c1.idx == 1
    with imap.imap_session(account) as c2:
        assert c2 is c1
        assert c2.noop_calls == 1
    assert len(created) == 1

    # 2. Dead connection fails noop -> closed and replaced with a fresh one.
    c1.alive = False
    with imap.imap_session(account) as c3:
        assert c3.idx == 2
        assert c1.logout_calls == 1
    assert len(created) == 2

    # 3. Evicting account closes pooled connection.
    evicted = imap.evict_account_connections("acc-pool-1")
    assert evicted == 1
    assert c3.logout_calls == 1
    with imap.imap_session(account) as c4:
        assert c4.idx == 3

    # 4. Probe accounts are never pooled.
    probe_account = {**account, "id": "probe"}
    with imap.imap_session(probe_account) as cp:
        assert cp.idx == 4
    assert cp.logout_calls == 1

    imap.close_all_connections()
    assert c4.logout_calls == 1


def test_open_cached_message_returns_immediately_and_syncs_seen_async(
    client, monkeypatch
):
    _headers, account = _create_account(client, monkeypatch)
    msg = _parsed_message(account["id"], 77, is_seen=False)
    db.upsert_messages([msg])
    db.save_message_body(
        msg["id"],
        body_html="<p>Hello cached</p>",
        body_text="Hello cached",
        attachments=[],
        inline_images=[],
        snippet="Hello cached",
        has_attachments=False,
        raw_path=None,
    )

    gate = threading.Event()
    done = threading.Event()
    seen_calls: list[tuple[int, list[str]]] = []

    monkeypatch.setattr(service.imap, "imap_session", lambda _acc: _FakeSession())
    monkeypatch.setattr(
        service.imap, "select_folder", lambda _c, _f, readonly=False: 1
    )

    def fake_add_flags(_c, uid, flags):
        gate.wait(timeout=3.0)
        seen_calls.append((int(uid), list(flags)))
        done.set()

    monkeypatch.setattr(service.imap, "add_flags", fake_add_flags)

    start = time.monotonic()
    detail = service.open_message(msg["id"], mark_read=True)
    elapsed = time.monotonic() - start

    assert detail["is_seen"] is True
    assert elapsed < 1.0, "cached open_message must not block on remote IMAP \\Seen"
    gate.set()
    assert done.wait(timeout=3.0), "background \\Seen sync should complete"
    assert seen_calls == [(77, ["\\Seen"])]


# ---------------------------------------------------------------------------
# 3. Frontend concurrency & background sync guards
# ---------------------------------------------------------------------------


def test_frontend_stage2_concurrency_and_background_sync_guards():
    js_root = Path(__file__).resolve().parent.parent / "app" / "static" / "js"
    app_js = "\n".join(
        path.read_text(encoding="utf-8") for path in sorted(js_root.rglob("*.js"))
    )
    assert "async function runWithConcurrency(" in app_js
    assert "await runWithConcurrency([...state.accounts], 3," in app_js
    assert "async function syncBackgroundTick()" in app_js
    assert "/api/cache/stats" in app_js
    assert "/api/cache/clear" in app_js
    assert "clear-body-cache" in app_js


# ---------------------------------------------------------------------------
# 4. raw/ disk cache cleanup, orphan cleanup & streaming FileResponse
# ---------------------------------------------------------------------------


def test_uidvalidity_rebuild_cleans_old_raw_and_inline_files(client, monkeypatch):
    _headers, account = _create_account(client, monkeypatch)
    account_id = account["id"]
    old_msg = _parsed_message(account_id, 5, uidvalidity=1)
    db.upsert_messages([old_msg])
    db.set_folder_uidvalidity(account_id, "INBOX", 1)

    raw_dir = config.RAW_DIR / account_id
    raw_dir.mkdir(parents=True, exist_ok=True)
    old_eml = raw_dir / f"{old_msg['id']}.eml"
    old_inline = raw_dir / f"{old_msg['id']}.inline0"
    old_eml.write_bytes(b"old raw")
    old_inline.write_bytes(b"old inline")
    db.save_message_body(
        old_msg["id"],
        body_html="<p>old</p>",
        body_text="old",
        attachments=[],
        inline_images=[{"cid": "x", "file": old_inline.name, "content_type": "image/png"}],
        snippet="old",
        has_attachments=False,
        raw_path=str(old_eml),
    )

    monkeypatch.setattr(service.imap, "imap_session", lambda _acc: _FakeSession())
    monkeypatch.setattr(
        service.imap, "select_folder", lambda _c, _f, readonly=False: 2
    )
    monkeypatch.setattr(service.imap, "search_all_uids", lambda _c: [1])
    monkeypatch.setattr(
        service.imap,
        "fetch_messages",
        lambda _c, uids, **_kw: [_parsed_message(account_id, 1, uidvalidity=2)],
    )
    monkeypatch.setattr(service.imap, "fetch_flags", lambda _c, _uids: {})
    monkeypatch.setattr(service.imap, "message_count", lambda _c, _f: 1)

    service.sync_folder(account_id, "INBOX", "new")
    assert not old_eml.exists(), "UIDVALIDITY rebuild must delete old .eml cache"
    assert not old_inline.exists(), "UIDVALIDITY rebuild must delete old .inline cache"


def test_cache_stats_and_clear_body_cache_preserves_accounts_and_index(
    client, monkeypatch
):
    headers, account = _create_account(client, monkeypatch)
    account_id = account["id"]
    msg = _parsed_message(account_id, 9)
    db.upsert_messages([msg])

    before_stats = client.get("/api/cache/stats", headers=headers).json()

    raw_dir = config.RAW_DIR / account_id
    raw_dir.mkdir(parents=True, exist_ok=True)
    eml = raw_dir / f"{msg['id']}.eml"
    orphan = raw_dir / "orphan-file.eml"
    eml.write_bytes(b"A" * 500)
    orphan.write_bytes(b"B" * 300)
    db.save_message_body(
        msg["id"],
        body_html="<p>cached</p>",
        body_text="cached",
        attachments=[],
        inline_images=[],
        snippet="cached",
        has_attachments=False,
        raw_path=str(eml),
    )

    stats = client.get("/api/cache/stats", headers=headers)
    assert stats.status_code == 200
    assert stats.json()["files"] == before_stats["files"] + 2
    assert stats.json()["bytes"] == before_stats["bytes"] + 800
    assert stats.json()["cached_messages"] == 1

    cleared = client.post("/api/cache/clear", headers=headers)
    assert cleared.status_code == 200
    payload = cleared.json()
    assert payload["removed_files"] == before_stats["files"] + 2
    assert payload["freed_bytes"] == before_stats["bytes"] + 800
    assert payload["reset_messages"] == 1
    assert not eml.exists()
    assert not orphan.exists()
    assert client.get("/api/cache/stats", headers=headers).json()["files"] == 0

    # Account, credentials and message index row must remain untouched.
    acc_row = db.get_account(account_id)
    assert acc_row is not None and acc_row["secret_enc"]
    msg_row = db.get_message(msg["id"])
    assert msg_row is not None
    assert msg_row["body_cached"] == 0
    assert msg_row["raw_path"] is None
    assert msg_row["subject"] == msg["subject"]


def test_raw_and_inline_endpoints_stream_files(client, monkeypatch):
    headers, account = _create_account(client, monkeypatch)
    account_id = account["id"]
    msg = _parsed_message(account_id, 15, subject="流式下载测试")
    db.upsert_messages([msg])

    raw_dir = config.RAW_DIR / account_id
    raw_dir.mkdir(parents=True, exist_ok=True)
    eml = raw_dir / f"{msg['id']}.eml"
    inline_file = raw_dir / f"{msg['id']}.inline0"
    eml_bytes = b"From: a@example.com\r\nSubject: Stream\r\n\r\nBody"
    png_bytes = b"\x89PNG\r\n\x1a\nfake-png-bytes"
    eml.write_bytes(eml_bytes)
    inline_file.write_bytes(png_bytes)
    db.save_message_body(
        msg["id"],
        body_html='<img src="cid:pic1">',
        body_text="Body",
        attachments=[],
        inline_images=[
            {"cid": "pic1", "file": inline_file.name, "content_type": "image/png"}
        ],
        snippet="Body",
        has_attachments=False,
        raw_path=str(eml),
    )

    raw_resp = client.get(f"/api/messages/{msg['id']}/raw", headers=headers)
    assert raw_resp.status_code == 200
    assert raw_resp.content == eml_bytes
    assert "message/rfc822" in raw_resp.headers["content-type"]

    inline_url = service._inline_url(msg["id"], 0)
    inline_resp = client.get(inline_url)
    assert inline_resp.status_code == 200
    assert inline_resp.content == png_bytes
    assert inline_resp.headers["content-type"] == "image/png"
    assert "attachment" in inline_resp.headers["content-disposition"]
