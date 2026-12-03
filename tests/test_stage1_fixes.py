from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path
from typing import Any, Self

import desktop
from app import config, db
from app.mail import imap, service


class FakeSession:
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
    is_flagged: bool = False,
) -> dict[str, Any]:
    flags: list[str] = []
    if is_seen:
        flags.append("\\Seen")
    if is_flagged:
        flags.append("\\Flagged")
    return {
        "id": db.message_local_id(account_id, folder, uidvalidity, uid),
        "account_id": account_id,
        "folder": folder,
        "uid": uid,
        "uidvalidity": uidvalidity,
        "message_id": f"<msg-{uid}@example.com>",
        "subject": subject or f"邮件 #{uid}",
        "from": [{"name": "Alice", "email": "alice@example.com"}],
        "to": [{"name": "Me", "email": "me@example.com"}],
        "cc": [],
        "reply_to": [],
        "date_ts": 1_700_000_000 + uid,
        "internal_date_ts": 1_700_000_000 + uid,
        "snippet": f"正文摘要 {uid}",
        "flags": flags,
        "is_seen": is_seen,
        "is_flagged": is_flagged,
        "is_answered": False,
        "size": 512,
        "has_attachments": False,
    }


def _create_custom_account(client, monkeypatch) -> tuple[dict[str, str], dict[str, Any]]:
    headers = {"x-maildesk-token": client.app.state.token}
    monkeypatch.setattr(
        service,
        "_probe_account",
        lambda _account: [
            {
                "name": "INBOX",
                "delimiter": "/",
                "flags": ["\\Inbox"],
                "special_use": "inbox",
                "selectable": True,
            }
        ],
    )
    response = client.post(
        "/api/accounts",
        headers=headers,
        json={
            "provider": "custom",
            "email": "ops@corp.example.com",
            "display_name": "运维邮箱",
            "password": "initial-secret-password",
            "username": "ops-login",
            "imap_host": "imap.corp.example.com",
            "imap_port": 1143,
            "imap_ssl": False,
            "smtp_host": "smtp.corp.example.com",
            "smtp_port": 2525,
            "smtp_security": "starttls",
            "save_sent": False,
        },
    )
    assert response.status_code == 200, response.text
    return headers, response.json()["account"]


# ---------------------------------------------------------------------------
# 1. Custom account settings echo & save overwrite bug
# ---------------------------------------------------------------------------


def test_custom_account_serialize_exposes_non_sensitive_connection_fields(
    client, monkeypatch
):
    headers, account = _create_custom_account(client, monkeypatch)
    assert account["imap_host"] == "imap.corp.example.com"
    assert account["imap_port"] == 1143
    assert account["imap_ssl"] is False
    assert account["smtp_host"] == "smtp.corp.example.com"
    assert account["smtp_port"] == 2525
    assert account["smtp_security"] == "starttls"
    assert account["username"] == "ops-login"
    assert "secret_enc" not in account
    assert "password" not in account

    bootstrap = client.get("/api/bootstrap", headers=headers).json()
    boot_account = bootstrap["accounts"][0]
    assert boot_account["imap_port"] == 1143
    assert boot_account["imap_ssl"] is False
    assert boot_account["smtp_port"] == 2525
    assert boot_account["smtp_security"] == "starttls"
    assert boot_account["username"] == "ops-login"
    assert "secret_enc" not in boot_account
    assert "password" not in boot_account


def test_custom_account_edit_signature_preserves_ports_and_skips_probe(
    client, monkeypatch
):
    headers, account = _create_custom_account(client, monkeypatch)
    probe_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        service, "_probe_account", lambda candidate: probe_calls.append(candidate) or []
    )

    # Case A: only non-connection fields sent.
    resp = client.patch(
        f"/api/accounts/{account['id']}",
        headers=headers,
        json={
            "display_name": "运维总控",
            "signature": "Best regards,\nOps Team",
            "save_sent": True,
        },
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()["account"]
    assert probe_calls == [], "editing signature/display_name/save_sent must not probe"
    assert updated["display_name"] == "运维总控"
    assert updated["signature"] == "Best regards,\nOps Team"
    assert updated["save_sent"] is True
    assert updated["imap_port"] == 1143
    assert updated["imap_ssl"] is False
    assert updated["smtp_port"] == 2525
    assert updated["smtp_security"] == "starttls"
    assert updated["username"] == "ops-login"

    # Case B: unchanged connection fields sent alongside signature change.
    resp2 = client.patch(
        f"/api/accounts/{account['id']}",
        headers=headers,
        json={
            "signature": "Second signature",
            "imap_host": "imap.corp.example.com",
            "imap_port": 1143,
            "imap_ssl": False,
            "smtp_host": "smtp.corp.example.com",
            "smtp_port": 2525,
            "smtp_security": "starttls",
            "username": "ops-login",
        },
    )
    assert resp2.status_code == 200, resp2.text
    assert probe_calls == [], "unchanged connection fields must not trigger probe"
    assert resp2.json()["account"]["imap_port"] == 1143
    assert resp2.json()["account"]["smtp_port"] == 2525


def test_custom_account_edit_connection_or_password_triggers_probe(client, monkeypatch):
    headers, account = _create_custom_account(client, monkeypatch)
    probe_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        service, "_probe_account", lambda candidate: probe_calls.append(candidate) or []
    )

    resp = client.patch(
        f"/api/accounts/{account['id']}",
        headers=headers,
        json={"smtp_port": 587, "smtp_security": "starttls"},
    )
    assert resp.status_code == 200, resp.text
    assert len(probe_calls) == 1
    assert resp.json()["account"]["smtp_port"] == 587

    resp2 = client.patch(
        f"/api/accounts/{account['id']}",
        headers=headers,
        json={"password": "new-secret-password"},
    )
    assert resp2.status_code == 200, resp2.text
    assert len(probe_calls) == 2


# ---------------------------------------------------------------------------
# 2. IMAP incremental sync UID gap, EXPUNGE reconciliation & flag refresh
# ---------------------------------------------------------------------------


def test_incremental_sync_over_50_messages_has_no_uid_gap(client, monkeypatch):
    _headers, account = _create_custom_account(client, monkeypatch)
    db.upsert_messages([_parsed_message(account["id"], uid) for uid in range(1, 11)])
    server_uids = list(range(1, 131))  # 120 new messages: 11..130
    batches: list[list[int]] = []

    monkeypatch.setattr(service.imap, "imap_session", lambda _acc: FakeSession())
    monkeypatch.setattr(
        service.imap, "select_folder", lambda _c, _f, readonly=False: 1
    )
    monkeypatch.setattr(
        service.imap,
        "search_new_uids",
        lambda _c, after_uid: [uid for uid in server_uids if uid > after_uid],
    )
    monkeypatch.setattr(
        service.imap,
        "search_uid_range",
        lambda _c, start, end: [uid for uid in server_uids if start <= uid <= end],
    )

    def fake_fetch(_c, uids, **_kw):
        batches.append(list(uids))
        return [_parsed_message(account["id"], uid) for uid in uids]

    monkeypatch.setattr(service.imap, "fetch_messages", fake_fetch)
    monkeypatch.setattr(service.imap, "fetch_flags", lambda _c, _uids: {})
    monkeypatch.setattr(service.imap, "message_count", lambda _c, _f: len(server_uids))

    r1 = service.sync_folder(account["id"], "INBOX", "new", limit=50)
    assert batches[-1] == list(range(11, 61))
    assert r1["added"] == 50
    assert r1["has_more"] is True

    r2 = service.sync_folder(account["id"], "INBOX", "new", limit=50)
    assert batches[-1] == list(range(61, 111))
    assert r2["added"] == 50
    assert r2["has_more"] is True

    r3 = service.sync_folder(account["id"], "INBOX", "new", limit=50)
    assert batches[-1] == list(range(111, 131))
    assert r3["added"] == 20
    assert r3["has_more"] is False

    stored_uids = db.list_uids_in_range(account["id"], "INBOX", 1, 200)
    assert stored_uids == list(range(1, 131)), "must contain all 130 UIDs with zero gaps"


def test_expunge_reconciliation_removes_deleted_messages_and_raw_cache(
    client, monkeypatch
):
    _headers, account = _create_custom_account(client, monkeypatch)
    account_id = account["id"]
    db.upsert_messages([_parsed_message(account_id, uid) for uid in (10, 11, 12, 13)])

    # Create cached .eml and inline files for UID 11 (will be expunged) and UID 12 (kept).
    raw_dir = config.RAW_DIR / account_id
    raw_dir.mkdir(parents=True, exist_ok=True)
    msg11_id = db.message_local_id(account_id, "INBOX", 1, 11)
    msg12_id = db.message_local_id(account_id, "INBOX", 1, 12)
    eml11 = raw_dir / f"{msg11_id}.eml"
    inline11 = raw_dir / f"{msg11_id}.inline0"
    eml12 = raw_dir / f"{msg12_id}.eml"
    eml11.write_bytes(b"raw 11")
    inline11.write_bytes(b"img 11")
    eml12.write_bytes(b"raw 12")
    db.save_message_body(
        msg11_id,
        body_html="<p>11</p>",
        body_text="11",
        attachments=[],
        inline_images=[{"cid": "c1", "file": inline11.name, "content_type": "image/png"}],
        snippet="11",
        has_attachments=False,
        raw_path=str(eml11),
    )
    db.save_raw_path(msg12_id, str(eml12))

    # Server has older unsynced UIDs 1..9 and current UIDs 10, 12, 13 (UID 11 was expunged).
    server_uids = [*range(1, 10), 10, 12, 13]
    monkeypatch.setattr(service.imap, "imap_session", lambda _acc: FakeSession())
    monkeypatch.setattr(
        service.imap, "select_folder", lambda _c, _f, readonly=False: 1
    )
    monkeypatch.setattr(service.imap, "search_new_uids", lambda _c, _after: [])
    monkeypatch.setattr(
        service.imap,
        "search_uid_range",
        lambda _c, start, end: [uid for uid in server_uids if start <= uid <= end],
    )
    monkeypatch.setattr(service.imap, "fetch_messages", lambda *_a, **_kw: [])
    monkeypatch.setattr(service.imap, "fetch_flags", lambda _c, _uids: {})
    monkeypatch.setattr(service.imap, "message_count", lambda _c, _f: len(server_uids))

    result = service.sync_folder(account_id, "INBOX", "new")
    assert result["removed"] == 1
    assert db.get_message(msg11_id) is None
    assert db.get_message(msg12_id) is not None
    assert not eml11.exists(), "expunged message .eml must be deleted"
    assert not inline11.exists(), "expunged message inline cache must be deleted"
    assert eml12.exists(), "surviving message .eml must remain intact"
    assert result["has_more"] is True  # older UIDs 1..9 still exist on server


def test_flag_refresh_covers_beyond_30_and_older_unread_flagged(client, monkeypatch):
    _headers, account = _create_custom_account(client, monkeypatch)
    account_id = account["id"]
    msgs = [
        _parsed_message(
            account_id,
            uid,
            is_seen=(uid != 5),
            is_flagged=(uid == 10),
        )
        for uid in range(1, 231)
    ]
    db.upsert_messages(msgs)

    requested_flag_uids: list[list[int]] = []

    def fake_fetch_flags(_c, uids):
        requested_flag_uids.append(list(uids))
        return {
            5: ["\\Seen"],       # older unread became read on another device
            10: ["\\Seen"],      # older starred became unstarred
            45: ["\\Seen", "\\Flagged"],  # beyond old 30 limit became starred
        }

    monkeypatch.setattr(service.imap, "imap_session", lambda _acc: FakeSession())
    monkeypatch.setattr(
        service.imap, "select_folder", lambda _c, _f, readonly=False: 1
    )
    monkeypatch.setattr(service.imap, "search_new_uids", lambda _c, _after: [])
    monkeypatch.setattr(
        service.imap,
        "search_uid_range",
        lambda _c, start, end: list(range(start, end + 1)),
    )
    monkeypatch.setattr(service.imap, "fetch_messages", lambda *_a, **_kw: [])
    monkeypatch.setattr(service.imap, "fetch_flags", fake_fetch_flags)
    monkeypatch.setattr(service.imap, "message_count", lambda _c, _f: 230)

    result = service.sync_folder(account_id, "INBOX", "new")
    assert len(requested_flag_uids) == 1
    uid_set = set(requested_flag_uids[0])
    assert 45 in uid_set
    assert 5 in uid_set
    assert 10 in uid_set
    assert result["flags_updated"] == 3
    assert db.get_message(db.message_local_id(account_id, "INBOX", 1, 5))["is_seen"] == 1
    assert db.get_message(db.message_local_id(account_id, "INBOX", 1, 10))["is_flagged"] == 0
    assert db.get_message(db.message_local_id(account_id, "INBOX", 1, 45))["is_flagged"] == 1


def test_imap_search_uid_range():
    class _FakeClient:
        def __init__(self) -> None:
            self.calls: list[Any] = []

        def search(self, criteria):
            self.calls.append(criteria)
            return [9, 10, 12, 13, 14]

    fake = _FakeClient()
    assert imap.search_uid_range(fake, 10, 13) == [10, 12, 13]
    assert fake.calls == [["UID", "10:13"]]


# ---------------------------------------------------------------------------
# 3 & 4. Frontend status sync, race guards & compose close confirmation
# ---------------------------------------------------------------------------


def test_frontend_guards_present():
    js_root = Path(__file__).resolve().parent.parent / "app" / "static" / "js"
    app_js = "\n".join(
        path.read_text(encoding="utf-8") for path in sorted(js_root.rglob("*.js"))
    )
    # 1. Custom settings UI fields
    assert "settingsImapSecurity" in app_js
    assert "settingsSmtpSecurity" in app_js
    assert "settingsUsername" in app_js
    # 3. Sync status bar refresh & race guards
    assert "starInFlight" in app_js
    assert "state.selectedAccountId === accountId" in app_js
    assert "&& state.folder === folder" in app_js
    assert "applyBootstrapData(await api('/api/bootstrap'))" in app_js
    # 4. Compose dirty check & close confirmation
    assert "function isComposeDirty()" in app_js
    assert "window.confirm('当前邮件草稿尚未发送" in app_js
    assert "closeModal({ force: true })" in app_js


# ---------------------------------------------------------------------------
# 5. Desktop single-instance wake-up & rotating log handler
# ---------------------------------------------------------------------------


def test_desktop_wake_endpoint_requires_header_and_invokes_callback(client):
    # Missing wake header is rejected.
    resp_forbidden = client.post("/desktop/wake")
    assert resp_forbidden.status_code == 403

    # With header but no desktop callback registered (headless mode).
    resp_headless = client.post("/desktop/wake", headers={"X-MailDesk-Wake": "1"})
    assert resp_headless.status_code == 200
    assert resp_headless.json() == {"ok": True, "woken": False}

    # With desktop wake callback registered.
    woken = {"count": 0}
    client.app.state.wake_callback = lambda: woken.__setitem__(
        "count", woken["count"] + 1
    )
    try:
        resp_woken = client.post("/desktop/wake", headers={"X-MailDesk-Wake": "1"})
        assert resp_woken.status_code == 200
        assert resp_woken.json() == {"ok": True, "woken": True}
        assert woken["count"] == 1
    finally:
        client.app.state.wake_callback = None


def test_desktop_main_wakes_existing_instance_and_exits(tmp_path, monkeypatch):
    monkeypatch.setenv("MAILDESK_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(desktop, "_enable_high_dpi", lambda: None)
    monkeypatch.setattr(desktop, "_configure_logging", lambda _dir: None)
    monkeypatch.setattr(desktop, "_acquire_single_instance_mutex", lambda _p: (None, False))
    monkeypatch.setattr(desktop, "_release_single_instance_mutex", lambda _h: None)
    monkeypatch.setattr(desktop, "_is_port_open", lambda _p: True)
    monkeypatch.setattr(desktop, "_is_health_ready", lambda _p: True)

    wake_calls: list[int] = []
    monkeypatch.setattr(
        desktop, "_request_wake", lambda port: wake_calls.append(port) or True
    )
    # Ensure TrayController is never instantiated when waking an existing instance.
    monkeypatch.setattr(
        desktop,
        "TrayController",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("should not create second tray")),
    )

    rc = desktop.main()
    assert rc == 0
    assert wake_calls == [desktop.DEFAULT_PORT]


def test_desktop_logging_uses_rotating_file_handler(tmp_path):
    root = logging.getLogger()
    handler = desktop._configure_logging(tmp_path, max_bytes=256, backup_count=3)
    try:
        assert isinstance(handler, logging.handlers.RotatingFileHandler)
        assert handler.maxBytes == 256
        assert handler.backupCount == 3
        assert (handler.encoding or "").lower() == "utf-8"
        for i in range(25):
            logging.getLogger("maildesk.test").info("轮转日志测试行 %02d %s", i, "x" * 30)
        handler.flush()
        assert (tmp_path / "maildesk.log").is_file()
        assert (tmp_path / "maildesk.log.1").is_file()
    finally:
        root.removeHandler(handler)
        handler.close()
