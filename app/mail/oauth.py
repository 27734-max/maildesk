from __future__ import annotations

import base64
import binascii
import json
import re
import threading
import time
from typing import Any
from urllib.parse import urlencode

import httpx

from app import db
from app.config import APP_VERSION, GOOGLE_REDIRECT_URI, MICROSOFT_REDIRECT_URI
from app.mail.errors import MailError
from app.security import EncryptionError, decrypt_json, encrypt_json

GOOGLE_SCOPES = "openid email profile https://mail.google.com/"
MICROSOFT_SCOPES = (
    "openid profile email offline_access "
    "https://outlook.office.com/IMAP.AccessAsUser.All "
    "https://outlook.office.com/SMTP.Send"
)
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
MICROSOFT_AUTH_BASE = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize"
MICROSOFT_TOKEN_BASE = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
MICROSOFT_USERINFO_URL = "https://graph.microsoft.com/oidc/userinfo"

_REFRESH_LOCKS: dict[str, threading.Lock] = {}
_REFRESH_LOCKS_GUARD = threading.Lock()


def _provider_lock(account_id: str) -> threading.Lock:
    with _REFRESH_LOCKS_GUARD:
        lock = _REFRESH_LOCKS.get(account_id)
        if lock is None:
            lock = threading.Lock()
            _REFRESH_LOCKS[account_id] = lock
        return lock


def normalize_tenant(tenant: str | None) -> str:
    tenant = (tenant or "common").strip()
    if not re.fullmatch(r"[A-Za-z0-9.-]{1,120}", tenant):
        raise MailError("Microsoft 租户标识格式不正确。", code="invalid_tenant")
    return tenant


def redirect_uri(provider: str) -> str:
    if provider == "google":
        return GOOGLE_REDIRECT_URI
    if provider == "microsoft":
        return MICROSOFT_REDIRECT_URI
    raise MailError("不支持的 OAuth 服务。", code="unsupported_oauth_provider")


def build_authorization_url(
    provider: str,
    *,
    client_id: str,
    redirect: str,
    state: str,
    code_challenge: str,
    tenant: str = "common",
) -> str:
    if provider == "google":
        params = {
            "client_id": client_id,
            "redirect_uri": redirect,
            "response_type": "code",
            "scope": GOOGLE_SCOPES,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
        }
        return GOOGLE_AUTH_URL + "?" + urlencode(params)
    if provider == "microsoft":
        params = {
            "client_id": client_id,
            "redirect_uri": redirect,
            "response_type": "code",
            "response_mode": "query",
            "scope": MICROSOFT_SCOPES,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        return (
            MICROSOFT_AUTH_BASE.format(tenant=normalize_tenant(tenant))
            + "?"
            + urlencode(params)
        )
    raise MailError("不支持的 OAuth 服务。", code="unsupported_oauth_provider")


def _token_error(provider: str, status_code: int, payload: dict[str, Any]) -> MailError:
    error = str(payload.get("error") or "")
    description = str(
        payload.get("error_description") or payload.get("error_uri") or ""
    )
    combined = f"{error} {description}".lower()
    if "invalid_grant" in combined:
        hint = "授权已失效或已被撤销。请重新点击「开始授权」连接邮箱。"
    elif "redirect_uri" in combined:
        hint = (
            "回调地址与应用注册中的重定向 URI 不一致。"
            f"请把 {redirect_uri(provider)} 添加到 OAuth 应用的重定向 URI 中。"
        )
    elif "invalid_client" in combined:
        hint = "OAuth 客户端 ID 或密钥不正确，请检查后重试。"
    elif "scope" in combined or "consent" in combined:
        hint = "OAuth 应用未被授予邮件权限，请确认已添加对应 API 权限，并在授权时同意。"
    else:
        hint = "请检查 OAuth 客户端配置和网络后重试。"
    return MailError(
        f"{'Google' if provider == 'google' else 'Microsoft'} 授权失败：{description[:400] or error or '未知错误'}",
        code="oauth_token_error",
        hint=hint,
        status_code=400,
        details={"oauth_error": error, "http_status": status_code},
    )


def _post_token(url: str, data: dict[str, str], provider: str) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            response = client.post(
                url,
                data=data,
                headers={
                    "Accept": "application/json",
                    "User-Agent": f"MailDesk/{APP_VERSION}",
                },
            )
    except httpx.HTTPError as exc:
        raise MailError(
            "无法连接 OAuth 授权服务器。",
            code="oauth_network_error",
            hint="请检查网络或代理设置后重试。",
            status_code=502,
        ) from exc
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if response.status_code >= 400:
        raise _token_error(
            provider, response.status_code, payload if isinstance(payload, dict) else {}
        )
    if not isinstance(payload, dict):
        raise MailError(
            "OAuth 服务返回了无法识别的结果。",
            code="oauth_bad_response",
            status_code=502,
        )
    return payload


def _decode_jwt_payload(token: str | None) -> dict[str, Any]:
    """Decode claims from an OIDC id_token received directly from the token endpoint.

    Signature verification is intentionally omitted ONLY because this helper is
    used exclusively on tokens just returned over HTTPS from Google/Microsoft's
    official token endpoint during code exchange (OIDC Core §3.1.3.7). Never
    call this on untrusted or externally supplied JWTs.
    """
    if not token:
        return {}
    try:
        parts = token.split(".")
        if len(parts) < 2:
            return {}
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        raw = base64.urlsafe_b64decode(payload.encode("ascii"))
        value = json.loads(raw.decode("utf-8"))
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError, UnicodeError, binascii.Error):
        return {}


def _fetch_identity(
    provider: str, access_token: str, id_token: str | None
) -> tuple[str, str]:
    claims = _decode_jwt_payload(id_token)
    email = str(claims.get("email") or claims.get("preferred_username") or "").strip()
    name = str(claims.get("name") or "").strip()
    if not email:
        url = GOOGLE_USERINFO_URL if provider == "google" else MICROSOFT_USERINFO_URL
        try:
            with httpx.Client(timeout=20) as client:
                response = client.get(
                    url,
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "Accept": "application/json",
                        "User-Agent": f"MailDesk/{APP_VERSION}",
                    },
                )
                payload = response.json() if response.status_code < 400 else {}
        except (httpx.HTTPError, ValueError):
            payload = {}
        if isinstance(payload, dict):
            email = str(
                payload.get("email") or payload.get("preferred_username") or ""
            ).strip()
            name = name or str(payload.get("name") or "").strip()
    if not email or "@" not in email:
        raise MailError(
            "授权成功，但未能获取邮箱地址。",
            code="oauth_email_missing",
            hint="请确认授权时同意了 email / profile 权限后重试。若持续失败，请改用应用专用密码登录。",
        )
    return email, name or email.split("@")[0]


def exchange_code(
    provider: str,
    *,
    code: str,
    client_id: str,
    client_secret: str | None,
    redirect: str,
    code_verifier: str,
    tenant: str = "common",
) -> dict[str, Any]:
    if provider == "google":
        data = {
            "code": code,
            "client_id": client_id,
            "redirect_uri": redirect,
            "grant_type": "authorization_code",
            "code_verifier": code_verifier,
        }
        if client_secret:
            data["client_secret"] = client_secret
        payload = _post_token(GOOGLE_TOKEN_URL, data, provider)
    elif provider == "microsoft":
        data = {
            "code": code,
            "client_id": client_id,
            "redirect_uri": redirect,
            "grant_type": "authorization_code",
            "code_verifier": code_verifier,
            "scope": MICROSOFT_SCOPES,
        }
        if client_secret:
            data["client_secret"] = client_secret
        payload = _post_token(
            MICROSOFT_TOKEN_BASE.format(tenant=normalize_tenant(tenant)), data, provider
        )
    else:
        raise MailError("不支持的 OAuth 服务。", code="unsupported_oauth_provider")

    access_token = str(payload.get("access_token") or "")
    refresh_token = str(payload.get("refresh_token") or "")
    if not access_token:
        raise MailError(
            "OAuth 授权服务器没有返回访问令牌。",
            code="oauth_bad_response",
            status_code=502,
        )
    if not refresh_token:
        raise MailError(
            "OAuth 授权没有返回刷新令牌，无法保持长期登录。",
            code="oauth_no_refresh_token",
            hint="请移除该应用之前的授权后重新连接，或在授权页面确认同意离线访问。",
        )
    email, name = _fetch_identity(provider, access_token, payload.get("id_token"))
    expires_in = int(payload.get("expires_in") or 3600)
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_at": int(time.time()) + max(60, expires_in - 60),
        "scope": payload.get("scope")
        or (GOOGLE_SCOPES if provider == "google" else MICROSOFT_SCOPES),
        "token_type": payload.get("token_type") or "Bearer",
        "client_id": client_id,
        "client_secret": client_secret or "",
        "tenant": normalize_tenant(tenant) if provider == "microsoft" else "",
        "email": email,
        "name": name,
        "provider": provider,
    }


def refresh_access_token(auth: dict[str, Any]) -> dict[str, Any]:
    provider = auth.get("provider")
    refresh_token = auth.get("refresh_token")
    client_id = auth.get("client_id")
    if not provider or not refresh_token or not client_id:
        raise MailError(
            "OAuth 授权信息不完整，请重新连接邮箱。",
            code="oauth_credentials_missing",
            hint="在账户菜单中删除该账户后，重新使用 OAuth 连接。",
            status_code=401,
        )
    if provider == "google":
        data = {
            "client_id": client_id,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
        if auth.get("client_secret"):
            data["client_secret"] = auth["client_secret"]
        payload = _post_token(GOOGLE_TOKEN_URL, data, provider)
    elif provider == "microsoft":
        data = {
            "client_id": client_id,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "scope": MICROSOFT_SCOPES,
        }
        if auth.get("client_secret"):
            data["client_secret"] = auth["client_secret"]
        payload = _post_token(
            MICROSOFT_TOKEN_BASE.format(tenant=normalize_tenant(auth.get("tenant"))),
            data,
            provider,
        )
    else:
        raise MailError("不支持的 OAuth 服务。", code="unsupported_oauth_provider")
    access_token = str(payload.get("access_token") or "")
    if not access_token:
        raise MailError(
            "OAuth 服务没有返回新的访问令牌。",
            code="oauth_bad_response",
            status_code=502,
        )
    auth["access_token"] = access_token
    if payload.get("refresh_token"):
        auth["refresh_token"] = str(payload["refresh_token"])
    auth["expires_at"] = int(time.time()) + max(
        60, int(payload.get("expires_in") or 3600) - 60
    )
    if payload.get("scope"):
        auth["scope"] = payload["scope"]
    return auth


def ensure_access_token(
    account: dict[str, Any], auth: dict[str, Any] | None = None
) -> str:
    if account.get("auth_type") != "oauth":
        raise MailError("此账户未使用 OAuth 授权。", code="not_oauth_account")
    if auth is None:
        try:
            auth = decrypt_json(account["secret_enc"])
        except EncryptionError as exc:
            raise MailError(str(exc), code="credential_error", status_code=500) from exc
    expires_at = int(auth.get("expires_at") or 0)
    token = str(auth.get("access_token") or "")
    if token and expires_at > int(time.time()) + 90:
        return token
    with _provider_lock(account["id"]):
        # The account may have been refreshed while we waited for the lock.
        fresh = db.get_account(account["id"])
        if fresh and fresh.get("secret_enc") != account.get("secret_enc"):
            try:
                latest = decrypt_json(fresh["secret_enc"])
            except EncryptionError:
                latest = auth
            if int(latest.get("expires_at") or 0) > int(
                time.time()
            ) + 90 and latest.get("access_token"):
                account["secret_enc"] = fresh["secret_enc"]
                auth.clear()
                auth.update(latest)
                return str(latest["access_token"])
        try:
            refreshed = refresh_access_token(auth)
        except MailError as exc:
            oauth_error = str(exc.details.get("oauth_error") or "")
            if exc.code == "oauth_token_error" and (
                "invalid_grant" in str(exc).lower() or oauth_error == "invalid_grant"
            ):
                raise MailError(
                    "邮箱授权已过期，请重新连接该账户。",
                    code="oauth_expired",
                    hint="在账户菜单中重新连接同一邮箱，或删除后重新添加。",
                    status_code=401,
                ) from exc
            raise
        secret = encrypt_json(refreshed)
        db.update_account(account["id"], {"secret_enc": secret, "sync_error": None})
        account["secret_enc"] = secret
        return str(refreshed["access_token"])
