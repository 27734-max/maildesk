from __future__ import annotations

import mimetypes
import re
from pathlib import Path

from app import __version__, config
from app.mail import service
from app.mail.services import accounts, common, messages, renderer, sending, sync

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_version_single_source_matches_version_info():
    assert __version__ == config.APP_VERSION
    version_info = (PROJECT_ROOT / "assets" / "version_info.txt").read_text(
        encoding="utf-8"
    )
    assert f"StringStruct('FileVersion', '{__version__}')" in version_info
    assert f"StringStruct('ProductVersion', '{__version__}')" in version_info


def test_windows_mime_types_and_es_module_serving(client):
    assert mimetypes.guess_type("main.js")[0] in {
        "application/javascript",
        "text/javascript",
    }
    assert mimetypes.guess_type("styles.css")[0] == "text/css"

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert '<script type="module" src="/static/js/main.js"></script>' in index_resp.text
    for unused_symbol in ('id="i-external"', 'id="i-more"', 'id="i-wifi-off"'):
        assert unused_symbol not in index_resp.text

    js_resp = client.get("/static/js/main.js")
    assert js_resp.status_code == 200
    assert "javascript" in js_resp.headers["content-type"]

    css_resp = client.get("/static/styles.css")
    assert css_resp.status_code == 200
    assert "text/css" in css_resp.headers["content-type"]

    tokens_resp = client.get("/static/css/tokens.css")
    assert tokens_resp.status_code == 200
    assert "text/css" in tokens_resp.headers["content-type"]


def test_service_facade_reexports_modular_subpackage():
    assert service.bootstrap is accounts.bootstrap
    assert service.sync_folder is sync.sync_folder
    assert service.open_message is messages.open_message
    assert service.email_document is renderer.email_document
    assert service.send_email is sending.send_email
    assert service.serialize_account is common.serialize_account


def test_frontend_dead_code_removed_and_compose_improved():
    js_root = PROJECT_ROOT / "app" / "static" / "js"
    add_js = (js_root / "modals" / "add-account.js").read_text(encoding="utf-8")
    assert "modal.body.addEventListener" not in add_js

    compose_js = (js_root / "modals" / "compose.js").read_text(encoding="utf-8")
    assert "replaceComposeSignature" in compose_js
    assert "在这里写下邮件正文…" in compose_js
    assert "添加转发附言（可选）…" in compose_js
    assert "updateComposeAccountDot" not in compose_js

    help_js = (js_root / "help-content.js").read_text(encoding="utf-8")
    assert "IMAP STARTTLS：143" not in help_js


def test_css_modules_have_no_duplicate_top_level_selectors():
    css_dir = PROJECT_ROOT / "app" / "static" / "css"
    css_files = sorted(css_dir.glob("*.css"))
    assert len(css_files) >= 6
    seen_selectors: set[str] = set()
    for path in css_files:
        text = re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.S)
        assert text.count("{") == text.count("}"), f"unbalanced braces in {path.name}"
        i = 0
        n = len(text)
        while i < n:
            while i < n and text[i].isspace():
                i += 1
            if i >= n:
                break
            start = i
            while i < n and text[i] not in "{;":
                i += 1
            if i >= n or text[i] == ";":
                i += 1
                continue
            sel = " ".join(text[start:i].split())
            depth = 0
            while i < n:
                if text[i] == "{":
                    depth += 1
                elif text[i] == "}":
                    depth -= 1
                    if depth == 0:
                        i += 1
                        break
                i += 1
            if sel.startswith(("@media", "@keyframes")):
                continue
            assert sel not in seen_selectors, f"duplicate selector {sel!r} in {path.name}"
            seen_selectors.add(sel)
