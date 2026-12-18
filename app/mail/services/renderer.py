from __future__ import annotations

import hashlib
import hmac
import html
import json
import re
import secrets
from typing import Any
from urllib.parse import quote

from app import db
from app.config import INLINE_URL_SECRET, current_port
from app.mail.errors import MailError
from app.mail.parser import sanitize_html
from app.mail.services.common import _addresses

_EMAIL_FRAME_CSS = """
  :root { color-scheme: light; }
  html, body {
    margin: 0 !important;
    padding: 0 !important;
    background: transparent !important;
    height: auto !important;
    min-height: 0 !important;
    max-height: none !important;
    overflow-x: hidden !important;
    overflow-y: hidden !important;
  }
  .maildesk-body, .maildesk-body * { box-sizing: border-box; }
  .maildesk-body {
    position: relative;
    display: flow-root;
    padding: 0 2px 12px;
    font-family: "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "PingFang SC", sans-serif;
    font-size: 15px; line-height: 1.72; color: #2E2D2A;
    word-wrap: break-word; overflow-wrap: anywhere;
    overflow-x: auto;
    -webkit-font-smoothing: antialiased;
  }
  .maildesk-body img { max-width: 100% !important; height: auto !important; border: 0; }
  .maildesk-body table { max-width: 100% !important; border-collapse: collapse; }
  .maildesk-body td, .maildesk-body th { max-width: 100%; }
  .maildesk-body a { color: #2A6E5C; text-decoration: underline; text-underline-offset: 2px; }
  .maildesk-body a:hover { color: #205849; }
  .maildesk-body blockquote {
    margin: 0 0 12px; padding: 2px 0 2px 14px;
    border-left: 2.5px solid #D3CEC5; color: #6C6963;
  }
  .maildesk-body pre, .maildesk-body code { font-family: "Cascadia Code", Consolas, "Courier New", monospace; font-size: 12.5px; }
  .maildesk-body pre { white-space: pre-wrap; overflow-wrap: anywhere; background: #F0EDE6; padding: 12px 14px; border-radius: 8px; }
  .maildesk-body .plain-body { margin: 0; padding: 0; background: transparent; border-radius: 0; font-family: inherit; font-size: 15px; line-height: 1.8; }
  .maildesk-body hr { border: 0; border-top: 1px solid #E4E0D8; margin: 18px 0; }
  .maildesk-body h1, .maildesk-body h2, .maildesk-body h3, .maildesk-body h4 { line-height: 1.4; color: #262523; }
  .maildesk-body h1 { font-size: 24px; } .maildesk-body h2 { font-size: 20px; } .maildesk-body h3 { font-size: 17px; }
  .maildesk-body p { margin-top: 0; }
  .maildesk-body ::selection { background: #DFECE6; }
"""

_EMAIL_FRAME_DARK_CSS = """
  :root { color-scheme: dark; }
  .maildesk-body { color: #D8D4CC; }
  .maildesk-body h1, .maildesk-body h2, .maildesk-body h3, .maildesk-body h4 { color: #E6E3DC; }
  .maildesk-body a { color: #6FB59F; }
  .maildesk-body a:hover { color: #8DC9B6; }
  .maildesk-body blockquote { border-left-color: #46433D; color: #9A968E; }
  .maildesk-body pre { background: #272623; color: #D8D4CC; }
  .maildesk-body hr { border-top-color: #34322E; }
  .maildesk-body ::selection { background: #213730; color: #E6E3DC; }
"""

_LOOPBACK_ORIGIN_RE = re.compile(
    r"^https?://(?:127\.0\.0\.1|localhost|\[::1\]|testserver)(?::\d{1,5})?$",
    re.IGNORECASE,
)


def _inline_signature(message_id: str, index: int) -> str:
    digest = hmac.new(
        INLINE_URL_SECRET.encode(),
        f"{message_id}:{index}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return digest[:32]


def _inline_url(message_id: str, index: int) -> str:
    return (
        f"/api/messages/{quote(message_id, safe='')}/inline/{index}"
        f"?k={_inline_signature(message_id, index)}"
    )


def verify_inline_token(message_id: str, index: int, token: str | None) -> bool:
    if not token:
        return False
    expected = _inline_signature(message_id, index)
    try:
        return hmac.compare_digest(
            expected.encode(), str(token).encode("utf-8", "surrogateescape")
        )
    except (TypeError, UnicodeError):
        return False


def _rewrite_cid(
    html_body: str, message_id: str, inline_images: list[dict[str, Any]]
) -> str:
    """Point `cid:` references at the tokenized inline image endpoint."""
    lookup: dict[str, str] = {}
    for index, item in enumerate(inline_images):
        cid = str(item.get("cid") or "").strip()
        if not cid:
            continue
        url = _inline_url(message_id, index)
        for variant in {
            cid,
            quote(cid, safe=""),
            quote(cid, safe="@"),
            cid.replace("@", "%40"),
        }:
            if variant:
                lookup[variant.casefold()] = url
    if not lookup:
        return html_body

    def replace(match: re.Match[str]) -> str:
        ref = match.group(1)
        return lookup.get(ref.casefold(), match.group(0))

    return re.sub(r"cid:([^\"'\s<>()]+)", replace, html_body, flags=re.IGNORECASE)


def _body_signature(message_id: str) -> str:
    digest = hmac.new(
        INLINE_URL_SECRET.encode(),
        f"{message_id}:body".encode(),
        hashlib.sha256,
    ).hexdigest()
    return digest[:32]


def email_frame_url(message_id: str) -> str:
    return (
        f"/api/messages/{quote(message_id, safe='')}/body"
        f"?k={_body_signature(message_id)}"
    )


def verify_body_token(message_id: str, token: str | None) -> bool:
    if not token:
        return False
    expected = _body_signature(message_id)
    try:
        return hmac.compare_digest(
            expected.encode(), str(token).encode("utf-8", "surrogateescape")
        )
    except (TypeError, UnicodeError):
        return False


def _normalize_parent_origin(origin: str | None) -> str:
    candidate = (origin or "").strip()
    if candidate and _LOOPBACK_ORIGIN_RE.fullmatch(candidate):
        return candidate
    return "*"


def _email_resize_script(parent_origin: str | None = None) -> str:
    # The reader iframe is sandboxed without `allow-same-origin`, so its own
    # window.origin is opaque ("null") and it cannot inspect window.parent.
    # Pin targetOrigin to the verified loopback Host origin when available
    # (falling back to "*" only when no Host header is supplied); the parent
    # listener also verifies `event.source === frame.contentWindow`.
    target_origin = json.dumps(_normalize_parent_origin(parent_origin))
    return f"""
      (function () {{
        var last = 0;
        var targetOrigin = {target_origin};
        var root = document.getElementById('maildesk-body');
        function send() {{
          var boxHeight = root ? Math.ceil(root.getBoundingClientRect().height) : 0;
          var rootScroll = root ? root.scrollHeight : 0;
          var bodyScroll = document.body ? document.body.scrollHeight : 0;
          var height = Math.max(boxHeight, rootScroll, bodyScroll, 160);
          if (Math.abs(height - last) < 2) return;
          last = height;
          parent.postMessage({{ type: 'maildesk-height', height: height }}, targetOrigin);
        }}
        window.addEventListener('load', send);
        window.addEventListener('resize', send);
        if (window.ResizeObserver) {{
          var observer = new ResizeObserver(send);
          observer.observe(root || document.documentElement);
        }}
        Array.prototype.forEach.call(document.querySelectorAll('img'), function (img) {{
          img.addEventListener('load', send);
          img.addEventListener('error', send);
        }});
        setTimeout(send, 60);
        setTimeout(send, 400);
      }})();
"""


def _email_csp(allow_remote: bool, nonce: str) -> str:
    port = current_port()
    remote = " http: https:" if allow_remote else ""
    origins = f"http://127.0.0.1:{port} http://localhost:{port} http://[::1]:{port}"
    return (
        "default-src 'none'; "
        f"img-src data: cid: {origins}{remote}; "
        "style-src 'unsafe-inline'; "
        f"script-src 'nonce-{nonce}'; "
        f"font-src data:{remote}; "
        f"media-src data:{remote}; "
        "base-uri 'none'; form-action 'none'; "
        "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox"
    )


def _email_document_html(
    body_html: str,
    nonce: str,
    *,
    parent_origin: str | None = None,
    theme: str = "light",
) -> str:
    theme_mode = "dark" if str(theme or "").strip().lower() == "dark" else "light"
    css = _EMAIL_FRAME_CSS + (_EMAIL_FRAME_DARK_CSS if theme_mode == "dark" else "")
    return (
        f'<!DOCTYPE html>\n<html lang="zh-CN" data-theme="{theme_mode}">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="referrer" content="no-referrer">\n'
        '<base target="_blank">\n<style>'
        + css
        + "</style>\n</head>\n<body>\n"
        + '<div id="maildesk-body" class="maildesk-body" dir="auto">'
        + body_html
        + "</div>\n"
        + f'<script nonce="{nonce}">{_email_resize_script(parent_origin)}</script>'
        + "</body>\n</html>"
    )


def email_document(
    message_id: str,
    *,
    allow_remote: bool = False,
    parent_origin: str | None = None,
    theme: str = "light",
) -> tuple[str, str]:
    """Render the HTML document for the reader iframe with its own CSP."""
    row = db.get_message(message_id)
    if not row:
        raise MailError("找不到这封邮件。", code="message_not_found", status_code=404)
    inline_images = _addresses(row.get("inline_json"))
    body_html = row.get("body_html")
    if body_html:
        # Revalidate persisted HTML so older caches receive current protections.
        body_html = sanitize_html(body_html, allow_remote=allow_remote)
        if inline_images:
            body_html = _rewrite_cid(body_html, message_id, inline_images)
    else:
        text = html.escape(row.get("body_text") or "（无正文）")
        body_html = f'<pre class="plain-body">{text}</pre>'
    nonce = secrets.token_hex(16)
    return (
        _email_document_html(
            body_html, nonce, parent_origin=parent_origin, theme=theme
        ),
        _email_csp(allow_remote, nonce),
    )
