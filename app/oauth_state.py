from __future__ import annotations

import base64
import hashlib
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from app.mail.errors import MailError

PENDING_TTL_SECONDS = 15 * 60
DONE_TTL_SECONDS = 15 * 60
MAX_PENDING_REQUESTS = 32


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def make_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


@dataclass
class PendingOAuth:
    state: str
    provider: str
    client_id: str
    client_secret: str
    redirect_uri: str
    code_verifier: str
    tenant: str
    save_sent: bool
    created_at: float = field(default_factory=time.time)
    status: str = "pending"
    error: str | None = None
    hint: str | None = None
    account: dict[str, Any] | None = None
    completed_at: float | None = None


_LOCK = threading.Lock()
_PENDING: dict[str, PendingOAuth] = {}


def _cleanup() -> None:
    now = time.time()
    expired = []
    for state, item in _PENDING.items():
        age = now - item.created_at
        if (item.status in {"pending", "processing"} and age > PENDING_TTL_SECONDS) or (
            item.status not in {"pending", "processing"}
            and item.completed_at
            and now - item.completed_at > DONE_TTL_SECONDS
        ):
            expired.append(state)
    for state in expired:
        _PENDING.pop(state, None)


def create_pending(
    *,
    provider: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    code_verifier: str,
    tenant: str,
    save_sent: bool,
) -> PendingOAuth:
    state = secrets.token_urlsafe(40)
    item = PendingOAuth(
        state=state,
        provider=provider,
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        code_verifier=code_verifier,
        tenant=tenant,
        save_sent=save_sent,
    )
    with _LOCK:
        _cleanup()
        if len(_PENDING) >= MAX_PENDING_REQUESTS:
            # Completed results can be discarded before live authorization flows.
            completed = [key for key, value in _PENDING.items() if value.completed_at]
            if completed:
                _PENDING.pop(min(completed, key=lambda key: _PENDING[key].completed_at or 0))
            else:
                raise MailError(
                    "待处理的授权请求过多，请稍后重试。",
                    code="oauth_capacity_exceeded",
                    status_code=429,
                )
        _PENDING[state] = item
    return item


def get_pending(state: str) -> PendingOAuth | None:
    with _LOCK:
        _cleanup()
        return _PENDING.get(state)


def claim_pending(state: str) -> bool:
    """Atomically take ownership of a pending request.

    Only one callback request may exchange the authorization code; a second
    concurrent request (page reload, browser retry) would consume an already
    used code and could overwrite a successful result with an error.
    """
    with _LOCK:
        _cleanup()
        item = _PENDING.get(state)
        if item is None or item.status != "pending":
            return False
        item.status = "processing"
        return True


def complete_pending(
    state: str,
    *,
    account: dict[str, Any] | None = None,
    error: str | None = None,
    hint: str | None = None,
) -> None:
    with _LOCK:
        item = _PENDING.get(state)
        if not item or item.status not in {"pending", "processing"}:
            return
        item.client_secret = ""
        item.code_verifier = ""
        item.status = "success" if error is None else "error"
        item.account = account
        item.error = error
        item.hint = hint
        item.completed_at = time.time()


def pending_public(item: PendingOAuth | None) -> dict[str, Any]:
    if item is None:
        return {
            "status": "unknown",
            "error": "授权请求不存在或已过期，请重新发起授权。",
        }
    result: dict[str, Any] = {
        "status": item.status,
        "provider": item.provider,
    }
    if item.status == "success":
        result["account"] = item.account
    elif item.status == "error":
        result["error"] = item.error or "授权失败。"
        result["hint"] = item.hint
    return result
