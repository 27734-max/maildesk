from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app import db
from app.config import RAW_DIR
from app.mail import imap
from app.mail.parser import has_remote_images
from app.mail.providers import get_provider

EMAIL_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")
HOST_RE = re.compile(r"^[A-Za-z0-9._:\[\]-]{1,255}$")
COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]")


def _addresses(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return value
    try:
        parsed = json.loads(value or "[]")
        return parsed if isinstance(parsed, list) else []
    except (TypeError, json.JSONDecodeError):
        return []


def _addresses_json(value: Any) -> list[str]:
    try:
        parsed = json.loads(value or "[]")
        return parsed if isinstance(parsed, list) else []
    except (TypeError, json.JSONDecodeError):
        return []


def _with_unread(row: dict[str, Any]) -> dict[str, Any]:
    """Attach unread counters to a single account row without rescanning all."""
    counts = db.account_unread(row["id"])
    row["inbox_unread"] = counts["inbox_unread"]
    row["total_unread"] = counts["total_unread"]
    return row


def account_connection_status(row: dict[str, Any]) -> tuple[str, str, str]:
    error = str(row.get("sync_error") or "").strip()
    last_sync = row.get("last_sync_at")
    if error:
        return "error", "连接异常", error
    if last_sync:
        return "online", "连接正常", "凭据有效，可正常收发邮件。"
    return "unknown", "尚未验证", "添加后还没有完成首次同步，点击可检测连接。"


def serialize_account(row: dict[str, Any]) -> dict[str, Any]:
    provider_key = row.get("provider", "custom")
    try:
        provider_info = get_provider(provider_key)
        provider_label = provider_info["label"]
    except KeyError:
        provider_label = provider_key
    status, status_label, status_detail = account_connection_status(row)
    return {
        "id": row["id"],
        "provider": provider_key,
        "provider_label": provider_label,
        "email": row["email"],
        "display_name": row.get("display_name") or row["email"].split("@")[0],
        "color": row.get("color") or "#0e6b5b",
        "auth_type": row["auth_type"],
        "signature": row.get("signature") or "",
        "save_sent": bool(row.get("save_sent")),
        "last_sync_at": row.get("last_sync_at"),
        "sync_error": row.get("sync_error"),
        "connection_status": status,
        "connection_label": status_label,
        "connection_detail": status_detail,
        "created_at": row.get("created_at"),
        "imap_host": row.get("imap_host"),
        "imap_port": int(row["imap_port"]) if row.get("imap_port") is not None else None,
        "imap_ssl": bool(row.get("imap_ssl", True)),
        "imap_security": imap.effective_imap_security(row),
        "smtp_host": row.get("smtp_host"),
        "smtp_port": int(row["smtp_port"]) if row.get("smtp_port") is not None else None,
        "smtp_security": row.get("smtp_security") or "ssl",
        "username": row.get("username") or row["email"],
        "inbox_unread": int(row.get("inbox_unread") or 0),
        "total_unread": int(row.get("total_unread") or 0),
    }


def serialize_folder(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": row["name"],
        "delimiter": row.get("delimiter"),
        "flags": row.get("flags") or _addresses_json(row.get("flags_json")),
        "special_use": row.get("special_use"),
        "selectable": bool(row.get("selectable", True)),
        "total": int(row.get("total") or 0),
        "unread": int(row.get("unread") or 0),
        "last_sync_at": row.get("last_sync_at"),
    }


def serialize_summary(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "account_id": row["account_id"],
        "folder": row["folder"],
        "subject": row.get("subject") or "(无主题)",
        "from": _addresses(row.get("from_json")),
        "to": _addresses(row.get("to_json")),
        "cc": _addresses(row.get("cc_json")),
        "reply_to": _addresses(row.get("reply_to_json")),
        "date_ts": int(row.get("date_ts") or 0),
        "snippet": row.get("snippet") or "",
        "flags": _addresses_json(row.get("flags_json")),
        "is_seen": bool(row.get("is_seen")),
        "is_flagged": bool(row.get("is_flagged")),
        "is_answered": bool(row.get("is_answered")),
        "has_attachments": bool(row.get("has_attachments")),
        "size": int(row.get("size") or 0),
        "message_id": row.get("message_id"),
        "account_email": row.get("account_email") or row.get("email"),
        "account_display_name": row.get("account_display_name"),
        "account_color": row.get("account_color"),
        "account_provider": row.get("account_provider"),
    }


def serialize_detail(row: dict[str, Any]) -> dict[str, Any]:
    from app.mail.services.renderer import _inline_url, email_frame_url

    value = serialize_summary(row)
    attachments = _addresses(row.get("attachments_json"))
    inline_images = _addresses(row.get("inline_json"))
    value.update(
        {
            # The HTML body is served by a dedicated endpoint so it gets its
            # own CSP header and can be rendered in a sandboxed frame.
            "body_url": email_frame_url(row["id"]),
            "body_text": row.get("body_text") or "",
            "attachments": attachments,
            "inline_images": [
                {
                    "cid": item.get("cid"),
                    "content_type": item.get("content_type"),
                    "url": _inline_url(row["id"], index),
                }
                for index, item in enumerate(inline_images)
            ],
            "remote_images": has_remote_images(row.get("body_html")),
            "raw_available": bool(
                row.get("raw_path") and Path(row["raw_path"]).exists()
            ),
        }
    )
    return value


def _remove_message_cache_files(
    account_id: str, rows: list[dict[str, Any]]
) -> None:
    """Remove local .eml and inline image cache files for deleted/rebuilt messages."""
    if not rows:
        return
    raw_root = RAW_DIR.resolve()
    safe_account = SAFE_ID_RE.sub("", account_id)
    account_dir = (RAW_DIR / safe_account).resolve() if safe_account else None

    def _safe_unlink(path: Path) -> None:
        try:
            resolved = path.resolve()
            if not resolved.is_relative_to(raw_root):
                return
            resolved.unlink(missing_ok=True)
        except OSError:
            pass

    for row in rows:
        raw_path = row.get("raw_path")
        if raw_path:
            _safe_unlink(Path(str(raw_path)))
        if account_dir is not None:
            for item in _addresses(row.get("inline_json")):
                filename = str(item.get("file") or "").strip()
                if filename and "/" not in filename and "\\" not in filename:
                    _safe_unlink(account_dir / filename)
