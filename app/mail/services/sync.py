from __future__ import annotations

import threading
from typing import Any

from app import db
from app.config import INITIAL_SYNC_LIMIT, OLDER_SYNC_LIMIT
from app.mail import imap
from app.mail.errors import MailError
from app.mail.services.common import (
    _remove_message_cache_files,
    serialize_folder,
    serialize_summary,
)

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


def _reconcile_expunged(
    client: Any,
    account_id: str,
    folder: str,
    *,
    known_server_uids: list[int] | None = None,
) -> int:
    """Remove locally cached messages that were expunged on the server.

    Only compares UIDs inside the already-synced [min_uid, max_uid] interval so
    unsynced historical mail is never touched.
    """
    bounds = db.get_message_bounds(account_id, folder)
    if (
        bounds["count"] <= 0
        or bounds["min_uid"] <= 0
        or bounds["max_uid"] < bounds["min_uid"]
    ):
        return 0
    min_uid = bounds["min_uid"]
    max_uid = bounds["max_uid"]
    if known_server_uids is not None:
        server_uids = {
            int(uid) for uid in known_server_uids if min_uid <= int(uid) <= max_uid
        }
    else:
        try:
            server_uids = set(imap.search_uid_range(client, min_uid, max_uid))
        except (MailError, AttributeError):
            return 0
    local_uids = db.list_uids_in_range(account_id, folder, min_uid, max_uid)
    expunged = [uid for uid in local_uids if uid not in server_uids]
    if not expunged:
        return 0
    deleted_rows = db.delete_messages_by_uid(account_id, folder, expunged)
    _remove_message_cache_files(account_id, deleted_rows)
    return len(deleted_rows)


def _refresh_recent_flags(
    client: Any, account_id: str, folder: str, limit: int = 200
) -> int:
    """Pull FLAGS for recent cached messages plus unread/flagged ones so state stays fresh."""
    uids = db.flag_refresh_uids(
        account_id, folder, recent_limit=limit, active_limit=limit
    )
    if not uids:
        return 0
    try:
        flags = imap.fetch_flags(client, uids)
    except MailError:
        return 0
    return db.update_flags_by_uid(account_id, folder, flags)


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
    if not folder_row and folder.upper() == "INBOX":
        inbox_row = db.find_inbox_folder(account_id)
        if inbox_row:
            folder_row = inbox_row
            folder = inbox_row["name"]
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
        folder_rebuilt = False
        if mode == "auto":
            effective_mode = "new" if bounds["count"] else "initial"
        with imap.imap_session(account) as client:
            uidvalidity = imap.select_folder(client, folder, readonly=True)
            local_uidvalidity = int(folder_row.get("uidvalidity") or 0)
            if uidvalidity and local_uidvalidity and uidvalidity != local_uidvalidity:
                # Defer clearing the cache until the replacement page has been
                # fetched; a network failure must not wipe offline mail.
                folder_rebuilt = True
                db.set_folder_uidvalidity(account_id, folder, uidvalidity)
                local_uidvalidity = uidvalidity
                effective_mode = "initial"
                bounds = {"count": 0, "min_uid": 0, "max_uid": 0}
            if not uidvalidity:
                uidvalidity = local_uidvalidity

            target: list[int] = []
            all_uids: list[int] | None = None
            more_new = False
            if (
                effective_mode == "initial"
                or (effective_mode == "older" and not bounds["min_uid"])
                or (effective_mode == "new" and not bounds["max_uid"])
            ):
                effective_mode = "initial"
                all_uids = imap.search_all_uids(client)
                target = all_uids[-requested_limit:] if all_uids else []
            elif effective_mode == "older":
                target = imap.search_older_uids(client, bounds["min_uid"])[
                    -requested_limit:
                ]
            else:
                new_uids = imap.search_new_uids(client, bounds["max_uid"])
                more_new = len(new_uids) > requested_limit
                target = new_uids[:requested_limit]

            parsed: list[dict[str, Any]] = []
            if target:
                parsed = imap.fetch_messages(
                    client,
                    target,
                    account_id=account_id,
                    folder=folder,
                    uidvalidity=uidvalidity,
                )
            if folder_rebuilt:
                deleted_rows = db.clear_folder_messages(account_id, folder)
                _remove_message_cache_files(account_id, deleted_rows)
            added, updated = db.upsert_messages(parsed)
            db.set_folder_uidvalidity(account_id, folder, uidvalidity)
            removed = (
                0
                if folder_rebuilt
                else _reconcile_expunged(
                    client, account_id, folder, known_server_uids=all_uids
                )
            )
            flags_updated = _refresh_recent_flags(client, account_id, folder)
            db.set_folder_synced(account_id, folder)
            server_count = imap.message_count(client, folder)
        local_count = db.get_message_bounds(account_id, folder)["count"]
        if more_new:
            has_more = True
        elif server_count is not None:
            has_more = server_count > local_count
        else:
            has_more = effective_mode == "initial" and len(target) >= requested_limit
        return {
            "ok": True,
            "folder": folder,
            "mode": effective_mode,
            "added": added,
            "updated": updated,
            "removed": removed,
            "flags_updated": flags_updated,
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
        folder=None,
        unified_inbox=True,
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
