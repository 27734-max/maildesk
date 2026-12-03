from __future__ import annotations

from email import policy
from email.message import EmailMessage
from typing import Any, Self

import pytest

from app import config, db
from app.mail import oauth, parser, service, smtp
from app.mail.errors import MailError


def _create_account(client, monkeypatch, email: str = "sec@example.com") -> tuple[dict[str, str], dict[str, Any]]:
    headers = {"x-maildesk-token": client.app.state.token}
    monkeypatch.setattr(
        service,
        "_probe_account",
        lambda _acc: [
            {
                "name": "INBOX",
                "delimiter": "/",
                "flags": ["\\Inbox"],
                "special_use": "inbox",
                "selectable": True,
            }
        ],
    )
    resp = client.post(
        "/api/accounts",
        headers=headers,
        json={
            "provider": "qq",
            "email": email,
            "display_name": "安全测试",
            "password": "secret-password",
        },
    )
    assert resp.status_code == 200, resp.text
    return headers, resp.json()["account"]


# ---------------------------------------------------------------------------
# 1. HTML email CSS sanitization & style isolation
# ---------------------------------------------------------------------------


def test_dangerous_css_stripped_from_style_tags_and_inline_attrs():
    dirty_html = """
    <style>
      @import url("https://evil.example/a.css");
      @\\69 mport "https://evil.example/b.css";
      html, body { background: #111; position: fixed; color: #222; }
      .card {
        width: expression(alert(1));
        height: e\\78 pression(alert(2));
        behavior: url(xss.htc);
        -moz-binding: url("https://evil.example/xbl.xml#xss");
        background-image: url("javascript:alert(3)");
        position: sticky;
        color: #333;
      }
    </style>
    <div class="card" style="position: fixed; width: expression(1); background: url(javascript:alert(4)); behavior: url(a.htc); font-weight: bold;">
      正文内容
    </div>
    """
    cleaned = parser.sanitize_html(dirty_html)
    lower = cleaned.lower()
    assert "@import" not in lower
    assert "expression(" not in lower
    assert "javascript:" not in lower
    assert "behavior:" not in lower
    assert "-moz-binding" not in lower
    assert "position: fixed" not in lower
    assert "position: sticky" not in lower
    # Normal styling survives and selectors are scoped to .maildesk-body.
    assert "color: #333" in lower
    assert "font-weight: bold" in lower
    assert ".maildesk-body" in cleaned
    # Host html/body selectors must not appear bare at the start of a rule.
    assert "\nhtml" not in lower
    assert "\nbody" not in lower
    # Re-running style sanitization is idempotent (no double scoping).
    cleaned_twice = parser.sanitize_email_styles(cleaned, allow_remote=True)
    assert ".maildesk-body .maildesk-body" not in cleaned_twice


def test_remote_css_urls_blocked_when_allow_remote_false_and_allowed_when_true(
    client, monkeypatch
):
    _headers, account = _create_account(client, monkeypatch)
    msg_id = db.message_local_id(account["id"], "INBOX", 1, 101)
    db.upsert_messages(
        [
            {
                "id": msg_id,
                "account_id": account["id"],
                "folder": "INBOX",
                "uid": 101,
                "uidvalidity": 1,
                "subject": "CSS Remote Test",
                "from": [{"name": "A", "email": "a@example.com"}],
                "to": [{"name": "B", "email": "b@example.com"}],
                "cc": [],
                "reply_to": [],
                "date_ts": 1_700_000_101,
                "snippet": "hello",
                "flags": [],
                "is_seen": False,
                "is_flagged": False,
                "is_answered": False,
                "size": 256,
                "has_attachments": False,
            }
        ]
    )
    html_with_remote_css = (
        '<style>.banner { background: url("https://tracker.example/bg.png"); color: green; }</style>'
        '<div class="banner" style="background-image: url(\'https://tracker.example/in.png\'); padding: 8px;">Hi</div>'
    )
    db.save_message_body(
        msg_id,
        body_html=parser.sanitize_html(html_with_remote_css),
        body_text="Hi",
        attachments=[],
        inline_images=[],
        snippet="Hi",
        has_attachments=False,
        raw_path=None,
    )

    doc_blocked, csp_blocked = service.email_document(
        msg_id, allow_remote=False, parent_origin="http://127.0.0.1:8765"
    )
    assert "tracker.example" not in doc_blocked
    assert "color: green" in doc_blocked
    assert "padding: 8px" in doc_blocked
    assert '<div id="maildesk-body" class="maildesk-body" dir="auto">' in doc_blocked
    assert 'var targetOrigin = "http://127.0.0.1:8765";' in doc_blocked
    assert "https:" not in csp_blocked

    doc_allowed, csp_allowed = service.email_document(
        msg_id, allow_remote=True, parent_origin="https://evil.example"
    )
    assert "tracker.example" in doc_allowed
    assert 'var targetOrigin = "*";' in doc_allowed
    assert "http: https:" in csp_allowed


# ---------------------------------------------------------------------------
# 2. CSP tightening, IPv6 [::1] & dynamic port
# ---------------------------------------------------------------------------


def test_main_ui_csp_blocks_remote_images(client):
    resp = client.get("/")
    assert resp.status_code == 200
    csp = resp.headers["content-security-policy"]
    assert "img-src 'self' data:;" in csp
    assert "https:" not in csp
    assert "http:" not in csp


def test_email_csp_supports_ipv6_and_dynamic_port(monkeypatch):
    # Default port 8765 and OAuth redirect URIs remain intact.
    assert config.GOOGLE_REDIRECT_URI == "http://127.0.0.1:8765/api/oauth/google/callback"
    assert config.MICROSOFT_REDIRECT_URI == "http://localhost:8765/api/oauth/microsoft/callback"

    csp_default = service._email_csp(False, "nonce123")
    assert f"http://127.0.0.1:{config.PORT}" in csp_default
    assert f"http://localhost:{config.PORT}" in csp_default
    assert f"http://[::1]:{config.PORT}" in csp_default

    monkeypatch.setenv("MAILDESK_PORT", "9876")
    csp_custom = service._email_csp(False, "nonce456")
    assert "http://127.0.0.1:9876" in csp_custom
    assert "http://localhost:9876" in csp_custom
    assert "http://[::1]:9876" in csp_custom


# ---------------------------------------------------------------------------
# 3. Unreferenced CID images, SMTP error escaping, OAuth UA & delete_account path
# ---------------------------------------------------------------------------


def test_unreferenced_cid_image_kept_as_attachment_in_html_and_plain_mail():
    # Case A: HTML mail with one referenced CID image and one unreferenced CID image.
    msg = EmailMessage(policy=policy.default)
    msg["From"] = "a@example.com"
    msg["To"] = "b@example.com"
    msg["Subject"] = "CID test"
    msg.set_content("plain fallback")
    msg.add_alternative(
        '<html><body><p>Hi</p><img src="cid:used-logo"></body></html>',
        subtype="html",
    )
    html_part = msg.get_payload()[1]
    html_part.add_related(
        b"\x89PNG\r\n\x1a\nused",
        maintype="image",
        subtype="png",
        cid="<used-logo>",
        filename="logo.png",
    )
    html_part.add_related(
        b"\x89PNG\r\n\x1a\nunused",
        maintype="image",
        subtype="png",
        cid="<unused-photo>",
        filename="photo.png",
    )
    raw = msg.as_bytes()
    parsed = parser.parse_raw_message(raw)
    assert len(parsed.inline_images) == 1
    assert parsed.inline_images[0]["cid"] == "used-logo"
    assert len(parsed.attachments) == 1
    assert parsed.attachments[0]["filename"] == "photo.png"
    meta, data = parser.attachment_from_raw(raw, 0)
    assert meta["filename"] == "photo.png"
    assert data == b"\x89PNG\r\n\x1a\nunused"

    # Case B: Plain-text-only mail with a CID image must keep it as attachment.
    plain_msg = EmailMessage(policy=policy.default)
    plain_msg["From"] = "a@example.com"
    plain_msg["To"] = "b@example.com"
    plain_msg["Subject"] = "Plain CID test"
    plain_msg.set_content("Only plain text")
    plain_msg.add_attachment(
        b"\x89PNG\r\n\x1a\nplain-img",
        maintype="image",
        subtype="png",
        cid="<plain-cid>",
        filename="scan.png",
    )
    parsed_plain = parser.parse_raw_message(plain_msg.as_bytes())
    assert parsed_plain.inline_images == []
    assert len(parsed_plain.attachments) == 1
    assert parsed_plain.attachments[0]["filename"] == "scan.png"


def test_smtp_attachment_error_not_double_escaped(monkeypatch):
    def boom(*_args, **_kwargs):
        raise ValueError("broken attachment")

    monkeypatch.setattr(EmailMessage, "add_attachment", boom)
    account = {"email": "me@example.com", "display_name": "Me"}
    with pytest.raises(MailError) as exc_info:
        smtp.build_message(
            account,
            to=[("Bob", "bob@example.com")],
            cc=[],
            bcc=[],
            subject="Test",
            text="Body",
            attachments=[('report_<1>&"2".pdf', "application/pdf", b"123")],
        )
    assert 'report_<1>&"2".pdf' in exc_info.value.message
    assert "&lt;" not in exc_info.value.message
    assert "&amp;" not in exc_info.value.message
    assert "&quot;" not in exc_info.value.message


def test_oauth_uses_dynamic_app_version_user_agent(monkeypatch):
    captured_headers: list[dict[str, str]] = []

    class _FakeResp:
        status_code = 200

        def __init__(self, payload: dict[str, Any]) -> None:
            self._payload = payload

        def json(self) -> dict[str, Any]:
            return self._payload

    class _FakeHttpClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

        def post(self, _url, *, data=None, headers=None):
            captured_headers.append(dict(headers or {}))
            return _FakeResp({"access_token": "tok"})

        def get(self, _url, *, headers=None):
            captured_headers.append(dict(headers or {}))
            return _FakeResp({"email": "user@example.com", "name": "User"})

    monkeypatch.setattr(oauth.httpx, "Client", _FakeHttpClient)
    oauth._post_token("https://oauth2.googleapis.com/token", {"a": "b"}, "google")
    oauth._fetch_identity("google", "tok", None)
    assert len(captured_headers) == 2
    expected_ua = f"MailDesk/{config.APP_VERSION}"
    assert all(h.get("User-Agent") == expected_ua for h in captured_headers)


def test_delete_account_uses_is_relative_to_guard(client, monkeypatch):
    _headers, account = _create_account(client, monkeypatch)
    account_id = account["id"]
    own_dir = config.RAW_DIR / account_id
    sibling_dir = config.RAW_DIR / f"{account_id}extra"
    own_dir.mkdir(parents=True, exist_ok=True)
    sibling_dir.mkdir(parents=True, exist_ok=True)
    (own_dir / "a.eml").write_bytes(b"a")
    (sibling_dir / "b.eml").write_bytes(b"b")

    service.delete_account(account_id)
    assert not own_dir.exists()
    assert sibling_dir.exists()
