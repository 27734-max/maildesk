from __future__ import annotations

import json
import os
import re
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app import __version__, db
from app.config import (
    ACCOUNT_COLORS,
    DATA_DIR,
    DESKTOP_MODE,
    INITIAL_SYNC_LIMIT,
    OLDER_SYNC_LIMIT,
    RAW_DIR,
)
from app.mail import imap, smtp
from app.mail.errors import MailError
from app.mail.parser import (
    attachment_from_raw,
    has_remote_images,
    parse_raw_message,
)
from app.mail.providers import get_provider, public_providers
from app.security import (
    EncryptionError,
    decrypt_text,
    encrypt_json,
    encrypt_text,
)

EMAIL_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")
HOST_RE = re.compile(r"^[A-Za-z0-9._:\[\]-]{1,255}$")
COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]")

_SYNC_LOCKS: dict[tuple[str, str], threading.Lock] = {}
_SYNC_LOCKS_GUARD = threading.Lock()


def _sync_lock(account_id: str, folder: str) -> threading.Lock:
    with _SYNC_LOCKS_GUARD:
        key = (account_id, folder)
        lock = _SYNC_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _SYNC_LOCKS[key] = lock
        return lock


# ---------------------------------------------------------------------------
# Serializers
# ---------------------------------------------------------------------------


def _addresses(value: Any) -> list[dict[str, str]]:
    if isinstance(value, list):
        return value
    try:
        parsed = json.loads(value or "[]")
        return parsed if isinstance(parsed, list) else []
    except (TypeError, json.JSONDecodeError):
        return []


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
        "smtp_host": row.get("smtp_host"),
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


def _addresses_json(value: Any) -> list[str]:
    try:
        parsed = json.loads(value or "[]")
        return parsed if isinstance(parsed, list) else []
    except (TypeError, json.JSONDecodeError):
        return []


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
    value = serialize_summary(row)
    attachments = _addresses(row.get("attachments_json"))
    value.update(
        {
            "body_html": row.get("body_html"),
            "body_text": row.get("body_text") or "",
            "attachments": attachments,
            "remote_images": has_remote_images(row.get("body_html")),
            "raw_available": bool(
                row.get("raw_path") and Path(row["raw_path"]).exists()
            ),
        }
    )
    return value


# ---------------------------------------------------------------------------
# Bootstrap and accounts
# ---------------------------------------------------------------------------


def _oauth_public_config() -> dict[str, Any]:
    from app.config import GOOGLE_REDIRECT_URI, MICROSOFT_REDIRECT_URI

    result: dict[str, Any] = {}
    for provider, redirect in (
        ("google", GOOGLE_REDIRECT_URI),
        ("microsoft", MICROSOFT_REDIRECT_URI),
    ):
        row = db.get_oauth_client(provider)
        result[provider] = {
            "configured": bool(row),
            "client_id": (row or {}).get("client_id") or "",
            "has_secret": bool((row or {}).get("client_secret_enc")),
            "tenant": (row or {}).get("tenant")
            or ("common" if provider == "microsoft" else ""),
            "redirect_uri": redirect,
            "label": "Google" if provider == "google" else "Microsoft",
        }
    return result


def get_oauth_start_config(provider: str) -> dict[str, Any]:
    if provider not in {"google", "microsoft"}:
        raise MailError("不支持的 OAuth 服务。", code="unsupported_oauth_provider")
    row = db.get_oauth_client(provider)
    if not row:
        return {
            "client_id": "",
            "client_secret": "",
            "tenant": "common" if provider == "microsoft" else "",
        }
    secret = ""
    if row.get("client_secret_enc"):
        try:
            secret = decrypt_text(row["client_secret_enc"])
        except EncryptionError:
            secret = ""
    return {
        "client_id": row.get("client_id") or "",
        "client_secret": secret,
        "tenant": row.get("tenant") or ("common" if provider == "microsoft" else ""),
    }


def save_oauth_client_config(
    provider: str, client_id: str, client_secret: str | None, tenant: str | None
) -> None:
    existing = db.get_oauth_client(provider)
    if not client_id:
        raise MailError("请填写 OAuth 客户端 ID。", code="oauth_client_missing")
    if not client_secret and not (existing and existing.get("client_secret_enc")):
        if provider == "google":
            raise MailError(
                "请填写 Google OAuth 客户端密钥。",
                code="oauth_secret_missing",
                hint="Google Cloud 的桌面应用客户端会提供客户端 ID 和客户端密钥。",
            )
    secret_enc = (
        encrypt_text(client_secret)
        if client_secret
        else (existing or {}).get("client_secret_enc")
    )
    db.save_oauth_client(provider, client_id.strip(), secret_enc, tenant)


def bootstrap() -> dict[str, Any]:
    accounts = [serialize_account(row) for row in db.list_accounts()]
    return {
        "accounts": accounts,
        "providers": public_providers(),
        "oauth": _oauth_public_config(),
        "version": __version__,
        "unread_total": sum(account["total_unread"] for account in accounts),
        "data_dir": str(DATA_DIR),
        "desktop": DESKTOP_MODE,
        "limits": {"attachments": 10, "attachment_bytes": 20 * 1024 * 1024},
    }


def _clean_email(value: str) -> str:
    email = (value or "").strip()
    if not email or len(email) > 320 or "\n" in email or "\r" in email:
        raise MailError("请输入有效的邮箱地址。", code="invalid_email", status_code=400)
    if not EMAIL_RE.match(email):
        raise MailError(
            "邮箱地址格式不正确。",
            code="invalid_email",
            hint="示例：name@example.com",
            status_code=400,
        )
    local, domain = email.rsplit("@", 1)
    return f"{local}@{domain.lower()}"


def _clean_display_name(value: str | None, email: str) -> str:
    name = (value or "").strip().replace("\r", " ").replace("\n", " ")
    name = re.sub(r"\s+", " ", name)[:80]
    return name or email.split("@")[0]


def _next_color() -> str:
    accounts = db.list_accounts()
    return ACCOUNT_COLORS[len(accounts) % len(ACCOUNT_COLORS)]


def _validate_host(value: str | None, label: str) -> str:
    host = (value or "").strip()
    if not host or not HOST_RE.fullmatch(host) or "://" in host:
        raise MailError(f"请填写有效的 {label} 服务器地址。", code="invalid_server")
    return host


def _validate_port(value: Any, label: str) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError) as exc:
        raise MailError(f"{label} 端口格式不正确。", code="invalid_port") from exc
    if not 1 <= port <= 65535:
        raise MailError(f"{label} 端口超出范围。", code="invalid_port")
    return port


def _server_settings(payload: dict[str, Any], preset: dict[str, Any]) -> dict[str, Any]:
    if preset["key"] == "custom":
        smtp_security = str(payload.get("smtp_security") or "ssl").lower()
        if smtp_security not in {"ssl", "starttls", "none"}:
            raise MailError("SMTP 加密方式不正确。", code="invalid_smtp_security")
        return {
            "imap_host": _validate_host(payload.get("imap_host"), "IMAP"),
            "imap_port": _validate_port(payload.get("imap_port", 993), "IMAP"),
            "imap_ssl": bool(payload.get("imap_ssl", True)),
            "smtp_host": _validate_host(payload.get("smtp_host"), "SMTP"),
            "smtp_port": _validate_port(payload.get("smtp_port", 465), "SMTP"),
            "smtp_security": smtp_security,
        }
    return {
        "imap_host": preset["imap_host"],
        "imap_port": preset["imap_port"],
        "imap_ssl": bool(preset["imap_ssl"]),
        "smtp_host": preset["smtp_host"],
        "smtp_port": preset["smtp_port"],
        "smtp_security": preset["smtp_security"],
    }


def _probe_account(account: dict[str, Any]) -> list[dict[str, Any]]:
    folders = imap.list_folders(account)
    smtp.test_smtp(account)
    return folders


def _account_data(
    *,
    provider: dict[str, Any],
    email: str,
    display_name: str,
    auth_type: str,
    secret: dict[str, Any],
    servers: dict[str, Any],
    username: str,
    save_sent: bool,
    signature: str,
    color: str | None = None,
) -> dict[str, Any]:
    return {
        "provider": provider["key"],
        "email": email,
        "display_name": display_name,
        "color": color or _next_color(),
        "auth_type": auth_type,
        "secret_enc": encrypt_json(secret),
        **servers,
        "username": username or email,
        "save_sent": bool(save_sent),
        "signature": (signature or "")[:4000],
    }


def _validate_signature(value: str | None) -> str:
    return (value or "").replace("\x00", "")[:4000]


def create_password_account(payload: dict[str, Any]) -> dict[str, Any]:
    provider_key = str(payload.get("provider") or "").strip()
    try:
        provider = get_provider(provider_key)
    except KeyError as exc:
        raise MailError(str(exc), code="unknown_provider") from exc
    if "password" not in provider["auth_modes"]:
        raise MailError(
            f"{provider['label']} 不支持密码登录，请使用 OAuth 授权。",
            code="auth_mode_not_supported",
            hint="Outlook / Microsoft 365 已停用 IMAP 基本身份验证，必须通过 Microsoft OAuth 连接。",
        )
    if str(payload.get("auth_type") or provider["default_auth"]) != "password":
        raise MailError(
            "该登录方式需要走 OAuth 授权流程。",
            code="oauth_required",
            hint="请在添加账户窗口中选择 OAuth 授权登录。",
        )
    email = _clean_email(str(payload.get("email") or ""))
    existing = db.find_account_by_email(email)
    if existing:
        raise MailError(
            "这个邮箱已经添加过了。",
            code="account_exists",
            hint="在左侧账户栏点击该邮箱即可查看；如需更换授权码，请在账户设置中更新。",
            status_code=409,
        )
    password = str(payload.get("password") or "").strip()
    if not password:
        label = provider.get("password_label") or "密码"
        raise MailError(f"请填写{label}。", code="password_missing")
    if len(password) > 512:
        raise MailError("密码/授权码长度异常。", code="password_invalid")
    servers = _server_settings(payload, provider)
    username = str(payload.get("username") or email).strip() or email
    display_name = _clean_display_name(payload.get("display_name"), email)
    signature = _validate_signature(payload.get("signature"))
    account_data = _account_data(
        provider=provider,
        email=email,
        display_name=display_name,
        auth_type="password",
        secret={"password": password},
        servers=servers,
        username=username,
        save_sent=bool(payload.get("save_sent")),
        signature=signature,
    )
    probe = {**account_data, "id": "probe"}
    folders = _probe_account(probe)
    try:
        created = db.create_account(account_data)
    except Exception as exc:
        raise MailError(
            "保存账户失败，可能是本地数据库不可写。", code="account_save_failed"
        ) from exc
    try:
        db.replace_folders(created["id"], folders)
    except Exception:
        db.delete_account(created["id"])
        raise
    row = db.get_account(created["id"])
    assert row is not None
    row["inbox_unread"] = 0
    row["total_unread"] = 0
    return serialize_account(row)


def create_or_update_oauth_account(
    tokens: dict[str, Any], save_sent: bool = False
) -> dict[str, Any]:
    provider_key = {"google": "gmail", "microsoft": "outlook"}.get(
        tokens.get("provider")
    )
    if not provider_key:
        raise MailError("OAuth 服务类型无法识别。", code="unsupported_oauth_provider")
    provider = get_provider(provider_key)
    email = _clean_email(str(tokens.get("email") or ""))
    servers = {
        "imap_host": provider["imap_host"],
        "imap_port": provider["imap_port"],
        "imap_ssl": provider["imap_ssl"],
        "smtp_host": provider["smtp_host"],
        "smtp_port": provider["smtp_port"],
        "smtp_security": provider["smtp_security"],
    }
    display_name = _clean_display_name(tokens.get("name"), email)
    secret = {
        key: value for key, value in tokens.items() if key not in {"email", "name"}
    }
    secret["provider"] = tokens["provider"]
    existing = db.find_account_by_email(email)
    if existing and existing["provider"] != provider_key:
        raise MailError(
            "这个邮箱已经用其他方式添加过了。",
            code="account_exists",
            hint="请先在左侧删除原账户，再重新添加。",
            status_code=409,
        )
    if existing and existing["auth_type"] != "oauth":
        raise MailError(
            "这个邮箱已通过授权码/密码添加。",
            code="account_exists",
            hint="如需改用 OAuth，请先删除原账户后重新连接。",
            status_code=409,
        )
    if existing:
        candidate = {
            **existing,
            "display_name": existing.get("display_name") or display_name,
            "secret_enc": encrypt_json(secret),
            "save_sent": 1 if save_sent else existing.get("save_sent", 0),
        }
        folders = _probe_account(candidate)
        updated = db.update_account(
            existing["id"],
            {
                "secret_enc": candidate["secret_enc"],
                "display_name": candidate["display_name"],
                "save_sent": bool(candidate["save_sent"]),
                "sync_error": None,
            },
        )
        assert updated is not None
        db.replace_folders(existing["id"], folders)
        row = db.get_account(existing["id"])
        assert row is not None
        for account_row in db.list_accounts():
            if account_row["id"] == row["id"]:
                row["inbox_unread"] = account_row["inbox_unread"]
                row["total_unread"] = account_row["total_unread"]
                break
        return serialize_account(row)

    account_data = _account_data(
        provider=provider,
        email=email,
        display_name=display_name,
        auth_type="oauth",
        secret=secret,
        servers=servers,
        username=email,
        save_sent=save_sent,
        signature="",
    )
    probe = {**account_data, "id": "probe"}
    folders = _probe_account(probe)
    created = db.create_account(account_data)
    try:
        db.replace_folders(created["id"], folders)
    except Exception:
        db.delete_account(created["id"])
        raise
    row = db.get_account(created["id"])
    assert row is not None
    row["inbox_unread"] = 0
    row["total_unread"] = 0
    return serialize_account(row)


def update_account(account_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    account = db.get_account(account_id)
    if not account:
        raise MailError("账户不存在。", code="account_not_found", status_code=404)
    fields: dict[str, Any] = {}
    if "display_name" in payload:
        fields["display_name"] = _clean_display_name(
            str(payload.get("display_name") or ""), account["email"]
        )
    if "signature" in payload:
        fields["signature"] = _validate_signature(payload.get("signature"))
    if "save_sent" in payload:
        fields["save_sent"] = bool(payload.get("save_sent"))
    if "color" in payload:
        color = str(payload.get("color") or "")
        if not COLOR_RE.match(color):
            raise MailError("账户颜色格式不正确。", code="invalid_color")
        fields["color"] = color

    connection_fields = {
        "imap_host",
        "imap_port",
        "imap_ssl",
        "smtp_host",
        "smtp_port",
        "smtp_security",
        "username",
    }
    if (
        any(key in payload for key in connection_fields)
        and account["provider"] != "custom"
    ):
        raise MailError(
            "只有自定义 IMAP 账户可以修改服务器设置。", code="server_settings_locked"
        )

    new_password = payload.get("password")
    requires_probe = bool(new_password) or any(
        key in payload for key in connection_fields
    )
    candidate = dict(account)
    secret = None
    if new_password:
        if account["auth_type"] != "password":
            raise MailError("OAuth 账户不能设置密码。", code="not_password_account")
        password = str(new_password).strip()
        if not password:
            raise MailError("新授权码不能为空。", code="password_missing")
        secret = {"password": password}
        candidate["secret_enc"] = encrypt_json(secret)
        fields["secret_enc"] = candidate["secret_enc"]
    if account["provider"] == "custom":
        if "imap_host" in payload:
            fields["imap_host"] = _validate_host(
                str(payload.get("imap_host") or ""), "IMAP"
            )
        if "smtp_host" in payload:
            fields["smtp_host"] = _validate_host(
                str(payload.get("smtp_host") or ""), "SMTP"
            )
        if "imap_port" in payload:
            fields["imap_port"] = _validate_port(payload.get("imap_port"), "IMAP")
        if "smtp_port" in payload:
            fields["smtp_port"] = _validate_port(payload.get("smtp_port"), "SMTP")
        if "imap_ssl" in payload:
            fields["imap_ssl"] = bool(payload.get("imap_ssl"))
        if "smtp_security" in payload:
            security = str(payload.get("smtp_security") or "").lower()
            if security not in {"ssl", "starttls", "none"}:
                raise MailError("SMTP 加密方式不正确。", code="invalid_smtp_security")
            fields["smtp_security"] = security
        if "username" in payload:
            username = str(payload.get("username") or "").strip()
            if not username:
                raise MailError("用户名不能为空。", code="invalid_username")
            fields["username"] = username[:320]
        candidate.update(fields)

    if requires_probe:
        _probe_account(candidate)
    updated = db.update_account(account_id, fields)
    if not updated:
        raise MailError("账户不存在。", code="account_not_found", status_code=404)
    row = db.get_account(account_id)
    assert row is not None
    for item in db.list_accounts():
        if item["id"] == account_id:
            row["inbox_unread"] = item["inbox_unread"]
            row["total_unread"] = item["total_unread"]
            break
    return serialize_account(row)


def delete_account(account_id: str) -> None:
    account = db.get_account(account_id)
    if not account:
        raise MailError("账户不存在。", code="account_not_found", status_code=404)
    safe_id = SAFE_ID_RE.sub("", account_id)
    if safe_id:
        raw_dir = (RAW_DIR / safe_id).resolve()
        if str(raw_dir).startswith(str(RAW_DIR.resolve())) and raw_dir.exists():
            shutil.rmtree(raw_dir, ignore_errors=True)
    db.delete_account(account_id)


def test_account(account_id: str) -> dict[str, Any]:
    account = db.get_account(account_id)
    if not account:
        raise MailError("账户不存在。", code="account_not_found", status_code=404)
    try:
        folders = _probe_account(account)
    except MailError as exc:
        db.update_account(account_id, {"sync_error": exc.message})
        raise
    db.update_account(account_id, {"sync_error": None, "last_sync_at": db.now_iso()})
    db.replace_folders(account_id, folders)
    row = db.get_account(account_id)
    assert row is not None
    for item in db.list_accounts():
        if item["id"] == account_id:
            row["inbox_unread"] = item["inbox_unread"]
            row["total_unread"] = item["total_unread"]
            break
    return {"ok": True, "folders": len(folders), "account": serialize_account(row)}


# ---------------------------------------------------------------------------
# Folders and synchronisation
# ---------------------------------------------------------------------------


def list_folders(account_id: str, refresh: bool = False) -> list[dict[str, Any]]:
    account = db.get_account(account_id)
    if not account:
        raise MailError("账户不存在。", code="account_not_found", status_code=404)
    if refresh or not db.list_folders(account_id):
        try:
            folders = imap.list_folders(account)
            db.replace_folders(account_id, folders)
        except MailError as exc:
            db.update_account(account_id, {"sync_error": exc.message})
            raise
    return [serialize_folder(row) for row in db.list_folders(account_id)]


def sync_folder(
    account_id: str, folder: str, mode: str = "auto", limit: int | None = None
) -> dict[str, Any]:
    account = db.get_account(account_id)
    if not account:
        raise MailError("账户不存在。", code="account_not_found", status_code=404)
    folder = (folder or "").strip()
    if not folder or len(folder) > 500:
        raise MailError("文件夹名称不正确。", code="folder_invalid")
    folder_row = db.get_folder(account_id, folder)
    if not folder_row:
        raise MailError(
            "找不到这个文件夹，请刷新文件夹列表。",
            code="folder_not_found",
            status_code=404,
        )
    if not folder_row.get("selectable"):
        raise MailError("这个文件夹不可同步。", code="folder_not_selectable")
    if mode not in {"auto", "initial", "new", "older"}:
        raise MailError("同步模式不正确。", code="invalid_sync_mode")
    requested_limit = limit or (
        OLDER_SYNC_LIMIT if mode == "older" else INITIAL_SYNC_LIMIT
    )
    requested_limit = max(1, min(int(requested_limit), 200))
    lock = _sync_lock(account_id, folder)
    if not lock.acquire(blocking=False):
        raise MailError(
            "这个文件夹正在同步，请稍候。",
            code="sync_in_progress",
            status_code=409,
        )
    try:
        bounds = db.get_message_bounds(account_id, folder)
        effective_mode = mode
        if mode == "auto":
            effective_mode = "new" if bounds["count"] else "initial"
        with imap.imap_session(account) as client:
            uidvalidity = imap.select_folder(client, folder, readonly=True)
            local_uidvalidity = int(folder_row.get("uidvalidity") or 0)
            if uidvalidity and local_uidvalidity and uidvalidity != local_uidvalidity:
                db.clear_folder_messages(account_id, folder)
                db.set_folder_uidvalidity(account_id, folder, uidvalidity)
                local_uidvalidity = uidvalidity
                effective_mode = "initial"
                bounds = {"count": 0, "min_uid": 0, "max_uid": 0}
            if not uidvalidity:
                uidvalidity = local_uidvalidity
            all_uids = imap.search_all_uids(client)
            if effective_mode == "older":
                if not bounds["min_uid"]:
                    effective_mode = "initial"
                else:
                    eligible = [uid for uid in all_uids if uid < bounds["min_uid"]]
                    target = eligible[-requested_limit:]
                    has_more = len(eligible) > len(target)
            if effective_mode == "initial":
                target = all_uids[-requested_limit:] if all_uids else []
                has_more = len(all_uids) > len(target)
            elif effective_mode == "new":
                latest = all_uids[-30:] if all_uids else []
                new_uids = [uid for uid in all_uids if uid > bounds["max_uid"]]
                truncated = len(new_uids) > 500
                if truncated:
                    new_uids = new_uids[-500:]
                target = sorted(set(new_uids) | set(latest))
                has_more = (
                    bool(all_uids and target and all_uids[0] < min(target)) or truncated
                )

            if not uidvalidity:
                uidvalidity = int(folder_row.get("uidvalidity") or 0)
            if target:
                parsed = imap.fetch_messages(
                    client,
                    target,
                    account_id=account_id,
                    folder=folder,
                    uidvalidity=uidvalidity,
                )
            else:
                parsed = []
            added, updated = db.upsert_messages(parsed)
            db.set_folder_uidvalidity(account_id, folder, uidvalidity)
            db.set_folder_synced(account_id, folder)
        return {
            "ok": True,
            "folder": folder,
            "mode": effective_mode,
            "added": added,
            "updated": updated,
            "fetched": len(parsed),
            "uidvalidity": uidvalidity,
            "has_more": has_more,
        }
    except MailError as exc:
        db.update_account(account_id, {"sync_error": exc.message})
        raise
    except Exception as exc:
        message = f"同步失败：{str(exc)[:300]}"
        db.update_account(account_id, {"sync_error": message})
        raise MailError(
            message,
            code="sync_failed",
            hint="请检查网络连接后重试；如果持续失败，可在账户设置中测试连接。",
            status_code=502,
        ) from exc
    finally:
        lock.release()


def list_messages(
    account_id: str,
    folder: str,
    *,
    query: str = "",
    message_filter: str = "all",
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    account = db.get_account(account_id)
    if not account:
        raise MailError("账户不存在。", code="account_not_found", status_code=404)
    folder = (folder or "INBOX").strip()
    if message_filter not in {"all", "unread", "flagged", "attachments"}:
        message_filter = "all"
    rows, total = db.list_messages(
        account_id=account_id,
        folder=folder,
        query=query,
        message_filter=message_filter,
        limit=limit,
        offset=offset,
    )
    return {
        "messages": [serialize_summary(row) for row in rows],
        "total": total,
        "offset": offset,
        "limit": limit,
        "has_more": offset + len(rows) < total,
    }


def list_unified_inbox(
    *,
    query: str = "",
    message_filter: str = "all",
    limit: int = 60,
    offset: int = 0,
) -> dict[str, Any]:
    """Merged INBOX view across all local accounts, sorted by message date."""
    if message_filter not in {"all", "unread", "flagged", "attachments"}:
        message_filter = "all"
    rows, total = db.list_messages(
        account_id=None,
        folder="INBOX",
        query=query,
        message_filter=message_filter,
        limit=limit,
        offset=offset,
    )
    return {
        "messages": [serialize_summary(row) for row in rows],
        "total": total,
        "offset": offset,
        "limit": limit,
        "has_more": offset + len(rows) < total,
        "unified": True,
    }


# ---------------------------------------------------------------------------
# Reading, flags, attachments
# ---------------------------------------------------------------------------


def _cache_raw(account_id: str, message_id: str, raw: bytes) -> str | None:
    safe_id = SAFE_ID_RE.sub("", account_id)
    if not safe_id:
        return None
    directory = RAW_DIR / safe_id
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{SAFE_ID_RE.sub('', message_id)}.eml"
    temp = path.with_suffix(".eml.tmp")
    try:
        temp.write_bytes(raw)
        os.replace(temp, path)
        return str(path)
    except OSError:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def _mark_seen(
    account: dict[str, Any], row: dict[str, Any], flags: list[str] | None = None
) -> tuple[list[str], str | None]:
    flags = list(flags or _addresses_json(row.get("flags_json")))
    if any(flag.lower() == "\\seen" for flag in flags):
        db.update_message_flags(row["id"], flags)
        return flags, None
    try:
        with imap.imap_session(account) as client:
            uidvalidity = imap.select_folder(client, row["folder"], readonly=False)
            if (
                uidvalidity
                and int(row["uidvalidity"])
                and uidvalidity != int(row["uidvalidity"])
            ):
                raise MailError(
                    "邮件所在的文件夹已被服务器重建，请刷新后重试。",
                    code="folder_rebuilt",
                    status_code=409,
                )
            imap.add_flags(client, int(row["uid"]), ["\\Seen"])
        flags = [flag for flag in flags if flag.lower() != "\\seen"] + ["\\Seen"]
        db.update_message_flags(row["id"], flags)
        return flags, None
    except MailError as exc:
        return flags, exc.message


def open_message(message_id: str, *, mark_read: bool = True) -> dict[str, Any]:
    row = db.get_message(message_id)
    if not row:
        raise MailError("找不到这封邮件。", code="message_not_found", status_code=404)
    account = db.get_account(row["account_id"])
    if not account:
        raise MailError(
            "邮件所属账户已被删除。", code="account_not_found", status_code=404
        )

    if row.get("body_cached"):
        warning = None
        if mark_read and not row.get("is_seen"):
            flags, warning = _mark_seen(account, row)
            fresh = db.get_message(message_id)
            if fresh:
                row = fresh
        detail = serialize_detail(row)
        if warning:
            detail["flag_warning"] = warning
        return detail

    with imap.imap_session(account) as client:
        uidvalidity = imap.select_folder(client, row["folder"], readonly=not mark_read)
        if (
            uidvalidity
            and int(row["uidvalidity"])
            and uidvalidity != int(row["uidvalidity"])
        ):
            raise MailError(
                "邮件所在的文件夹已被服务器重建，请刷新后重试。",
                code="folder_rebuilt",
                hint="点击刷新重新同步该文件夹。",
                status_code=409,
            )
        raw, server_flags = imap.get_raw_message(client, int(row["uid"]))
        flag_warning = None
        flags = list(server_flags)
        if mark_read and not any(flag.lower() == "\\seen" for flag in flags):
            try:
                imap.add_flags(client, int(row["uid"]), ["\\Seen"])
                flags = [flag for flag in flags if flag.lower() != "\\seen"] + [
                    "\\Seen"
                ]
            except MailError as exc:
                flag_warning = exc.message
    raw_path = _cache_raw(account["id"], message_id, raw)
    try:
        parsed = parse_raw_message(raw)
    except ValueError as exc:
        if raw_path:
            db.save_raw_path(message_id, raw_path)
        raise MailError(
            str(exc),
            code="message_too_large",
            hint="你仍可以在阅读窗格右上角下载原始 .eml 文件。",
            status_code=413,
        ) from exc
    db.save_message_body(
        message_id,
        body_html=parsed.body_html,
        body_text=parsed.body_text,
        attachments=parsed.attachments,
        snippet=parsed.snippet,
        has_attachments=parsed.has_attachments,
        raw_path=raw_path,
    )
    db.update_message_flags(message_id, flags)
    fresh = db.get_message(message_id)
    assert fresh is not None
    detail = serialize_detail(fresh)
    if flag_warning:
        detail["flag_warning"] = flag_warning
    return detail


def set_message_flags(
    message_id: str,
    *,
    seen: bool | None = None,
    flagged: bool | None = None,
) -> dict[str, Any]:
    row = db.get_message(message_id)
    if not row:
        raise MailError("找不到这封邮件。", code="message_not_found", status_code=404)
    account = db.get_account(row["account_id"])
    if not account:
        raise MailError(
            "邮件所属账户已被删除。", code="account_not_found", status_code=404
        )
    if seen is None and flagged is None:
        raise MailError("没有指定要更新的邮件状态。", code="no_flag_changes")
    flags = _addresses_json(row.get("flags_json"))
    with imap.imap_session(account) as client:
        uidvalidity = imap.select_folder(client, row["folder"], readonly=False)
        if (
            uidvalidity
            and int(row["uidvalidity"])
            and uidvalidity != int(row["uidvalidity"])
        ):
            raise MailError(
                "邮件所在的文件夹已被服务器重建，请刷新后重试。",
                code="folder_rebuilt",
                status_code=409,
            )
        if seen is not None:
            has_seen = any(flag.lower() == "\\seen" for flag in flags)
            if seen and not has_seen:
                imap.add_flags(client, int(row["uid"]), ["\\Seen"])
            elif not seen and has_seen:
                imap.remove_flags(client, int(row["uid"]), ["\\Seen"])
            flags = [flag for flag in flags if flag.lower() != "\\seen"]
            if seen:
                flags.append("\\Seen")
        if flagged is not None:
            has_flag = any(flag.lower() == "\\flagged" for flag in flags)
            if flagged and not has_flag:
                imap.add_flags(client, int(row["uid"]), ["\\Flagged"])
            elif not flagged and has_flag:
                imap.remove_flags(client, int(row["uid"]), ["\\Flagged"])
            flags = [flag for flag in flags if flag.lower() != "\\flagged"]
            if flagged:
                flags.append("\\Flagged")
    updated = db.update_message_flags(message_id, flags)
    assert updated is not None
    return serialize_summary(updated)


def _ensure_raw_bytes(row: dict[str, Any], account: dict[str, Any]) -> bytes:
    raw_path = row.get("raw_path")
    if raw_path:
        path = Path(raw_path)
        if path.exists() and path.is_file():
            try:
                return path.read_bytes()
            except OSError:
                pass
    with imap.imap_session(account) as client:
        uidvalidity = imap.select_folder(client, row["folder"], readonly=True)
        if (
            uidvalidity
            and int(row["uidvalidity"])
            and uidvalidity != int(row["uidvalidity"])
        ):
            raise MailError(
                "邮件所在的文件夹已被服务器重建，请刷新后重试。",
                code="folder_rebuilt",
                status_code=409,
            )
        raw, _flags = imap.get_raw_message(client, int(row["uid"]))
    cached = _cache_raw(account["id"], row["id"], raw)
    if cached:
        db.save_raw_path(row["id"], cached)
    return raw


def get_attachment(message_id: str, index: int) -> tuple[dict[str, Any], bytes]:
    row = db.get_message(message_id)
    if not row:
        raise MailError("找不到这封邮件。", code="message_not_found", status_code=404)
    account = db.get_account(row["account_id"])
    if not account:
        raise MailError(
            "邮件所属账户已被删除。", code="account_not_found", status_code=404
        )
    raw = _ensure_raw_bytes(row, account)
    try:
        meta, data = attachment_from_raw(raw, index)
    except IndexError as exc:
        raise MailError(
            "附件不存在。", code="attachment_not_found", status_code=404
        ) from exc
    except Exception as exc:
        raise MailError(
            "无法解析附件内容。", code="attachment_parse_failed", status_code=500
        ) from exc
    return meta, data


def get_raw(message_id: str) -> tuple[bytes, str]:
    row = db.get_message(message_id)
    if not row:
        raise MailError("找不到这封邮件。", code="message_not_found", status_code=404)
    account = db.get_account(row["account_id"])
    if not account:
        raise MailError(
            "邮件所属账户已被删除。", code="account_not_found", status_code=404
        )
    raw = _ensure_raw_bytes(row, account)
    subject = (
        re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", row.get("subject") or "mail")[:80]
        or "mail"
    )
    return raw, f"{subject}.eml"


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------


def send_email(
    account_id: str,
    *,
    to: str,
    cc: str,
    bcc: str,
    subject: str,
    text: str,
    attachments: list[tuple[str, str, bytes]],
    reply_to_message_id: str | None = None,
) -> dict[str, Any]:
    account = db.get_account(account_id)
    if not account:
        raise MailError("账户不存在。", code="account_not_found", status_code=404)
    if len(text) > 2 * 1024 * 1024:
        raise MailError("邮件正文过长（最多 2 MB）。", code="body_too_large")
    result = smtp.prepare_and_send(
        account,
        to_value=to,
        cc_value=cc,
        bcc_value=bcc,
        subject=subject,
        text=text,
        attachments=attachments,
        reply_to_message_id=reply_to_message_id,
    )
    warning = None
    if account.get("save_sent"):
        try:
            with imap.imap_session(account) as client:
                sent_folder = imap.find_sent_folder(client)
                if sent_folder:
                    imap.append_to_folder(
                        client, sent_folder, result["raw"], ["\\Seen"]
                    )
                else:
                    warning = "邮件已发送，但没有找到「已发送」文件夹，未能保存副本。"
        except MailError as exc:
            warning = f"邮件已发送，但保存副本失败：{exc.message}"
    return {
        "ok": True,
        "message_id": result.get("message_id"),
        "recipients": result.get("recipients", []),
        "warning": warning,
    }


def health() -> dict[str, Any]:
    return {
        "ok": True,
        "version": __version__,
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "accounts": len(db.list_accounts()),
    }
