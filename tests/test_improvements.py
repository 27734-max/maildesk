from __future__ import annotations

import importlib.util
import os
import shutil
import smtplib
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from app import db
from app.config import KEY_PATH
from app.mail import imap, parser, service, smtp
from app.security import decrypt_text, encrypt_text, reset_cache

PROJECT_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def fake_folders():
    return [
        {
            "name": "INBOX",
            "delimiter": "/",
            "flags": ["\\Inbox"],
            "special_use": "inbox",
            "selectable": True,
        },
        {
            "name": "Sent",
            "delimiter": "/",
            "flags": ["\\Sent"],
            "special_use": "sent",
            "selectable": True,
        },
    ]


def create_account(client, monkeypatch, email="user@example.com"):
    monkeypatch.setattr(service, "_probe_account", lambda _account: fake_folders())
    response = client.post(
        "/api/accounts",
        json={
            "provider": "qq",
            "email": email,
            "display_name": "测试用户",
            "password": "demo-auth-code",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["account"]


def parsed_message(
    account_id: str, uid: int, *, subject: str = "测试邮件主题", is_seen: bool = False
):
    uidvalidity = 1
    return {
        "id": db.message_local_id(account_id, "INBOX", uidvalidity, uid),
        "account_id": account_id,
        "folder": "INBOX",
        "uid": uid,
        "uidvalidity": uidvalidity,
        "message_id": f"<msg{uid}@example.com>",
        "in_reply_to": None,
        "references_header": None,
        "subject": subject,
        "from": [{"name": "周予安", "email": "zhou@example.com"}],
        "to": [{"name": "测试用户", "email": "user@example.com"}],
        "cc": [],
        "reply_to": [],
        "date_ts": int(time.time()),
        "internal_date_ts": int(time.time()),
        "snippet": "预览内容",
        "flags": [] if not is_seen else ["\\Seen"],
        "is_seen": is_seen,
        "is_flagged": False,
        "is_answered": False,
        "size": 1200,
        "has_attachments": False,
    }


class FakeSession:
    def __enter__(self):
        return object()

    def __exit__(self, *_exc):
        return False


# ---------------------------------------------------------------------------
# 2. Folders that vanish from an IMAP LIST must not delete cached mail
# ---------------------------------------------------------------------------


def test_replace_folders_hides_instead_of_deleting(client, monkeypatch):
    account = create_account(client, monkeypatch)
    db.upsert_messages([parsed_message(account["id"], 1)])

    # A truncated LIST response only contains INBOX.
    db.replace_folders(account["id"], [fake_folders()[0]])

    assert db.get_message(db.message_local_id(account["id"], "INBOX", 1, 1)) is not None
    visible = {folder["name"] for folder in db.list_folders(account["id"])}
    assert visible == {"INBOX"}
    everything = {
        folder["name"]: folder
        for folder in db.list_folders(account["id"], include_hidden=True)
    }
    assert everything["Sent"]["hidden"] is True

    # When the folder returns, it becomes visible again with its cache intact.
    db.replace_folders(account["id"], fake_folders())
    assert {folder["name"] for folder in db.list_folders(account["id"])} == {
        "INBOX",
        "Sent",
    }


# ---------------------------------------------------------------------------
# 8. Full-text search: FTS for long queries, escaped LIKE for short ones
# ---------------------------------------------------------------------------


def test_fts_search_and_like_escaping(client, monkeypatch):
    account = create_account(client, monkeypatch)
    message = parsed_message(account["id"], 3)
    db.upsert_messages([message])
    db.save_message_body(
        message["id"],
        body_html=None,
        body_text="这是一封测试邮件正文，包含唯一的检索词猕猴桃",
        attachments=[],
        inline_images=[],
        snippet="测试邮件",
        has_attachments=False,
        raw_path=None,
    )

    assert db.FTS_ENABLED is True, "SQLite trigram tokenizer should be available"

    # Four characters -> FTS path.
    _rows, total = db.list_messages(
        account_id=account["id"], folder="INBOX", query="测试邮件"
    )
    assert total == 1

    # Two characters -> LIKE fallback still works on Chinese text.
    _rows, total = db.list_messages(
        account_id=account["id"], folder="INBOX", query="猕猴"
    )
    assert total == 1

    # A wildcard typed by the user is treated literally.
    _rows, total = db.list_messages(account_id=account["id"], folder="INBOX", query="%")
    assert total == 0


# ---------------------------------------------------------------------------
# 一键已读
# ---------------------------------------------------------------------------


def test_mark_all_read_marks_server_then_local(client, monkeypatch):
    account = create_account(client, monkeypatch)
    db.upsert_messages(
        [parsed_message(account["id"], 1), parsed_message(account["id"], 2)]
    )
    applied: dict[str, object] = {}

    monkeypatch.setattr(service.imap, "imap_session", lambda _account: FakeSession())
    monkeypatch.setattr(
        service.imap, "select_folder", lambda _client, _folder, readonly=False: 1
    )

    def fake_add_flags(_client, uids, flags):
        applied["uids"] = list(uids)
        applied["flags"] = flags

    monkeypatch.setattr(service.imap, "add_flags", fake_add_flags)

    response = client.post(
        f"/api/accounts/{account['id']}/read-all", json={"folder": "INBOX"}
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["marked"] == 2
    assert applied["uids"] == [1, 2]
    assert applied["flags"] == ["\\Seen"]

    unread = client.get(
        f"/api/accounts/{account['id']}/messages?folder=INBOX&filter=unread"
    ).json()
    assert unread["total"] == 0
    assert payload["account"]["total_unread"] == 0


def test_mark_all_read_failure_keeps_messages_unread(client, monkeypatch):
    account = create_account(client, monkeypatch)
    db.upsert_messages([parsed_message(account["id"], 1)])

    class FailingSession(FakeSession):
        def __enter__(self):
            raise service.MailError("网络不可用", code="network_error", status_code=502)

    monkeypatch.setattr(service.imap, "imap_session", lambda _account: FailingSession())

    response = client.post(
        f"/api/accounts/{account['id']}/read-all", json={"folder": "INBOX"}
    )
    assert response.status_code == 502
    unread = client.get(
        f"/api/accounts/{account['id']}/messages?folder=INBOX&filter=unread"
    ).json()
    assert unread["total"] == 1


# ---------------------------------------------------------------------------
# 5. Inline images live on disk and are served through signed URLs
# ---------------------------------------------------------------------------


def test_inline_images_are_externalized_and_signed(client, monkeypatch):
    account = create_account(client, monkeypatch)
    message = parsed_message(account["id"], 4)
    db.upsert_messages([message])
    stored = service._cache_inline(
        account["id"],
        message["id"],
        [
            {
                "cid": "logo",
                "part": "1",
                "content_type": "image/png",
                "data": b"\x89PNG-inline-bytes",
            }
        ],
    )
    assert len(stored) == 1
    db.save_message_body(
        message["id"],
        body_html='<p>正文</p><img src="cid:logo">',
        body_text="正文",
        attachments=[],
        inline_images=stored,
        snippet="正文",
        has_attachments=False,
        raw_path=None,
    )

    detail = service.serialize_detail(db.get_message(message["id"]))
    assert "body_html" not in detail
    assert detail["body_url"].startswith(f"/api/messages/{message['id']}/body?k=")
    url = detail["inline_images"][0]["url"]
    token = url.split("k=", 1)[1]
    assert service.verify_inline_token(message["id"], 0, token) is True
    assert service.verify_inline_token(message["id"], 0, "nope") is False

    # The body document is served with its own CSP and rewrites cid to the
    # signed inline endpoint.
    body = client.get(detail["body_url"], headers={"X-MailDesk-Token": ""})
    assert body.status_code == 200
    csp = body.headers["content-security-policy"]
    assert "script-src 'nonce-" in csp
    assert "default-src 'none'" in csp
    assert "cid:logo" not in body.text
    assert "/inline/0?k=" in body.text
    wrong = client.get(
        f"/api/messages/{message['id']}/body?k=wrong",
        headers={"X-MailDesk-Token": ""},
    )
    assert wrong.status_code == 401

    # The sandboxed iframe cannot send the session header, so the signed URL
    # must work without it and fail with a bad signature.
    ok = client.get(url, headers={"X-MailDesk-Token": ""})
    assert ok.status_code == 200
    assert ok.content == b"\x89PNG-inline-bytes"
    bad = client.get(
        f"/api/messages/{message['id']}/inline/0?k=wrong",
        headers={"X-MailDesk-Token": ""},
    )
    assert bad.status_code == 401


def _raw_with_inline_and_attachment() -> bytes:
    from email import policy
    from email.message import EmailMessage

    msg = EmailMessage(policy=policy.default)
    msg["Subject"] = "inline"
    msg.set_content("plain")
    msg.add_alternative('<p>html <img src="cid:logo"></p>', subtype="html")
    msg.get_payload()[1].add_related(
        b"\x89PNG-data", maintype="image", subtype="png", cid="<logo>"
    )
    msg.add_attachment(
        b"attachment contents",
        maintype="application",
        subtype="pdf",
        filename="file.pdf",
    )
    return msg.as_bytes()


def test_attachments_can_be_extracted_by_part_number():
    raw = _raw_with_inline_and_attachment()
    assert parser.attachment_payload(raw, "2") == b"attachment contents"
    with pytest.raises(IndexError):
        parser.attachment_payload(raw, "9")


# ---------------------------------------------------------------------------
# 7. Incremental sync uses UID ranges instead of SEARCH ALL
# ---------------------------------------------------------------------------


def test_sync_new_uses_uid_range_and_skips_full_search(client, monkeypatch):
    account = create_account(client, monkeypatch)
    db.upsert_messages([parsed_message(account["id"], 5)])
    calls = {"all": 0, "new": [], "fetched": []}

    monkeypatch.setattr(service.imap, "imap_session", lambda _account: FakeSession())
    monkeypatch.setattr(
        service.imap, "select_folder", lambda _client, _folder, readonly=False: 1
    )

    def fake_all(_client):
        calls["all"] += 1
        return [1]

    def fake_new(_client, after_uid):
        calls["new"].append(after_uid)
        return [7]

    def fake_fetch(_client, uids, **_kwargs):
        calls["fetched"].append(list(uids))
        return [parsed_message(account["id"], 7, subject="新邮件")]

    monkeypatch.setattr(service.imap, "search_all_uids", fake_all)
    monkeypatch.setattr(service.imap, "search_new_uids", fake_new)
    monkeypatch.setattr(service.imap, "fetch_messages", fake_fetch)
    monkeypatch.setattr(service.imap, "fetch_flags", lambda _c, _uids: {})
    monkeypatch.setattr(service.imap, "message_count", lambda _c, _folder: 2)

    result = service.sync_folder(account["id"], "INBOX", "new")
    assert calls["all"] == 0, "incremental sync must not search all UIDs"
    assert calls["new"] == [5]
    assert calls["fetched"] == [[7]]
    assert result["added"] == 1
    assert result["mode"] == "new"
    assert result["has_more"] is False


def test_sync_new_does_not_refetch_newest_30(client, monkeypatch):
    """The old implementation always re-fetched the newest 30 envelopes."""
    account = create_account(client, monkeypatch)
    db.upsert_messages([parsed_message(account["id"], 9, is_seen=True)])
    fetched: list[list[int]] = []

    monkeypatch.setattr(service.imap, "imap_session", lambda _account: FakeSession())
    monkeypatch.setattr(
        service.imap, "select_folder", lambda _client, _folder, readonly=False: 1
    )
    monkeypatch.setattr(service.imap, "search_new_uids", lambda _c, _after: [])
    monkeypatch.setattr(service.imap, "search_all_uids", lambda _c: [])
    monkeypatch.setattr(
        service.imap,
        "fetch_messages",
        lambda _c, uids, **_kw: fetched.append(list(uids)) or [],
    )
    monkeypatch.setattr(service.imap, "fetch_flags", lambda _c, _uids: {9: ["\\Flagged"]})
    monkeypatch.setattr(service.imap, "message_count", lambda _c, _folder: 1)

    result = service.sync_folder(account["id"], "INBOX", "new")
    assert fetched == []
    assert result["flags_updated"] == 1
    stored = db.get_message(db.message_local_id(account["id"], "INBOX", 1, 9))
    assert stored is not None and stored["is_flagged"] == 1


# ---------------------------------------------------------------------------
# 4. IMAP helpers
# ---------------------------------------------------------------------------


class FakeImapClient:
    def __init__(self, search_result, flags=None):
        self.search_result = search_result
        self.calls = []
        self.flag_calls = []
        self._flags = flags or {}

    def search(self, criteria):
        self.calls.append(criteria)
        return self.search_result

    def fetch(self, uids, items):
        self.calls.append(("fetch", list(uids), list(items)))
        return {
            uid: {b"FLAGS": tuple(self._flags.get(uid, [b"\\Seen"]))} for uid in uids
        }

    def add_flags(self, uids, flags, silent=True):
        self.flag_calls.append((list(uids), flags))

    def remove_flags(self, uids, flags, silent=True):
        self.flag_calls.append((list(uids), flags))


def test_imap_search_ranges():
    client = FakeImapClient([5, 6, 7])
    assert imap.search_new_uids(client, 5) == [6, 7]
    assert client.calls[-1] == ["UID", "6:*"]

    client = FakeImapClient([1, 2, 3, 4])
    assert imap.search_older_uids(client, 5) == [1, 2, 3, 4]
    assert client.calls[-1] == ["UID", "1:4"]


def test_imap_flag_batching_and_fetch_flags():
    client = FakeImapClient([])
    imap.add_flags(client, list(range(1, 251)), ["\\Seen"])
    assert [len(call[0]) for call in client.flag_calls] == [200, 50]

    flags = imap.fetch_flags(client, [11, 12])
    assert flags == {11: ["\\Seen"], 12: ["\\Seen"]}


# ---------------------------------------------------------------------------
# 1. The Fernet key is created exactly once under concurrency
# ---------------------------------------------------------------------------


def test_key_creation_is_thread_safe():
    if KEY_PATH.exists():
        KEY_PATH.unlink()
    reset_cache()

    tokens: list[str] = []
    errors: list[BaseException] = []

    def worker():
        try:
            tokens.append(encrypt_text("secret-value"))
        except BaseException as exc:  # noqa: BLE001  # pragma: no cover - only on a race
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(tokens) == 8
    # Every token must decrypt with the one key that survived.
    reset_cache()
    assert {decrypt_text(token) for token in tokens} == {"secret-value"}


# ---------------------------------------------------------------------------
# 10. SMTP serializes the message once and reuses the payload
# ---------------------------------------------------------------------------


class FakeSmtpServer:
    def __init__(self):
        self.sent = []
        self.quit_called = False

    def sendmail(self, sender, recipients, payload):
        self.sent.append((sender, list(recipients), payload))

    def quit(self):
        self.quit_called = True


def test_smtp_serializes_payload_once(monkeypatch):
    from email import policy
    from email.message import EmailMessage

    server = FakeSmtpServer()
    monkeypatch.setattr(smtp, "_connect", lambda _account: server)

    msg = EmailMessage(policy=policy.SMTP)
    msg["From"] = "me@example.com"
    msg["To"] = "you@example.com"
    msg["Subject"] = "hello"
    msg.set_content("body")

    payload = smtp.send_raw_message(
        {"id": "x"}, msg, "me@example.com", ["you@example.com"]
    )

    assert len(server.sent) == 1
    assert payload == msg.as_bytes(policy=policy.SMTP)
    assert server.sent[0][2] == payload
    assert server.quit_called is True


# ---------------------------------------------------------------------------
# Regression tests for the code-review findings
# ---------------------------------------------------------------------------


def test_non_ascii_tokens_are_rejected_with_401(client):
    # HTTP header values are byte strings; send raw UTF-8 bytes to bypass
    # httpx's ASCII-only str encoding (the server decodes them as latin-1).
    response = client.get(
        "/api/bootstrap", headers={"X-MailDesk-Token": "中文令牌".encode()}
    )
    assert response.status_code == 401
    response = client.get(
        "/api/messages/whatever/inline/0?k=中文", headers={"X-MailDesk-Token": ""}
    )
    assert response.status_code == 401
    response = client.get(
        "/api/messages/whatever/body?k=中文", headers={"X-MailDesk-Token": ""}
    )
    assert response.status_code == 401


def test_fts_indexes_snippet_for_unopened_messages(client, monkeypatch):
    account = create_account(client, monkeypatch)
    message = parsed_message(account["id"], 11)
    db.upsert_messages([message])
    db.save_message_body(
        message["id"],
        body_html=None,
        body_text="",  # not opened yet: the list preview is all we have
        attachments=[],
        inline_images=[],
        snippet="发票明细请查收",
        has_attachments=False,
        raw_path=None,
    )
    _, long_query = db.list_messages(
        account_id=account["id"], folder="INBOX", query="发票明细"
    )
    _, short_query = db.list_messages(
        account_id=account["id"], folder="INBOX", query="发票"
    )
    assert long_query == 1
    assert short_query == 1


def test_hidden_folder_unread_is_not_counted(client, monkeypatch):
    account = create_account(client, monkeypatch)
    db.replace_folders(
        account["id"],
        [
            {"name": "INBOX", "delimiter": "/", "flags": [], "special_use": "inbox", "selectable": True},
            {"name": "Old", "delimiter": "/", "flags": [], "special_use": None, "selectable": True},
        ],
    )
    old_message = parsed_message(account["id"], 21)
    old_message["folder"] = "Old"
    old_message["id"] = db.message_local_id(account["id"], "Old", 1, 21)
    db.upsert_messages([old_message])
    db.replace_folders(
        account["id"],
        [{"name": "INBOX", "delimiter": "/", "flags": [], "special_use": "inbox", "selectable": True}],
    )
    assert {folder["name"] for folder in db.list_folders(account["id"])} == {"INBOX"}
    assert db.account_unread(account["id"])["total_unread"] == 0
    row = next(item for item in db.list_accounts() if item["id"] == account["id"])
    assert row["total_unread"] == 0


def test_incremental_sync_caps_new_messages(client, monkeypatch):
    account = create_account(client, monkeypatch)
    db.upsert_messages([parsed_message(account["id"], 10)])
    fetched: list[list[int]] = []

    monkeypatch.setattr(service.imap, "imap_session", lambda _account: FakeSession())
    monkeypatch.setattr(
        service.imap, "select_folder", lambda _client, _folder, readonly=False: 1
    )
    monkeypatch.setattr(
        service.imap, "search_new_uids", lambda _c, _after: list(range(11, 211))
    )
    monkeypatch.setattr(
        service.imap,
        "fetch_messages",
        lambda _c, uids, **_kw: fetched.append(list(uids)) or [],
    )
    monkeypatch.setattr(service.imap, "fetch_flags", lambda _c, _uids: {})
    monkeypatch.setattr(service.imap, "message_count", lambda _c, _folder: 201)

    result = service.sync_folder(account["id"], "INBOX", "new")
    assert len(fetched) == 1
    assert fetched[0] == list(range(11, 61))
    assert len(fetched[0]) == 50
    assert result["has_more"] is True


def test_uidvalidity_change_keeps_cache_when_fetch_fails(client, monkeypatch):
    account = create_account(client, monkeypatch)
    message = parsed_message(account["id"], 30)
    db.upsert_messages([message])
    db.set_folder_uidvalidity(account["id"], "INBOX", 1)

    monkeypatch.setattr(service.imap, "imap_session", lambda _account: FakeSession())
    monkeypatch.setattr(
        service.imap, "select_folder", lambda _client, _folder, readonly=False: 2
    )
    monkeypatch.setattr(service.imap, "search_all_uids", lambda _c: [1, 2, 3])

    def fail_fetch(*_args, **_kwargs):
        raise service.MailError("network down", code="network_error", status_code=502)

    monkeypatch.setattr(service.imap, "fetch_messages", fail_fetch)

    with pytest.raises(service.MailError):
        service.sync_folder(account["id"], "INBOX", "initial")
    assert db.get_message(message["id"]) is not None


def test_cid_rewrite_handles_prefix_collisions(client, monkeypatch):
    html = '<img src="cid:logo"><img src="cid:logo2">'
    out = service._rewrite_cid(html, "mid-1", [{"cid": "logo"}, {"cid": "logo2"}])
    assert "/inline/0?k=" in out
    assert "/inline/1?k=" in out
    assert out.count("/inline/0?k=") == 1


def test_smtp_4xx_is_reported_as_temporary(monkeypatch):
    error = smtp.friendly_smtp_error(smtplib.SMTPDataError(451, b"try again later"))
    assert error.code == "smtp_temporary_failure"
    assert error.status_code == 503
    assert "稍后重试" in error.hint


def test_oauth_pending_can_only_be_claimed_once():
    from app import oauth_state

    item = oauth_state.create_pending(
        provider="google",
        client_id="cid",
        client_secret="secret",
        redirect_uri="http://127.0.0.1:8765/api/oauth/google/callback",
        code_verifier="verifier",
        tenant="",
        save_sent=False,
    )
    assert oauth_state.claim_pending(item.state) is True
    assert oauth_state.claim_pending(item.state) is False


def test_seed_demo_refuses_non_demo_directory():
    base = Path(tempfile.mkdtemp(prefix="maildesk-seed-"))
    try:
        spec = importlib.util.spec_from_file_location(
            "maildesk_seed_demo", PROJECT_ROOT / "scripts" / "seed_demo.py"
        )
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)

        assert module._is_demo_data_dir(base / "data-demo") is True
        assert module._is_demo_data_dir(base / "data-demo-2") is True
        assert module._is_demo_data_dir(base / "MailDesk") is False
        assert module._is_demo_data_dir(base / "data") is False
        sentinel_dir = base / "custom"
        sentinel_dir.mkdir()
        (sentinel_dir / module.DEMO_SENTINEL).write_text("demo", encoding="utf-8")
        assert module._is_demo_data_dir(sentinel_dir) is True
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_check_migration_fails_without_a_source_database():
    base = Path(tempfile.mkdtemp(prefix="maildesk-migrate-test-"))
    try:
        env = {
            **os.environ,
            "MAILDESK_DATA_DIR": str(base / "empty"),
            "PYTHONIOENCODING": "utf-8",
        }
        result = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "scripts" / "check_migration.py")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            cwd=str(PROJECT_ROOT),
            timeout=60,
            check=False,
        )
        assert result.returncode != 0
        assert "没有找到可迁移的数据库" in (result.stdout + result.stderr)
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_inline_images_never_echo_active_content_types(client, monkeypatch):
    account = create_account(client, monkeypatch)
    message = parsed_message(account["id"], 41)
    db.upsert_messages([message])
    stored = service._cache_inline(
        account["id"],
        message["id"],
        [{
            "cid": "x",
            "part": "1",
            "content_type": "image/svg+xml",
            "data": b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
        }],
    )
    db.save_message_body(
        message["id"],
        body_html='<img src="cid:x">',
        body_text="",
        attachments=[],
        inline_images=stored,
        snippet="",
        has_attachments=False,
        raw_path=None,
    )
    detail = service.serialize_detail(db.get_message(message["id"]))
    response = client.get(detail["inline_images"][0]["url"], headers={"X-MailDesk-Token": ""})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/octet-stream")
    assert response.headers["content-disposition"].startswith("attachment")
