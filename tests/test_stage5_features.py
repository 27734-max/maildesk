from __future__ import annotations

import builtins
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import desktop
from app import db
from app.config import RAW_DIR
from app.mail import imap, service
from app.mail.errors import MailError
from app.main import create_app
from app.security import encrypt_json

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _auth(client: TestClient) -> dict[str, str]:
    return {"X-MailDesk-Token": client.app.state.token}


def _seed_account(
    email: str = "stage5@example.com",
    *,
    provider: str = "custom",
    imap_ssl: bool = True,
    imap_security: str = "ssl",
) -> dict:
    account = db.create_account(
        {
            "provider": provider,
            "email": email,
            "display_name": "Stage5 User",
            "color": "#0e6b5b",
            "auth_type": "password",
            "secret_enc": encrypt_json({"password": "secret"}),
            "imap_host": "imap.example.com",
            "imap_port": 993 if imap_security == "ssl" else 143,
            "imap_ssl": imap_ssl,
            "imap_security": imap_security,
            "smtp_host": "smtp.example.com",
            "smtp_port": 465,
            "smtp_security": "ssl",
            "username": email,
            "save_sent": False,
            "signature": "",
        }
    )
    db.replace_folders(
        account["id"],
        [
            {"name": "INBOX", "delimiter": "/", "flags": [], "special_use": "inbox", "selectable": True},
            {"name": "Archive", "delimiter": "/", "flags": ["\\Archive"], "special_use": "archive", "selectable": True},
            {"name": "Trash", "delimiter": "/", "flags": ["\\Trash"], "special_use": "trash", "selectable": True},
            {"name": "Work", "delimiter": "/", "flags": [], "special_use": None, "selectable": True},
        ],
    )
    return account


def _seed_message(
    account_id: str,
    *,
    folder: str = "INBOX",
    uid: int = 1,
    uidvalidity: int = 100,
    subject: str = "Hello Stage5",
    raw_bytes: bytes | None = None,
    attachments: list[dict] | None = None,
    inline_file_data: bytes | None = None,
) -> tuple[str, Path, Path | None]:
    msg_id = db.message_local_id(account_id, folder, uidvalidity, uid)
    db.upsert_messages(
        [
            {
                "id": msg_id,
                "account_id": account_id,
                "folder": folder,
                "uid": uid,
                "uidvalidity": uidvalidity,
                "message_id": f"<msg-{folder}-{uid}@example.com>",
                "subject": subject,
                "from": [{"name": "Alice", "email": "alice@example.com"}],
                "to": [{"name": "Stage5 User", "email": "stage5@example.com"}],
                "cc": [{"name": "Bob", "email": "bob@example.com"}],
                "reply_to": [],
                "date_ts": 1730000000 + uid,
                "internal_date_ts": 1730000000 + uid,
                "snippet": "snippet",
                "flags": [],
                "is_seen": False,
                "is_flagged": False,
                "is_answered": False,
                "has_attachments": bool(attachments),
                "size": 1024,
            }
        ]
    )
    acct_dir = RAW_DIR / account_id
    acct_dir.mkdir(parents=True, exist_ok=True)
    raw_path = acct_dir / f"{msg_id}.eml"
    raw_path.write_bytes(raw_bytes or b"Subject: Hello\r\n\r\nBody text")
    inline_meta = []
    inline_path: Path | None = None
    if inline_file_data is not None:
        inline_path = acct_dir / f"{msg_id}.inline0"
        inline_path.write_bytes(inline_file_data)
        inline_meta = [
            {
                "cid": "img0@example.com",
                "part": "1",
                "content_type": "image/png",
                "size": len(inline_file_data),
                "file": inline_path.name,
            }
        ]
    db.save_message_body(
        msg_id,
        body_html="<p>Body HTML</p>",
        body_text="Body text",
        attachments=attachments or [],
        inline_images=inline_meta,
        snippet="Body text",
        has_attachments=bool(attachments),
        raw_path=str(raw_path),
    )
    return msg_id, raw_path, inline_path


def test_imap_move_prefers_move_capability_and_falls_back_to_copy_expunge():
    class _FakeMoveClient:
        def __init__(self, caps: list[str]) -> None:
            self._caps = {c.upper() for c in caps}
            self.calls: list[tuple] = []

        def has_capability(self, cap: str) -> bool:
            return cap.upper() in self._caps

        def move(self, uids, folder):
            self.calls.append(("move", list(uids), folder))

        def copy(self, uids, folder):
            self.calls.append(("copy", list(uids), folder))

        def add_flags(self, uids, flags, silent=False):
            self.calls.append(("add_flags", list(uids), list(flags), silent))

        def expunge(self, uids=None):
            self.calls.append(("expunge", list(uids) if uids is not None else None))

    move_client = _FakeMoveClient(["IMAP4REV1", "MOVE"])
    assert imap.move_messages(move_client, [101], "Archive") == "move"
    assert move_client.calls == [("move", [101], "Archive")]

    uidplus_client = _FakeMoveClient(["IMAP4REV1", "UIDPLUS"])
    assert imap.move_messages(uidplus_client, [202], "Trash") == "copy_delete"
    assert uidplus_client.calls == [
        ("copy", [202], "Trash"),
        ("add_flags", [202], ["\\Deleted"], True),
        ("expunge", [202]),
    ]

    plain_client = _FakeMoveClient(["IMAP4REV1"])
    assert imap.move_messages(plain_client, [303], "Work") == "copy_delete"
    assert plain_client.calls == [
        ("copy", [303], "Work"),
        ("add_flags", [303], ["\\Deleted"], True),
        ("expunge", None),
    ]


def test_move_archive_delete_endpoints_and_cache_cleanup(monkeypatch):
    app = create_app(testing=True)
    with TestClient(app) as client:
        account = _seed_account("lifecycle@example.com")
        msg_move, raw_move, inline_move = _seed_message(
            account["id"], uid=10, inline_file_data=b"\x89PNG"
        )
        msg_arch, raw_arch, _ = _seed_message(account["id"], uid=11)
        msg_trash, raw_trash, _ = _seed_message(account["id"], uid=12)
        msg_in_trash, raw_in_trash, _ = _seed_message(
            account["id"], folder="Trash", uid=20
        )

        actions_called: list[tuple] = []

        class _Session:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        monkeypatch.setattr(imap, "imap_session", lambda _acct: _Session())
        monkeypatch.setattr(imap, "select_folder", lambda _c, _f, readonly=False: 100)

        def fake_move(_c, uids, destination):
            actions_called.append(("move", list(uids), destination))
            return "move"

        def fake_perm_delete(_c, uids):
            actions_called.append(("delete_permanent", list(uids)))

        monkeypatch.setattr(imap, "move_messages", fake_move)
        monkeypatch.setattr(imap, "delete_messages_permanently", fake_perm_delete)

        # 1. Move to custom folder
        res = client.post(
            f"/api/messages/{msg_move}/move",
            headers=_auth(client),
            json={"folder": "Work"},
        )
        assert res.status_code == 200
        assert res.json()["action"] == "move"
        assert res.json()["target_folder"] == "Work"
        assert db.get_message(msg_move) is None
        assert not raw_move.exists()
        assert inline_move is not None and not inline_move.exists()

        # 2. Archive
        res = client.post(f"/api/messages/{msg_arch}/archive", headers=_auth(client))
        assert res.status_code == 200
        assert res.json()["action"] == "archive"
        assert res.json()["target_folder"] == "Archive"
        assert db.get_message(msg_arch) is None
        assert not raw_arch.exists()

        # 3. Delete from INBOX -> moves to Trash
        res = client.post(f"/api/messages/{msg_trash}/delete", headers=_auth(client))
        assert res.status_code == 200
        assert res.json()["action"] == "trash"
        assert res.json()["target_folder"] == "Trash"
        assert db.get_message(msg_trash) is None
        assert not raw_trash.exists()

        # 4. Delete inside Trash without permanent=True must fail safely
        res = client.post(
            f"/api/messages/{msg_in_trash}/delete",
            headers=_auth(client),
            json={"permanent": False},
        )
        assert res.status_code == 400
        assert res.json()["code"] == "confirm_permanent_delete"
        assert db.get_message(msg_in_trash) is not None
        assert raw_in_trash.exists()

        # 5. Confirmed permanent delete inside Trash succeeds
        res = client.post(
            f"/api/messages/{msg_in_trash}/delete",
            headers=_auth(client),
            json={"permanent": True},
        )
        assert res.status_code == 200
        assert res.json()["action"] == "delete_permanent"
        assert db.get_message(msg_in_trash) is None
        assert not raw_in_trash.exists()

        assert actions_called == [
            ("move", [10], "Work"),
            ("move", [11], "Archive"),
            ("move", [12], "Trash"),
            ("delete_permanent", [20]),
        ]


def test_uidvalidity_mismatch_aborts_move_and_delete_without_losing_local_data(
    monkeypatch,
):
    app = create_app(testing=True)
    with TestClient(app):
        account = _seed_account("uidguard@example.com")
        msg_id, raw_path, _ = _seed_message(account["id"], uid=50, uidvalidity=100)

        class _Session:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        mutated = {"count": 0}
        monkeypatch.setattr(imap, "imap_session", lambda _acct: _Session())
        monkeypatch.setattr(imap, "select_folder", lambda _c, _f, readonly=False: 999)
        monkeypatch.setattr(
            imap,
            "move_messages",
            lambda *_args, **_kw: mutated.__setitem__("count", mutated["count"] + 1),
        )
        monkeypatch.setattr(
            imap,
            "delete_messages_permanently",
            lambda *_args, **_kw: mutated.__setitem__("count", mutated["count"] + 1),
        )

        with pytest.raises(MailError) as exc_move:
            service.move_message(msg_id, "Archive")
        assert exc_move.value.code == "folder_rebuilt"
        assert exc_move.value.status_code == 409

        with pytest.raises(MailError) as exc_del:
            service.delete_message(msg_id, permanent=True)
        assert exc_del.value.code == "folder_rebuilt"
        assert exc_del.value.status_code == 409

        assert mutated["count"] == 0
        assert db.get_message(msg_id) is not None
        assert raw_path.exists()


def test_send_forward_extracts_selected_original_attachments(monkeypatch):
    raw_msg = EmailMessage()
    raw_msg["From"] = "alice@example.com"
    raw_msg["To"] = "fwd@example.com"
    raw_msg["Subject"] = "Docs"
    raw_msg.set_content("See attached files.")
    raw_msg.add_attachment(
        b"%PDF-1.4-first", maintype="application", subtype="pdf", filename="report.pdf"
    )
    raw_msg.add_attachment(
        b"important notes", maintype="text", subtype="plain", filename="notes.txt"
    )
    raw_bytes = raw_msg.as_bytes()

    app = create_app(testing=True)
    with TestClient(app) as client:
        account = _seed_account("fwd@example.com")
        msg_id, _raw_path, _ = _seed_message(
            account["id"],
            uid=30,
            raw_bytes=raw_bytes,
            attachments=[
                {"index": 0, "filename": "report.pdf", "content_type": "application/pdf", "size": 14, "part": ""},
                {"index": 1, "filename": "notes.txt", "content_type": "text/plain", "size": 15, "part": ""},
            ],
        )

        captured: dict = {}

        def fake_prepare_and_send(acct, **kwargs):
            captured["account"] = acct
            captured.update(kwargs)
            return {"message_id": "<sent-1@example.com>", "recipients": ["bob@example.com"], "raw": b""}

        monkeypatch.setattr(service.smtp, "prepare_and_send", fake_prepare_and_send)

        res = client.post(
            "/api/send",
            headers=_auth(client),
            data={
                "account_id": account["id"],
                "to": "bob@example.com",
                "subject": "Fwd: Docs",
                "text": "Forwarding notes only.",
                "forward_from_message_id": msg_id,
                "forward_attachment_indices": "1",
            },
            files=[("attachments", ("extra.txt", b"extra payload", "text/plain"))],
        )
        assert res.status_code == 200
        sent_atts = captured["attachments"]
        assert len(sent_atts) == 2
        assert sent_atts[0] == ("notes.txt", "text/plain", b"important notes")
        assert sent_atts[1] == ("extra.txt", "text/plain", b"extra payload")


def test_imap_starttls_and_legacy_account_backwards_compatibility(monkeypatch):
    assert imap.effective_imap_security({"imap_ssl": 1, "imap_security": ""}) == "ssl"
    assert imap.effective_imap_security({"imap_ssl": 0, "imap_security": ""}) == "none"
    assert imap.effective_imap_security({"imap_ssl": 0, "imap_security": "starttls"}) == "starttls"

    events: list[tuple] = []

    class _FakeImapClient:
        def __init__(self, host, port, ssl, ssl_context, timeout):
            events.append(("init", host, port, ssl, ssl_context is not None))

        def starttls(self, ssl_context=None):
            events.append(("starttls", ssl_context is not None))

        def login(self, username, password):
            events.append(("login", username, password))

        def logout(self):
            events.append(("logout",))

    monkeypatch.setattr(imap, "IMAPClient", _FakeImapClient)

    app = create_app(testing=True)
    with TestClient(app) as client:
        probe_calls: list[dict] = []

        def fake_probe(acct):
            probe_calls.append(dict(acct))
            return [
                {"name": "INBOX", "delimiter": "/", "flags": [], "special_use": "inbox", "selectable": True}
            ]

        monkeypatch.setattr(service, "_probe_account", fake_probe)

        res = client.post(
            "/api/accounts",
            headers=_auth(client),
            json={
                "provider": "custom",
                "email": "starttls@example.com",
                "password": "pw",
                "imap_host": "imap.starttls.local",
                "imap_port": 143,
                "imap_security": "starttls",
                "smtp_host": "smtp.starttls.local",
                "smtp_port": 587,
                "smtp_security": "starttls",
            },
        )
        assert res.status_code == 200
        acct_data = res.json()["account"]
        assert acct_data["imap_security"] == "starttls"
        assert acct_data["imap_ssl"] is False

        stored = db.get_account(acct_data["id"])
        assert stored is not None
        imap.open_imap(stored)
        assert events[:3] == [
            ("init", "imap.starttls.local", 143, False, False),
            ("starttls", True),
            ("login", "starttls@example.com", "pw"),
        ]

        # Switching security back to ssl via PATCH triggers probe and updates both columns
        res2 = client.patch(
            f"/api/accounts/{acct_data['id']}",
            headers=_auth(client),
            json={"imap_security": "ssl", "imap_port": 993},
        )
        assert res2.status_code == 200
        assert res2.json()["account"]["imap_security"] == "ssl"
        assert res2.json()["account"]["imap_ssl"] is True
        assert len(probe_calls) == 2


def test_tray_controller_menu_unread_tooltip_and_notification_cooldown(monkeypatch, tmp_path):
    icon_file = tmp_path / "maildesk.ico"
    icon_file.write_bytes(b"fake-icon")

    created: dict = {}

    class _FakeMenuItem:
        def __init__(self, text, action, default=False):
            self.text = text
            self.action = action
            self.default = default

    class _FakeMenu:
        SEPARATOR = object()

        def __init__(self, *items):
            self.items = items

    class _FakeIcon:
        def __init__(self, name, image, title, menu):
            self.name = name
            self.image = image
            self.title = title
            self.menu = menu
            self.notifications: list[tuple[str, str]] = []
            created["icon"] = self

        def notify(self, message, title):
            self.notifications.append((title, message))

        def stop(self):
            pass

    fake_pystray = SimpleNamespace(Icon=_FakeIcon, Menu=_FakeMenu, MenuItem=_FakeMenuItem)
    fake_pil = SimpleNamespace(
        Image=SimpleNamespace(open=lambda _p: SimpleNamespace(convert=lambda _m: "RGBA_IMG"))
    )

    real_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "pystray":
            return fake_pystray
        if name == "PIL":
            return fake_pil
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    fake_clock = {"t": 100.0}
    monkeypatch.setattr(desktop.time, "monotonic", lambda: fake_clock["t"])

    window_events: list[str] = []
    window = SimpleNamespace(
        show=lambda: window_events.append("show"),
        restore=lambda: window_events.append("restore"),
    )
    callbacks: list[str] = []
    tray = desktop.TrayController(
        icon_file,
        window,
        lambda: callbacks.append("exit"),
        on_sync=lambda: callbacks.append("sync"),
        on_compose=lambda: callbacks.append("compose"),
    )
    assert tray.available is True
    labels = [
        item.text if hasattr(item, "text") else "SEP"
        for item in created["icon"].menu.items
    ]
    assert labels == ["打开 MailDesk", "立即同步", "写邮件", "SEP", "退出"]

    tray._sync()
    tray._compose()
    assert callbacks == ["sync", "compose"]
    assert window_events == ["show", "restore"]

    assert "7 封未读" in tray.update_unread(7)
    assert created["icon"].title == f"{desktop.APP_TITLE} (7 封未读)"
    assert tray.update_unread(0) == desktop.APP_TITLE
    assert created["icon"].title == desktop.APP_TITLE

    assert tray.notify_new_mail(2, subject="周报", sender="Alice", min_interval=30.0) is True
    assert created["icon"].notifications[-1][0] == "收到 2 封新邮件"

    # Within cooldown window: suppressed and accumulated
    fake_clock["t"] = 110.0
    assert tray.notify_new_mail(3, subject="审批", sender="Bob", min_interval=30.0) is False
    assert len(created["icon"].notifications) == 1

    # Past cooldown window: coalesced total (3 suppressed + 1 new = 4)
    fake_clock["t"] = 135.0
    assert tray.notify_new_mail(1, subject="通知", sender="Carol", min_interval=30.0) is True
    assert created["icon"].notifications[-1][0] == "收到 4 封新邮件"


def test_desktop_tray_state_and_actions_api():
    app = create_app(testing=True)
    received: list[tuple] = []
    app.state.tray_status_callback = lambda u, n, s, snd: received.append((u, n, s, snd)) or (n > 0)
    app.state.pending_desktop_actions.extend(["sync", "compose"])

    with TestClient(app) as client:
        res = client.post(
            "/api/desktop/tray-state",
            headers=_auth(client),
            json={"unread": 4, "new_messages": 2, "latest_subject": "Hi", "latest_sender": "Alice"},
        )
        assert res.status_code == 200
        assert res.json() == {"ok": True, "notified": True}
        assert received == [(4, 2, "Hi", "Alice")]

        act1 = client.get("/api/desktop/actions", headers=_auth(client))
        assert act1.status_code == 200
        assert act1.json() == {"actions": ["sync", "compose"]}

        act2 = client.get("/api/desktop/actions", headers=_auth(client))
        assert act2.status_code == 200
        assert act2.json() == {"actions": []}


def test_reader_dark_theme_and_stage5_frontend_assets():
    app = create_app(testing=True)
    with TestClient(app) as client:
        account = _seed_account("theme@example.com")
        msg_id, _, _ = _seed_message(account["id"], uid=77)
        body_url = service.email_frame_url(msg_id)

        dark_res = client.get(f"{body_url}&theme=dark")
        assert dark_res.status_code == 200
        assert 'data-theme="dark"' in dark_res.text
        assert "color-scheme: dark;" in dark_res.text

        light_res = client.get(f"{body_url}&theme=light")
        assert light_res.status_code == 200
        assert 'data-theme="light"' in light_res.text
        assert "color-scheme: dark;" not in light_res.text

    list_js = (PROJECT_ROOT / "app" / "static" / "js" / "views" / "list.js").read_text(encoding="utf-8")
    utils_js = (PROJECT_ROOT / "app" / "static" / "js" / "utils.js").read_text(encoding="utf-8")
    compose_js = (PROJECT_ROOT / "app" / "static" / "js" / "modals" / "compose.js").read_text(encoding="utf-8")
    main_js = (PROJECT_ROOT / "app" / "static" / "js" / "main.js").read_text(encoding="utf-8")
    tokens_css = (PROJECT_ROOT / "app" / "static" / "css" / "tokens.css").read_text(encoding="utf-8")

    assert 'data-filter="attachments"' in list_js
    assert "日期未知" in utils_js
    assert "replyAllRecipients" in compose_js
    assert "maildesk.draft:" in compose_js
    assert "forward_attachment_indices" in compose_js
    assert "ArrowDown" in main_js and "ArrowUp" in main_js
    assert '[data-theme="dark"]' in tokens_css
