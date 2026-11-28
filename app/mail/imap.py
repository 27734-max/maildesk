from __future__ import annotations

import imaplib
import socket
import ssl
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from imapclient import IMAPClient
from imapclient.exceptions import IMAPClientError, LoginError

from app import db
from app.config import APP_NAME, APP_VERSION
from app.mail import oauth
from app.mail.errors import MailError
from app.mail.parser import ParsedSummary, parse_summary
from app.mail.providers import is_netease
from app.security import EncryptionError, decrypt_json

IMAP_TIMEOUT = 30
FETCH_BATCH = 20
FETCH_ITEMS = [
    "FLAGS",
    "INTERNALDATE",
    "RFC822.SIZE",
    "BODY.PEEK[HEADER]",
    "BODY.PEEK[TEXT]<0.2500>",
    "BODYSTRUCTURE",
]

SPECIAL_FLAGS = {
    "\\sent": "sent",
    "\\drafts": "drafts",
    "\\trash": "trash",
    "\\junk": "junk",
    "\\archive": "archive",
    "\\all": "all",
    "\\flagged": "flagged",
    "\\inbox": "inbox",
}


def _flag_text(flag: Any) -> str:
    if isinstance(flag, bytes):
        return flag.decode("ascii", "ignore")
    return str(flag)


def friendly_imap_error(exc: BaseException, context: str = "连接邮箱") -> MailError:
    text = str(exc).strip()
    lowered = text.lower()
    if isinstance(exc, MailError):
        return exc
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return MailError(
            "连接邮件服务器超时。",
            code="network_timeout",
            hint="请检查网络连接、代理或防火墙设置后重试。",
            status_code=502,
        )
    if "unsafe login" in lowered:
        return MailError(
            "网易邮箱拒绝了本次登录（Unsafe Login）。",
            code="netease_unsafe_login",
            hint="请确认已在网页版邮箱开启 IMAP/SMTP，并使用客户端授权码；应用已自动发送 IMAP ID 标识。若仍然失败，请在网页版重新生成授权码。",
            status_code=400,
        )
    if "application-specific password required" in lowered or "app password" in lowered:
        return MailError(
            "该邮箱要求使用应用专用密码。",
            code="app_password_required",
            hint="请不要填写 Google 账号主密码，而是在 Google 账号安全设置中创建「应用专用密码」。",
            status_code=400,
        )
    if "imap access is disabled" in lowered or "imap is disabled" in lowered:
        return MailError(
            "邮箱服务器未开启 IMAP 访问。",
            code="imap_disabled",
            hint="请在邮箱网页版的设置中启用 IMAP 服务，然后重试。",
            status_code=400,
        )
    if (
        "authenticationfailed" in lowered
        or "authentication failed" in lowered
        or "invalid credentials" in lowered
        or "login failed" in lowered
        or "login fail" in lowered
        or "auth" in lowered
        and "fail" in lowered
    ):
        return MailError(
            "邮箱登录失败，授权码或密码不正确。",
            code="imap_auth_failed",
            hint="QQ / 网易邮箱需要使用网页版生成的「授权码」，不是登录密码，并请确认已开启 IMAP/SMTP 服务。Gmail 请使用应用专用密码。",
            status_code=400,
        )
    if "too many" in lowered or "rate limit" in lowered or "exceeded" in lowered:
        return MailError(
            "登录尝试过于频繁，服务器暂时限制了访问。",
            code="rate_limited",
            hint="请稍等几分钟后再试，或先在网页版邮箱确认账号状态。",
            status_code=429,
        )
    if "certificate" in lowered or "ssl" in lowered or isinstance(exc, ssl.SSLError):
        return MailError(
            "安全连接（TLS）建立失败。",
            code="tls_error",
            hint="请检查系统时间、网络代理或防火墙设置，并确认服务器地址和端口正确。",
            status_code=502,
        )
    if isinstance(exc, (OSError, ConnectionError)):
        return MailError(
            "无法连接邮件服务器。",
            code="network_error",
            hint="请检查网络连接、代理设置，以及 IMAP 服务器地址和端口是否正确。",
            status_code=502,
        )
    if "select" in lowered and (
        "nonexistent" in lowered or "not found" in lowered or "no such" in lowered
    ):
        return MailError(
            "邮箱文件夹不存在，可能已在其他客户端被移动或删除。",
            code="folder_missing",
            hint="点击刷新重新同步文件夹列表。",
            status_code=404,
        )
    return MailError(
        f"{context}失败：{text[:400] or '未知错误'}",
        code="imap_error",
        hint="请检查邮箱设置、网络连接后重试。",
        status_code=502,
    )


def _authenticate(client: IMAPClient, account: dict[str, Any]) -> None:
    try:
        auth_data = decrypt_json(account["secret_enc"])
    except EncryptionError as exc:
        raise MailError(str(exc), code="credential_error", status_code=500) from exc

    if account["auth_type"] == "oauth":
        token = oauth.ensure_access_token(account, auth_data)
        client.oauth2_login(account["username"], token, "XOAUTH2")
    else:
        password = auth_data.get("password")
        if not password:
            raise MailError(
                "邮箱凭据缺失，请重新添加账户。",
                code="credentials_missing",
                hint="删除此账户后重新连接，或更新授权码。",
                status_code=401,
            )
        client.login(account["username"], password)

    if is_netease(account["provider"]):
        try:
            client.id_(
                {
                    "name": APP_NAME,
                    "version": APP_VERSION,
                    "vendor": "MailDesk",
                    "support-email": "local-app",
                }
            )
        except Exception:
            # ID is best-effort; some servers do not advertise it.
            pass


def open_imap(account: dict[str, Any]) -> IMAPClient:
    host = account["imap_host"]
    port = int(account["imap_port"])
    use_ssl = bool(account["imap_ssl"])
    client: IMAPClient | None = None
    try:
        context = ssl.create_default_context()
        client = IMAPClient(
            host,
            port=port,
            ssl=use_ssl,
            ssl_context=context if use_ssl else None,
            timeout=IMAP_TIMEOUT,
        )
        _authenticate(client, account)
        return client
    except MailError:
        if client is not None:
            try:
                client.logout()
            except Exception:
                pass
        raise
    except (
        LoginError,
        IMAPClientError,
        imaplib.IMAP4.error,
        OSError,
        ssl.SSLError,
    ) as exc:
        if client is not None:
            try:
                client.logout()
            except Exception:
                pass
        lowered = str(exc).lower()
        if account.get("auth_type") == "oauth" and (
            "auth" in lowered or "login" in lowered or "credential" in lowered
        ):
            raise MailError(
                "邮箱服务器拒绝了当前 OAuth 授权。",
                code="imap_oauth_rejected",
                hint="请在账户设置中点击「重新授权」，或删除该账户后重新连接。",
                status_code=401,
            ) from exc
        raise friendly_imap_error(exc, "登录邮箱") from exc
    except Exception as exc:
        if client is not None:
            try:
                client.logout()
            except Exception:
                pass
        raise friendly_imap_error(exc, "登录邮箱") from exc


@contextmanager
def imap_session(account: dict[str, Any]) -> Iterator[IMAPClient]:
    client = open_imap(account)
    try:
        yield client
    except MailError:
        raise
    except (IMAPClientError, imaplib.IMAP4.error, OSError, ssl.SSLError) as exc:
        raise friendly_imap_error(exc, "读取邮箱") from exc
    finally:
        try:
            client.logout()
        except Exception:
            pass


def _special_use_from_name(name: str) -> str | None:
    compact = name.casefold().replace("_", " ").strip()
    leaf = compact.split("/")[-1].strip()
    checks = [
        (
            "sent",
            {
                "sent",
                "sent items",
                "sent mail",
                "sent messages",
                "已发送",
                "已发送邮件",
            },
        ),
        ("drafts", {"drafts", "draft", "草稿", "草稿箱"}),
        (
            "trash",
            {
                "trash",
                "deleted",
                "deleted items",
                "deleted messages",
                "已删除",
                "已删除邮件",
                "垃圾箱",
            },
        ),
        ("junk", {"junk", "spam", "junk email", "bulk mail", "垃圾邮件", "广告邮件"}),
        ("archive", {"archive", "archives", "归档", "归档邮件"}),
        ("all", {"all mail", "all", "所有邮件"}),
        ("flagged", {"starred", "flagged", "星标邮件"}),
    ]
    for special, names in checks:
        if leaf in names:
            return special
    if leaf == "inbox":
        return "inbox"
    return None


def list_remote_folders(client: IMAPClient) -> list[dict[str, Any]]:
    folders: list[dict[str, Any]] = []
    try:
        raw_folders = client.list_folders()
    except (IMAPClientError, imaplib.IMAP4.error, OSError) as exc:
        raise friendly_imap_error(exc, "读取文件夹列表") from exc
    for flags, delimiter, name in raw_folders:
        if isinstance(name, bytes):
            name = name.decode("utf-8", "replace")
        if not name:
            continue
        flag_list = sorted({_flag_text(flag) for flag in (flags or [])})
        lower_flags = {flag.lower() for flag in flag_list}
        special_use = None
        for flag in lower_flags:
            if flag in SPECIAL_FLAGS:
                special_use = SPECIAL_FLAGS[flag]
                break
        if special_use is None:
            special_use = _special_use_from_name(name)
        selectable = not any(flag.startswith("\\noselect") for flag in lower_flags)
        if isinstance(delimiter, bytes):
            delimiter = delimiter.decode("ascii", "ignore")
        folders.append(
            {
                "name": name,
                "delimiter": delimiter,
                "flags": flag_list,
                "special_use": special_use,
                "selectable": selectable,
            }
        )
    folders.sort(
        key=lambda item: (item["special_use"] is None, item["name"].casefold())
    )
    return folders


def list_folders(account: dict[str, Any]) -> list[dict[str, Any]]:
    with imap_session(account) as client:
        return list_remote_folders(client)


def select_folder(client: IMAPClient, folder: str, readonly: bool) -> int:
    try:
        response = client.select_folder(folder, readonly=readonly)
    except (IMAPClientError, imaplib.IMAP4.error, OSError) as exc:
        raise friendly_imap_error(exc, "打开文件夹") from exc
    uidvalidity = response.get(b"UIDVALIDITY") if isinstance(response, dict) else None
    if not uidvalidity:
        try:
            status = client.folder_status(folder, ["UIDVALIDITY"])
            uidvalidity = status.get(b"UIDVALIDITY") or status.get("UIDVALIDITY")
        except Exception:
            uidvalidity = 0
    try:
        return int(uidvalidity or 0)
    except (TypeError, ValueError):
        return 0


def _search_uids(client: IMAPClient, criteria: list[Any], context: str) -> list[int]:
    try:
        result = client.search(criteria)
    except (IMAPClientError, imaplib.IMAP4.error, OSError) as exc:
        raise friendly_imap_error(exc, context) from exc
    return sorted(int(uid) for uid in result)


def search_all_uids(client: IMAPClient) -> list[int]:
    """Only used for the first sync of a folder; incremental syncs use ranges."""
    return _search_uids(client, ["ALL"], "检索邮件")


def search_new_uids(client: IMAPClient, after_uid: int) -> list[int]:
    """UIDs newer than the newest cached message."""
    after_uid = max(0, int(after_uid))
    uids = _search_uids(client, ["UID", f"{after_uid + 1}:*"], "检索新邮件")
    # `n:*` may still include the highest UID when the folder ends there.
    return [uid for uid in uids if uid > after_uid]


def search_older_uids(client: IMAPClient, before_uid: int) -> list[int]:
    """UIDs older than the oldest cached message."""
    before_uid = int(before_uid)
    if before_uid <= 1:
        return []
    uids = _search_uids(client, ["UID", f"1:{before_uid - 1}"], "检索历史邮件")
    return [uid for uid in uids if uid < before_uid]


def message_count(client: IMAPClient, folder: str) -> int | None:
    """Cheap MESSAGES count for the folder, used to decide `has_more`."""
    try:
        status = client.folder_status(folder, ["MESSAGES"])
    except (IMAPClientError, imaplib.IMAP4.error, OSError):
        return None
    value = None
    if isinstance(status, dict):
        value = status.get(b"MESSAGES", status.get("MESSAGES"))
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _find_value(item: dict[Any, Any], prefix: bytes) -> Any:
    for key, value in item.items():
        if isinstance(key, bytes) and key.upper().startswith(prefix):
            return value
    return None


def _fetch_item(data: dict[int, dict[Any, Any]]) -> dict[Any, Any]:
    return next(iter(data.values())) if data else {}


def _fetch_raw(client: IMAPClient, uid: int) -> tuple[bytes, list[str]]:
    try:
        data = client.fetch([uid], ["BODY.PEEK[]", "FLAGS"])
    except (IMAPClientError, imaplib.IMAP4.error, OSError) as exc:
        raise friendly_imap_error(exc, "读取邮件") from exc
    item = data.get(uid) or _fetch_item(data)
    raw = _find_value(item, b"BODY[]")
    if not isinstance(raw, bytes):
        raw = item.get(b"RFC822")
    if not isinstance(raw, bytes):
        raise MailError(
            "这封邮件可能已在服务器上被移动或删除。",
            code="message_gone",
            hint="点击刷新同步文件夹后重试。",
            status_code=404,
        )
    flags = [_flag_text(flag) for flag in item.get(b"FLAGS", ())]
    return raw, flags


def fetch_messages(
    client: IMAPClient,
    uids: list[int],
    *,
    account_id: str,
    folder: str,
    uidvalidity: int,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for start in range(0, len(uids), FETCH_BATCH):
        batch = uids[start : start + FETCH_BATCH]
        try:
            data = client.fetch(batch, FETCH_ITEMS)
        except (IMAPClientError, imaplib.IMAP4.error, OSError) as exc:
            raise friendly_imap_error(exc, "同步邮件") from exc
        for uid, item in data.items():
            header = _find_value(item, b"BODY[HEADER")
            if not isinstance(header, bytes):
                header = b""
            partial = _find_value(item, b"BODY[TEXT")
            if not isinstance(partial, bytes):
                partial = b""
            structure = _find_value(item, b"BODYSTRUCTURE")
            flags = item.get(b"FLAGS", ())
            internal_date = item.get(b"INTERNALDATE")
            size = item.get(b"RFC822.SIZE") or 0
            try:
                summary: ParsedSummary = parse_summary(
                    header,
                    partial_body=partial,
                    flags=flags or (),
                    internal_date=internal_date,
                    size=int(size or 0),
                    bodystructure=structure,
                )
            except Exception:
                # A broken message should not abort an entire folder sync.
                continue
            local_id = db.message_local_id(account_id, folder, uidvalidity, int(uid))
            results.append(
                {
                    "id": local_id,
                    "account_id": account_id,
                    "folder": folder,
                    "uid": int(uid),
                    "uidvalidity": uidvalidity,
                    "message_id": summary.message_id,
                    "in_reply_to": summary.in_reply_to,
                    "references_header": summary.references_header,
                    "subject": summary.subject,
                    "from": summary.from_,
                    "to": summary.to,
                    "cc": summary.cc,
                    "reply_to": summary.reply_to,
                    "date_ts": summary.date_ts,
                    "internal_date_ts": summary.internal_date_ts,
                    "snippet": summary.snippet,
                    "flags": summary.flags,
                    "is_seen": summary.is_seen,
                    "is_flagged": summary.is_flagged,
                    "is_answered": summary.is_answered,
                    "size": summary.size,
                    "has_attachments": summary.has_attachments,
                }
            )
    return results


def get_raw_message(client: IMAPClient, uid: int) -> tuple[bytes, list[str]]:
    return _fetch_raw(client, uid)


def _uid_list(uids: int | Iterable[int]) -> list[int]:
    if isinstance(uids, int):
        return [uids]
    result: list[int] = []
    for uid in uids:
        result.append(int(uid))
    return result


def add_flags(client: IMAPClient, uids: int | Iterable[int], flags: list[str]) -> None:
    batch = _uid_list(uids)
    for start in range(0, len(batch), 200):
        chunk = batch[start : start + 200]
        if not chunk:
            continue
        try:
            client.add_flags(chunk, flags, silent=True)
        except (IMAPClientError, imaplib.IMAP4.error, OSError) as exc:
            raise friendly_imap_error(exc, "更新邮件状态") from exc


def remove_flags(
    client: IMAPClient, uids: int | Iterable[int], flags: list[str]
) -> None:
    batch = _uid_list(uids)
    for start in range(0, len(batch), 200):
        chunk = batch[start : start + 200]
        if not chunk:
            continue
        try:
            client.remove_flags(chunk, flags, silent=True)
        except (IMAPClientError, imaplib.IMAP4.error, OSError) as exc:
            raise friendly_imap_error(exc, "更新邮件状态") from exc


def fetch_flags(client: IMAPClient, uids: list[int]) -> dict[int, list[str]]:
    """Fetch only FLAGS for the given UIDs; much cheaper than envelopes."""
    result: dict[int, list[str]] = {}
    for start in range(0, len(uids), 200):
        batch = uids[start : start + 200]
        if not batch:
            continue
        try:
            data = client.fetch(batch, ["FLAGS"])
        except (IMAPClientError, imaplib.IMAP4.error, OSError) as exc:
            raise friendly_imap_error(exc, "刷新邮件状态") from exc
        for uid, item in data.items():
            result[int(uid)] = [
                _flag_text(flag) for flag in (item.get(b"FLAGS") or ())
            ]
    return result


def append_to_folder(
    client: IMAPClient, folder: str, raw: bytes, flags: list[str] | None = None
) -> None:
    try:
        client.append(
            folder, raw, flags=flags or ["\\Seen"], msg_time=datetime.now(UTC)
        )
    except (IMAPClientError, imaplib.IMAP4.error, OSError) as exc:
        raise friendly_imap_error(exc, "保存已发送邮件") from exc


def find_sent_folder(client: IMAPClient) -> str | None:
    try:
        import imapclient

        found = client.find_special_folder(imapclient.SENT)
        if found:
            return found
    except Exception:
        pass
    try:
        for folder in list_remote_folders(client):
            if folder.get("special_use") == "sent" and folder.get("selectable"):
                return folder["name"]
    except Exception:
        pass
    return None
