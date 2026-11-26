from __future__ import annotations

import io
import time

from app import db
from app.mail import service
from app.security import decrypt_json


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
        {
            "name": "Drafts",
            "delimiter": "/",
            "flags": ["\\Drafts"],
            "special_use": "drafts",
            "selectable": True,
        },
    ]


def create_account_via_api(client, email="user@example.com", monkeypatch=None) -> dict:
    if monkeypatch is not None:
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


def test_index_contains_session_token(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "__MAILDESK_TOKEN__" not in response.text
    assert 'name="maildesk-token"' in response.text
    assert "内容安全策略" not in response.text


def test_api_requires_token(client):
    response = client.get("/api/bootstrap", headers={"X-MailDesk-Token": ""})
    assert response.status_code == 401
    assert response.json()["code"] == "invalid_session"


def test_forbidden_host_is_rejected(client):
    response = client.get("/healthz", headers={"host": "evil.example"})
    assert response.status_code == 403
    assert response.json()["code"] == "forbidden_host"


def test_bootstrap_empty(client):
    response = client.get("/api/bootstrap")
    assert response.status_code == 200
    data = response.json()
    assert data["accounts"] == []
    assert {provider["key"] for provider in data["providers"]} >= {
        "gmail",
        "outlook",
        "qq",
        "163",
        "126",
    }
    assert data["oauth"]["google"]["redirect_uri"].endswith(
        "/api/oauth/google/callback"
    )
    assert data["oauth"]["microsoft"]["redirect_uri"].endswith(
        "/api/oauth/microsoft/callback"
    )
    assert data["desktop"] is False


def test_create_account_does_not_expose_credentials(client, monkeypatch):
    account = create_account_via_api(client, monkeypatch=monkeypatch)
    assert account["email"] == "user@example.com"
    assert account["auth_type"] == "password"
    assert account["connection_status"] == "online"
    assert account["connection_label"] == "连接正常"
    assert "secret_enc" not in account
    assert "password" not in account
    stored = db.get_account(account["id"])
    assert stored is not None
    assert "demo-auth-code" not in stored["secret_enc"]
    assert decrypt_json(stored["secret_enc"])["password"] == "demo-auth-code"

    bootstrap = client.get("/api/bootstrap").json()
    assert bootstrap["accounts"][0]["email"] == "user@example.com"
    assert "secret_enc" not in bootstrap["accounts"][0]


def test_create_account_validation(client):
    response = client.post(
        "/api/accounts",
        json={"provider": "qq", "email": "bad-email", "password": "x"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_email"

    response = client.post(
        "/api/accounts",
        json={"provider": "outlook", "email": "a@outlook.com", "password": "x"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "auth_mode_not_supported"


def test_connection_status_and_recheck(client, monkeypatch):
    monkeypatch.setattr(service, "_probe_account", lambda _account: fake_folders())
    account = create_account_via_api(client, monkeypatch=monkeypatch)
    assert account["connection_status"] == "online"

    with db.connection() as conn:
        conn.execute(
            "UPDATE accounts SET sync_error = ? WHERE id = ?",
            ("OAuth token expired", account["id"]),
        )
    data = client.get("/api/bootstrap").json()
    failed = next(item for item in data["accounts"] if item["id"] == account["id"])
    assert failed["connection_status"] == "error"
    assert failed["connection_label"] == "连接异常"

    response = client.post(f"/api/accounts/{account['id']}/test")
    assert response.status_code == 200, response.text
    tested = response.json()["account"]
    assert tested["connection_status"] == "online"
    assert tested["connection_label"] == "连接正常"
    assert tested["sync_error"] is None


def test_duplicate_account_rejected(client, monkeypatch):
    create_account_via_api(client, monkeypatch=monkeypatch)
    response = client.post(
        "/api/accounts",
        json={
            "provider": "qq",
            "email": "USER@example.com",
            "password": "another",
        },
    )
    assert response.status_code == 409
    assert response.json()["code"] == "account_exists"


def seed_message(account_id: str) -> str:
    uidvalidity = 1
    message_id = db.message_local_id(account_id, "INBOX", uidvalidity, 7)
    db.upsert_messages(
        [
            {
                "id": message_id,
                "account_id": account_id,
                "folder": "INBOX",
                "uid": 7,
                "uidvalidity": uidvalidity,
                "message_id": "<source@example.com>",
                "in_reply_to": None,
                "references_header": None,
                "subject": "测试邮件主题",
                "from": [{"name": "周予安", "email": "zhou@example.com"}],
                "to": [{"name": "测试用户", "email": "user@example.com"}],
                "cc": [],
                "reply_to": [],
                "date_ts": int(time.time()),
                "internal_date_ts": int(time.time()),
                "snippet": "预览内容",
                "flags": ["\\Seen"],
                "is_seen": True,
                "is_flagged": False,
                "is_answered": False,
                "size": 1200,
                "has_attachments": True,
            }
        ]
    )
    db.save_message_body(
        message_id,
        body_html='<p>正文 <strong>内容</strong> <img src="https://tracker.example/pixel.png"></p>',
        body_text="正文 内容",
        attachments=[
            {
                "index": 0,
                "part": "2",
                "filename": "说明.txt",
                "content_type": "text/plain",
                "size": 12,
            }
        ],
        snippet="正文 内容",
        has_attachments=True,
        raw_path=None,
    )
    return message_id


def test_folder_and_message_api(client, monkeypatch):
    account = create_account_via_api(client, monkeypatch=monkeypatch)
    folders = client.get(f"/api/accounts/{account['id']}/folders").json()["folders"]
    assert {folder["name"] for folder in folders} == {"INBOX", "Sent", "Drafts"}
    inbox = next(folder for folder in folders if folder["name"] == "INBOX")
    assert inbox["unread"] == 0

    message_id = seed_message(account["id"])
    response = client.get(f"/api/accounts/{account['id']}/messages?folder=INBOX")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert payload["messages"][0]["subject"] == "测试邮件主题"
    assert payload["messages"][0]["from"][0]["name"] == "周予安"

    response = client.post(
        f"/api/messages/{message_id}/open", json={"mark_read": False}
    )
    assert response.status_code == 200
    detail = response.json()["message"]
    assert "正文" in detail["body_text"]
    assert detail["remote_images"] is True
    assert detail["attachments"][0]["filename"] == "说明.txt"

    folders = client.get(f"/api/accounts/{account['id']}/folders").json()["folders"]
    inbox = next(folder for folder in folders if folder["name"] == "INBOX")
    assert inbox["total"] == 1
    assert inbox["unread"] == 0


def test_unified_inbox(client, monkeypatch):
    one = create_account_via_api(client, monkeypatch=monkeypatch)
    two = create_account_via_api(
        client, email="second@example.com", monkeypatch=monkeypatch
    )
    seed_message(one["id"])
    seed_message(two["id"])
    response = client.get("/api/inbox?filter=all&limit=10")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["unified"] is True
    assert payload["total"] == 2
    emails = {message["account_email"] for message in payload["messages"]}
    assert emails == {"user@example.com", "second@example.com"}
    filtered = client.get("/api/inbox?filter=unread").json()
    assert filtered["total"] == 0


def test_search_and_filter(client, monkeypatch):
    account = create_account_via_api(client, monkeypatch=monkeypatch)
    seed_message(account["id"])
    response = client.get(
        f"/api/accounts/{account['id']}/messages?folder=INBOX&query=测试&filter=unread"
    )
    assert response.status_code == 200
    assert response.json()["total"] == 0
    response = client.get(
        f"/api/accounts/{account['id']}/messages?folder=INBOX&query=周予安"
    )
    assert response.status_code == 200
    assert response.json()["total"] == 1


def test_send_endpoint_passes_attachments(client, monkeypatch):
    account = create_account_via_api(client, monkeypatch=monkeypatch)
    captured = {}

    def fake_send(account_id, **kwargs):
        captured["account_id"] = account_id
        captured.update(kwargs)
        return {
            "ok": True,
            "message_id": "<sent@example.com>",
            "recipients": ["to@example.com"],
            "warning": None,
        }

    monkeypatch.setattr(service, "send_email", fake_send)
    response = client.post(
        "/api/send",
        data={
            "account_id": account["id"],
            "to": "to@example.com",
            "cc": "",
            "bcc": "",
            "subject": "发送测试",
            "text": "你好",
            "reply_to_message_id": "",
        },
        files=[
            (
                "attachments",
                ("hello.txt", io.BytesIO("附件内容".encode()), "text/plain"),
            )
        ],
    )
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    assert captured["to"] == "to@example.com"
    assert captured["subject"] == "发送测试"
    assert captured["attachments"][0][0] == "hello.txt"
    assert captured["attachments"][0][2].decode() == "附件内容"


def test_oauth_start_and_callback(client, monkeypatch):
    start = client.post(
        "/api/oauth/google/start",
        json={
            "client_id": "client-id.apps.googleusercontent.com",
            "client_secret": "secret",
        },
    )
    assert start.status_code == 200, start.text
    payload = start.json()
    assert "accounts.google.com" in payload["auth_url"]
    assert "mail.google.com" in payload["auth_url"]
    assert payload["state"]

    tokens = {
        "access_token": "access",
        "refresh_token": "refresh",
        "expires_at": int(time.time()) + 3600,
        "client_id": "client-id.apps.googleusercontent.com",
        "client_secret": "secret",
        "provider": "google",
        "tenant": "",
        "email": "user@gmail.com",
        "name": "User",
    }
    fake_account = {
        "id": "a" * 32,
        "provider": "gmail",
        "provider_label": "Google Gmail",
        "email": "user@gmail.com",
        "display_name": "User",
        "color": "#0e6b5b",
        "auth_type": "oauth",
        "signature": "",
        "save_sent": False,
        "last_sync_at": None,
        "sync_error": None,
        "created_at": None,
        "imap_host": "imap.gmail.com",
        "smtp_host": "smtp.gmail.com",
        "inbox_unread": 0,
        "total_unread": 0,
    }
    monkeypatch.setattr("app.mail.oauth.exchange_code", lambda *args, **kwargs: tokens)
    monkeypatch.setattr(
        service, "create_or_update_oauth_account", lambda *args, **kwargs: fake_account
    )
    monkeypatch.setattr(
        service, "save_oauth_client_config", lambda *args, **kwargs: None
    )

    callback = client.get(
        f"/api/oauth/google/callback?code=test-code&state={payload['state']}"
    )
    assert callback.status_code == 200
    assert "授权成功" in callback.text

    pending = client.get(f"/api/oauth/pending/{payload['state']}")
    assert pending.status_code == 200
    assert pending.json()["status"] == "success"
    assert pending.json()["account"]["email"] == "user@gmail.com"


def test_oauth_start_requires_config(client):
    response = client.post("/api/oauth/google/start", json={})
    assert response.status_code == 400
    assert response.json()["code"] == "oauth_client_missing"
