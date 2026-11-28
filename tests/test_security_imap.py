from __future__ import annotations

from app.mail import parser
from app.mail.imap import friendly_imap_error, list_remote_folders
from app.security import decrypt_json, decrypt_text, encrypt_json, encrypt_text


def test_credentials_roundtrip_and_ciphertext():
    payload = {"password": "super-secret-code", "nested": {"refresh_token": "token"}}
    token = encrypt_json(payload)
    assert "super-secret-code" not in token
    assert decrypt_json(token) == payload


def test_text_roundtrip():
    token = encrypt_text("敏感设置")
    assert token != "敏感设置"
    assert decrypt_text(token) == "敏感设置"


class FakeClient:
    def __init__(self, folders):
        self.folders = folders

    def list_folders(self):
        return self.folders


def test_list_remote_folders_special_use_and_selectable():
    client = FakeClient(
        [
            (("\\HasNoChildren",), b"/", "INBOX"),
            ((b"\\Sent", b"\\HasNoChildren"), b"/", "[Gmail]/Sent Mail"),
            ((b"\\Drafts",), b"/", "Drafts"),
            ((b"\\Junk",), b"/", "垃圾邮件"),
            ((b"\\Trash",), b"/", "Trash"),
            ((b"\\Noselect",), b"/", "Virtual"),
            ((b"\\HasNoChildren",), b"/", "Project/Alpha"),
        ]
    )
    folders = list_remote_folders(client)
    by_name = {folder["name"]: folder for folder in folders}
    assert by_name["INBOX"]["special_use"] == "inbox"
    assert by_name["[Gmail]/Sent Mail"]["special_use"] == "sent"
    assert by_name["Drafts"]["special_use"] == "drafts"
    assert by_name["垃圾邮件"]["special_use"] == "junk"
    assert by_name["Trash"]["special_use"] == "trash"
    assert by_name["Virtual"]["selectable"] is False


def test_friendly_error_mapping():
    auth = friendly_imap_error(
        Exception("LOGIN failed: [AUTHENTICATIONFAILED] Invalid credentials")
    )
    assert auth.code == "imap_auth_failed"
    assert auth.hint and "授权码" in auth.hint

    unsafe = friendly_imap_error(Exception("Unsafe Login. Please contact kefu@188.com"))
    assert unsafe.code == "netease_unsafe_login"

    timeout = friendly_imap_error(TimeoutError())
    assert timeout.code == "network_timeout"
    assert timeout.status_code == 502

    network = friendly_imap_error(OSError("Connection refused"))
    assert network.code == "network_error"


def test_bodystructure_detection():
    leaf_text = (b"TEXT", b"PLAIN", (b"CHARSET", b"UTF-8"), None, None, b"7BIT", 10, 1)
    # RFC 3501 single-part layout: 7=md5, 8=disposition, 9=language, 10=location.
    leaf_pdf = (
        b"APPLICATION",
        b"PDF",
        (b"NAME", b"a.pdf"),
        None,
        None,
        b"BASE64",
        400,
        None,
        (b"ATTACHMENT", (b"FILENAME", b"a.pdf")),
        None,
        None,
    )
    leaf_image = (
        b"IMAGE",
        b"PNG",
        (b"NAME", b"logo.png"),
        b"<cid>",
        None,
        b"BASE64",
        400,
        None,
        (b"INLINE", (b"FILENAME", b"logo.png")),
        None,
        None,
    )
    # Attachment signalled only by Content-Disposition (no Content-Type name).
    disposition_only = (
        b"APPLICATION",
        b"PDF",
        None,
        None,
        None,
        b"BASE64",
        400,
        None,
        (b"ATTACHMENT", (b"FILENAME", b"a.pdf")),
        None,
        None,
    )
    # md5 slot omitted by the server: disposition moves to index 7.
    no_md5 = (
        b"APPLICATION",
        b"PDF",
        None,
        None,
        None,
        b"BASE64",
        400,
        (b"ATTACHMENT", (b"FILENAME", b"a.pdf")),
    )
    assert parser.bodystructure_has_attachment((leaf_text, leaf_pdf, b"MIXED")) is True
    assert (
        parser.bodystructure_has_attachment((leaf_text, leaf_image, b"RELATED"))
        is False
    )
    assert parser.bodystructure_has_attachment((leaf_text, b"ALTERNATIVE")) is False
    assert parser.bodystructure_has_attachment(disposition_only) is True
    assert parser.bodystructure_has_attachment(no_md5) is True
