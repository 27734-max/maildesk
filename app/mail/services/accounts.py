from __future__ import annotations

import re
import shutil
import sys
from datetime import UTC, datetime
from typing import Any

from app import __version__, db
from app.config import (
    ACCOUNT_COLORS,
    DATA_DIR,
    DESKTOP_MODE,
    GOOGLE_REDIRECT_URI,
    MICROSOFT_REDIRECT_URI,
    RAW_DIR,
)
from app.mail import imap, smtp
from app.mail.errors import MailError
from app.mail.providers import get_provider, public_providers
from app.mail.services.common import (
    COLOR_RE,
    EMAIL_RE,
    HOST_RE,
    SAFE_ID_RE,
    _with_unread,
    serialize_account,
)
from app.security import EncryptionError, decrypt_text, encrypt_json, encrypt_text


def _oauth_public_config() -> dict[str, Any]:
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
    if (
        not client_secret
        and not (existing and existing.get("client_secret_enc"))
        and provider == "google"
    ):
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
    return ACCOUNT_COLORS[db.count_accounts() % len(ACCOUNT_COLORS)]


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
        raw_imap_security = payload.get("imap_security")
        if raw_imap_security is not None and str(raw_imap_security).strip() != "":
            imap_security = str(raw_imap_security).strip().lower()
            if imap_security not in {"ssl", "starttls", "none"}:
                raise MailError("IMAP 加密方式不正确。", code="invalid_imap_security")
            imap_ssl = imap_security == "ssl"
        else:
            imap_ssl = bool(payload.get("imap_ssl", True))
            imap_security = "ssl" if imap_ssl else "none"
        return {
            "imap_host": _validate_host(payload.get("imap_host"), "IMAP"),
            "imap_port": _validate_port(payload.get("imap_port", 993), "IMAP"),
            "imap_ssl": imap_ssl,
            "imap_security": imap_security,
            "smtp_host": _validate_host(payload.get("smtp_host"), "SMTP"),
            "smtp_port": _validate_port(payload.get("smtp_port", 465), "SMTP"),
            "smtp_security": smtp_security,
        }
    imap_ssl = bool(preset["imap_ssl"])
    return {
        "imap_host": preset["imap_host"],
        "imap_port": preset["imap_port"],
        "imap_ssl": imap_ssl,
        "imap_security": "ssl" if imap_ssl else "none",
        "smtp_host": preset["smtp_host"],
        "smtp_port": preset["smtp_port"],
        "smtp_security": preset["smtp_security"],
    }


def _probe_account(account: dict[str, Any]) -> list[dict[str, Any]]:
    folders = imap.list_folders(account)
    smtp.test_smtp(account)
    return folders


def _invoke_probe(account: dict[str, Any]) -> list[dict[str, Any]]:
    # Honor monkeypatching on the compatibility facade `app.mail.service._probe_account`.
    facade = sys.modules.get("app.mail.service")
    probe_fn = getattr(facade, "_probe_account", _probe_account)
    return probe_fn(account)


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
    folders = _invoke_probe(probe)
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
        "imap_security": "ssl" if provider["imap_ssl"] else "none",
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
        folders = _invoke_probe(candidate)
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
        imap.evict_account_connections(existing["id"])
        db.replace_folders(existing["id"], folders)
        row = db.get_account(existing["id"])
        assert row is not None
        return serialize_account(_with_unread(row))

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
    folders = _invoke_probe(probe)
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
        "imap_security",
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
    candidate = dict(account)
    if new_password:
        if account["auth_type"] != "password":
            raise MailError("OAuth 账户不能设置密码。", code="not_password_account")
        password = str(new_password).strip()
        if not password:
            raise MailError("新授权码不能为空。", code="password_missing")
        candidate["secret_enc"] = encrypt_json({"password": password})
        fields["secret_enc"] = candidate["secret_enc"]

    connection_changed = False
    if account["provider"] == "custom":
        conn_updates: dict[str, Any] = {}
        if "imap_host" in payload:
            conn_updates["imap_host"] = _validate_host(
                str(payload.get("imap_host") or ""), "IMAP"
            )
        if "smtp_host" in payload:
            conn_updates["smtp_host"] = _validate_host(
                str(payload.get("smtp_host") or ""), "SMTP"
            )
        if "imap_port" in payload:
            conn_updates["imap_port"] = _validate_port(payload.get("imap_port"), "IMAP")
        if "smtp_port" in payload:
            conn_updates["smtp_port"] = _validate_port(payload.get("smtp_port"), "SMTP")
        if "imap_security" in payload and payload.get("imap_security") is not None:
            imap_security = str(payload.get("imap_security") or "").strip().lower()
            if imap_security not in {"ssl", "starttls", "none"}:
                raise MailError("IMAP 加密方式不正确。", code="invalid_imap_security")
            conn_updates["imap_security"] = imap_security
            conn_updates["imap_ssl"] = imap_security == "ssl"
        elif "imap_ssl" in payload:
            imap_ssl_flag = bool(payload.get("imap_ssl"))
            conn_updates["imap_ssl"] = imap_ssl_flag
            conn_updates["imap_security"] = "ssl" if imap_ssl_flag else "none"
        if "smtp_security" in payload:
            security = str(payload.get("smtp_security") or "").lower()
            if security not in {"ssl", "starttls", "none"}:
                raise MailError("SMTP 加密方式不正确。", code="invalid_smtp_security")
            conn_updates["smtp_security"] = security
        if "username" in payload:
            username = str(payload.get("username") or "").strip()
            if not username:
                raise MailError("用户名不能为空。", code="invalid_username")
            conn_updates["username"] = username[:320]

        current_conn = {
            "imap_host": account.get("imap_host"),
            "imap_port": (
                int(account["imap_port"])
                if account.get("imap_port") is not None
                else None
            ),
            "imap_ssl": bool(account.get("imap_ssl", True)),
            "imap_security": imap.effective_imap_security(account),
            "smtp_host": account.get("smtp_host"),
            "smtp_port": (
                int(account["smtp_port"])
                if account.get("smtp_port") is not None
                else None
            ),
            "smtp_security": str(account.get("smtp_security") or "ssl").lower(),
            "username": account.get("username") or account["email"],
        }
        for key, value in conn_updates.items():
            if value != current_conn.get(key):
                fields[key] = value
                connection_changed = True
        candidate.update(fields)

    requires_probe = bool(new_password) or connection_changed
    if requires_probe:
        _invoke_probe(candidate)
    updated = db.update_account(account_id, fields)
    if not updated:
        raise MailError("账户不存在。", code="account_not_found", status_code=404)
    if requires_probe:
        imap.evict_account_connections(account_id)
    row = db.get_account(account_id)
    assert row is not None
    return serialize_account(_with_unread(row))


def delete_account(account_id: str) -> None:
    account = db.get_account(account_id)
    if not account:
        raise MailError("账户不存在。", code="account_not_found", status_code=404)
    imap.evict_account_connections(account_id)
    safe_id = SAFE_ID_RE.sub("", account_id)
    if safe_id:
        raw_dir = (RAW_DIR / safe_id).resolve()
        if raw_dir.is_relative_to(RAW_DIR.resolve()) and raw_dir.exists():
            shutil.rmtree(raw_dir, ignore_errors=True)
    db.delete_account(account_id)


def test_account(account_id: str) -> dict[str, Any]:
    account = db.get_account(account_id)
    if not account:
        raise MailError("账户不存在。", code="account_not_found", status_code=404)
    try:
        folders = _invoke_probe(account)
    except MailError as exc:
        db.update_account(account_id, {"sync_error": exc.message})
        raise
    db.update_account(account_id, {"sync_error": None, "last_sync_at": db.now_iso()})
    db.replace_folders(account_id, folders)
    row = db.get_account(account_id)
    assert row is not None
    return {
        "ok": True,
        "folders": len(folders),
        "account": serialize_account(_with_unread(row)),
    }


def health() -> dict[str, Any]:
    return {
        "ok": True,
        "version": __version__,
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "accounts": len(db.list_accounts()),
    }
