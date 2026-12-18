from __future__ import annotations

from contextlib import contextmanager

import pytest

from app import oauth_state
from app.mail import imap, parser
from app.mail.errors import MailError
from app.mail.services import messages, renderer


def test_chunked_upload_cannot_bypass_request_limit(client):
    def chunks():
        for _ in range(25):
            yield b"x" * (1024 * 1024)

    response = client.post(
        "/api/send",
        content=chunks(),
        headers={"Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 413
    assert response.json()["code"] == "request_too_large"


def test_oversized_json_is_bounded_without_content_length(client):
    response = client.post(
        "/api/accounts", content=iter([b"x" * (3 * 1024 * 1024 + 1)]),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413


@pytest.mark.parametrize("length", ["-1", "invalid", "1,2"])
def test_invalid_content_length_is_rejected(client, length):
    response = client.post(
        "/api/accounts", content=b"{}", headers={"Content-Length": length},
    )
    assert response.status_code == 400


def test_authentication_precedes_request_buffering(client):
    def unreadable_body():
        raise AssertionError("Unauthorized body must not be read")
        yield b""

    response = client.post(
        "/api/send", content=unreadable_body(), headers={"X-MailDesk-Token": ""},
    )
    assert response.status_code == 401


def test_rendered_document_is_sandboxed_without_parent_iframe(client, monkeypatch):
    monkeypatch.setattr(renderer.db, "get_message", lambda _id: {
        "body_html": "<p>message</p>", "inline_json": "[]",
    })
    response = client.get(
        renderer.email_frame_url("sample"), headers={"X-MailDesk-Token": ""}
    )
    assert response.status_code == 200
    policy = response.headers["content-security-policy"]
    assert "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox" in policy
    assert "allow-same-origin" not in policy


def test_renderer_resanitizes_legacy_cached_html(monkeypatch):
    monkeypatch.setattr(renderer.db, "get_message", lambda _id: {
        "body_html": (
            '<script>alert(1)</script><form action="https://evil.example/">'
            '<input name="secret"></form><iframe src="/"></iframe>'
            '<p onclick="alert(2)">message</p>'
        ),
        "inline_json": "[]",
    })
    document, _ = renderer.email_document("sample")
    assert "<form" not in document
    assert "<input" not in document
    assert "<iframe" not in document
    assert "onclick=" not in document
    assert "alert(1)" not in document
    assert "message" in document


@pytest.mark.parametrize("source", [
    "http://127.0.0.1:8765/healthz",
    "http://localhost:8765/healthz", "/healthz", "healthz",
    "//tracker.example/image.png", "https://tracker.example/image.png",
])
def test_remote_blocking_removes_untrusted_image_sources(monkeypatch, source):
    monkeypatch.setattr(renderer.db, "get_message", lambda _id: {
        "body_html": f'<img src="{source}"><p>message</p>', "inline_json": "[]",
    })
    document, _ = renderer.email_document("sample", allow_remote=False)
    assert source not in document


def test_signed_cid_and_external_image_opt_in_are_preserved(monkeypatch):
    monkeypatch.setattr(renderer.db, "get_message", lambda _id: {
        "body_html": '<img src="cid:logo"><img src="https://images.example/logo.png">',
        "inline_json": '[{"cid": "logo"}]',
    })
    blocked, _ = renderer.email_document("sample", allow_remote=False)
    assert "/inline/0?k=" in blocked
    assert "images.example" not in blocked
    allowed, _ = renderer.email_document("sample", allow_remote=True)
    assert "/inline/0?k=" in allowed
    assert "images.example" in allowed


def test_relative_css_urls_cannot_request_local_endpoints():
    cleaned = parser.sanitize_html(
        '<p style="background: url(/api/messages/other/inline/0); color: red">message</p>'
    )
    assert "/api/messages/" not in cleaned
    assert "color: red" in cleaned


def test_raw_cache_fallback_cannot_read_outside_raw_directory(client, monkeypatch, tmp_path):
    private = tmp_path / "private.txt"
    private.write_bytes(b"local-private-data")
    row = {
        "id": "message", "account_id": "account", "raw_path": str(private),
        "folder": "INBOX", "uid": 1, "uidvalidity": 1,
    }
    account = {"id": "account"}
    monkeypatch.setattr(messages.db, "get_message", lambda _id: row)
    monkeypatch.setattr(messages.db, "get_account", lambda _id: account)
    monkeypatch.setattr(messages.db, "save_raw_path", lambda *_args: None)
    monkeypatch.setattr(messages, "_cache_raw", lambda *_args: None)

    @contextmanager
    def imap_session(_account):
        yield object()

    monkeypatch.setattr(messages.imap, "imap_session", imap_session)
    monkeypatch.setattr(messages.imap, "select_folder", lambda *_args, **_kw: 1)
    monkeypatch.setattr(messages.imap, "get_raw_message", lambda *_args, **_kwargs: (b"server-message", []))
    path, content, _filename = messages.get_raw_file("message")
    assert path is None
    assert content == b"server-message"
    assert private.read_bytes() == b"local-private-data"


def test_cached_raw_message_in_its_account_directory_remains_usable(client, monkeypatch, tmp_path):
    monkeypatch.setattr(messages, "RAW_DIR", tmp_path)
    account_dir = tmp_path / "account"
    account_dir.mkdir()
    raw = account_dir / "message.eml"
    raw.write_bytes(b"cached-message")
    row = {"id": "message", "account_id": "account", "raw_path": str(raw)}
    assert messages._ensure_raw_bytes(row, {"id": "account"}) == b"cached-message"


def _new_pending():
    return oauth_state.create_pending(
        provider="google", client_id="client", client_secret="client-secret",
        redirect_uri="http://127.0.0.1:8765/callback", code_verifier="verifier",
        tenant="", save_sent=False,
    )


def test_oauth_claim_rechecks_expiry(monkeypatch):
    monkeypatch.setattr(oauth_state, "_PENDING", {})
    item = _new_pending()
    item.created_at -= oauth_state.PENDING_TTL_SECONDS + 1
    assert oauth_state.claim_pending(item.state) is False


def test_completed_oauth_state_drops_temporary_credentials(monkeypatch):
    monkeypatch.setattr(oauth_state, "_PENDING", {})
    item = _new_pending()
    assert oauth_state.claim_pending(item.state)
    oauth_state.complete_pending(item.state, account={"email": "person@example.com"})
    assert item.client_secret == ""
    assert item.code_verifier == ""
    assert oauth_state.pending_public(item)["account"]["email"] == "person@example.com"


def test_completed_oauth_result_cannot_be_overwritten(monkeypatch):
    monkeypatch.setattr(oauth_state, "_PENDING", {})
    item = _new_pending()
    assert oauth_state.claim_pending(item.state)
    oauth_state.complete_pending(item.state, account={"email": "person@example.com"})
    oauth_state.complete_pending(item.state, error="late duplicate")
    assert item.status == "success"


@pytest.mark.parametrize("entrypoint", [
    parser.parse_raw_message,
    lambda raw: parser.attachment_from_raw(raw, 0),
    lambda raw: parser.attachment_payload(raw, "1"),
])
def test_nested_mime_is_rejected_before_recursive_exhaustion(entrypoint):
    raw = b"Content-Type: text/plain\r\n\r\nmessage"
    for i in range(80):
        boundary = f"boundary-{i}".encode()
        raw = (
            b"Content-Type: multipart/mixed; boundary=\"" + boundary
            + b"\"\r\n\r\n--" + boundary + b"\r\n" + raw
            + b"\r\n--" + boundary + b"--\r\n"
        )
    with pytest.raises(ValueError, match="MIME"):
        entrypoint(raw)


def test_mime_part_count_has_a_budget(monkeypatch):
    monkeypatch.setattr(parser, "MAX_MIME_PARTS", 8, raising=False)
    raw = b'Content-Type: multipart/mixed; boundary="x"\r\n\r\n'
    raw += b"--x\r\nContent-Type: text/plain\r\n\r\npart\r\n" * 12
    raw += b"--x--\r\n"
    with pytest.raises(ValueError, match="MIME"):
        parser.parse_raw_message(raw)


def test_bounded_imap_fetch_rejects_large_messages_before_full_download():
    class Client:
        def fetch(self, _uids, items):
            assert "RFC822.SIZE" in items
            assert "BODY.PEEK[]" not in items
            return {7: {b"RFC822.SIZE": 4096}}

    with pytest.raises(MailError) as error:
        imap.get_raw_message(Client(), 7, max_bytes=1024)
    assert error.value.code == "message_too_large"


def test_bounded_imap_fetch_uses_partial_body_even_when_size_is_missing():
    class Client:
        def fetch(self, _uids, items):
            if items == ["RFC822.SIZE"]:
                return {7: {}}
            assert items == ["BODY.PEEK[]<0.1025>", "FLAGS"]
            return {7: {b"BODY[]<0>": b"x" * 1025, b"FLAGS": []}}

    with pytest.raises(MailError) as error:
        imap.get_raw_message(Client(), 7, max_bytes=1024)
    assert error.value.status_code == 413


def test_bounded_imap_fetch_preserves_valid_raw_message():
    class Client:
        def fetch(self, _uids, items):
            if items == ["RFC822.SIZE"]:
                return {7: {b"RFC822.SIZE": 7}}
            return {7: {b"BODY[]<0>": b"message", b"FLAGS": [b"\\Seen"]}}

    raw, flags = imap.get_raw_message(Client(), 7, max_bytes=1024)
    assert raw == b"message"
    assert flags == ["\\Seen"]


def test_oauth_pending_requests_have_a_capacity_limit(monkeypatch):
    monkeypatch.setattr(oauth_state, "_PENDING", {})
    monkeypatch.setattr(oauth_state, "MAX_PENDING_REQUESTS", 2, raising=False)
    _new_pending()
    _new_pending()
    with pytest.raises(MailError) as error:
        _new_pending()
    assert error.value.status_code == 429


def test_oversized_inline_index_is_rejected_before_integer_conversion(client):
    response = client.get(
        "/api/messages/sample/inline/" + "9" * 5000 + "?k=invalid",
        headers={"X-MailDesk-Token": ""},
    )
    assert response.status_code == 401


def test_real_chunked_multipart_is_rejected_before_send(client, monkeypatch):
    from app import request_limits

    monkeypatch.setattr(request_limits, "MAX_UPLOAD_REQUEST_BYTES", 1024)
    body = (
        b'--audit\r\nContent-Disposition: form-data; name="account_id"\r\n\r\naccount\r\n'
        b'--audit\r\nContent-Disposition: form-data; name="attachments"; filename="x.bin"'
        b'\r\nContent-Type: application/octet-stream\r\n\r\n'
        + b"x" * 2048 + b"\r\n--audit--\r\n"
    )
    response = client.post(
        "/api/send", content=iter([body[:100], body[100:]]),
        headers={"Content-Type": "multipart/form-data; boundary=audit"},
    )
    assert response.status_code == 413
    assert response.json()["code"] == "request_too_large"


def test_bounded_raw_cache_reads_reject_oversized_content(client, monkeypatch, tmp_path):
    monkeypatch.setattr(messages, "RAW_DIR", tmp_path)
    account_dir = tmp_path / "account"
    account_dir.mkdir()
    raw = account_dir / "message.eml"
    raw.write_bytes(b"x" * 20)
    row = {"id": "message", "account_id": "account", "raw_path": str(raw)}
    with pytest.raises(MailError) as error:
        messages._ensure_raw_bytes(row, {"id": "account"}, max_bytes=10)
    assert error.value.status_code == 413


def test_raw_cache_cannot_read_another_accounts_directory(client, monkeypatch, tmp_path):
    monkeypatch.setattr(messages, "RAW_DIR", tmp_path)
    account_dir = tmp_path / "other-account"
    account_dir.mkdir()
    raw = account_dir / "message.eml"
    raw.write_bytes(b"private-message")
    row = {"id": "message", "account_id": "account", "raw_path": str(raw)}
    assert messages._cached_raw_path(row) is None


def test_imap_raw_fetch_does_not_substitute_a_different_uid():
    class Client:
        def fetch(self, _uids, _items):
            return {8: {b"BODY[]": b"different-message", b"FLAGS": []}}

    with pytest.raises(MailError) as error:
        imap.get_raw_message(Client(), 7)
    assert error.value.code == "message_gone"


@pytest.mark.parametrize("allow_remote", [False, True])
def test_css_image_set_cannot_fetch_unvalidated_relative_urls(allow_remote):
    cleaned = parser.sanitize_html(
        '<p style=\'background-image: image-set("/api/messages/private/inline/0" 1x); color: red\'>message</p>',
        allow_remote=allow_remote,
    )
    assert "image-set(" not in cleaned
    assert "/api/messages/private" not in cleaned
    assert "color: red" in cleaned


def test_css_recursion_and_size_are_bounded(monkeypatch):
    monkeypatch.setattr(parser, "MAX_CSS_DEPTH", 4)
    css = "@media all {" * 20 + "p { color: red }" + "}" * 20
    assert parser.sanitize_stylesheet(css) == ""
    monkeypatch.setattr(parser, "MAX_STYLESHEET_CHARS", 10)
    assert parser.sanitize_stylesheet("p { color: red }") == ""


def test_normal_multipart_request_still_reaches_send_service(client, monkeypatch):
    from app.mail import service

    seen = {}

    def capture(account_id, **values):
        seen.update(account_id=account_id, **values)
        return {"ok": True}

    monkeypatch.setattr(service, "send_email", capture)
    response = client.post(
        "/api/send", data={"account_id": "account", "to": "person@example.com", "text": "hello"},
        files={"attachments": ("safe.txt", b"contents", "text/plain")},
    )
    assert response.status_code == 200
    assert seen["attachments"] == [("safe.txt", "text/plain", b"contents")]


def test_normal_chunked_json_request_remains_usable(client):
    response = client.post(
        "/api/desktop/theme", content=iter([b'{"theme":', b'"dark"}']),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 200


def test_bodystructure_walk_has_a_part_budget(monkeypatch):
    monkeypatch.setattr(parser, "MAX_MIME_PARTS", 8)
    leaf = (b"TEXT", b"PLAIN", None, None, None, b"7BIT", 1, 1)
    structure = tuple([leaf] * 100 + [b"MIXED"])
    assert parser.bodystructure_has_attachment(structure) is False


def test_forwarded_attachment_indices_are_bounded_before_list_creation(client):
    response = client.post(
        "/api/send",
        data={"account_id": "account", "forward_attachment_indices": ",".join(["0"] * 10000)},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "too_many_attachments"
