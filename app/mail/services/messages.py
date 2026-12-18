from __future__ import annotations

import contextlib
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from app import db
from app.config import MAX_BODY_CACHE_BYTES, MAX_INLINE_IMAGE_BYTES, MAX_INLINE_TOTAL_BYTES, RAW_DIR
from app.mail import imap
from app.mail.errors import MailError
from app.mail.parser import attachment_from_raw, attachment_payload, parse_raw_message
from app.mail.services.common import (
    SAFE_ID_RE,
    _addresses,
    _addresses_json,
    _remove_message_cache_files,
    _with_unread,
    serialize_account,
    serialize_detail,
    serialize_folder,
    serialize_summary,
)

logger = logging.getLogger("maildesk.service")
_SEEN_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="maildesk-seen")

# Inline images are rendered inside the reader and served from the app origin,
# so only raster types are echoed back. Anything else (notably SVG, which can
# execute script when opened as a top-level document) is downgraded.
INLINE_SAFE_TYPES = frozenset({
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
    "image/bmp",
})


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
            logger.debug("Could not unlink temp raw file %s", temp, exc_info=True)
        return None


def _cache_inline(
    account_id: str, message_id: str, inline_images: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Write inline images next to the raw message instead of into SQLite."""
    safe_account = SAFE_ID_RE.sub("", account_id)
    safe_message = SAFE_ID_RE.sub("", message_id)
    if not safe_account or not safe_message or not inline_images:
        return []
    directory = RAW_DIR / safe_account
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        return []
    stored: list[dict[str, Any]] = []
    total = 0
    for item in inline_images:
        data = item.get("data")
        if not isinstance(data, bytes) or not data:
            continue
        if len(data) > MAX_INLINE_IMAGE_BYTES:
            continue
        if total + len(data) > MAX_INLINE_TOTAL_BYTES:
            break
        index = len(stored)
        path = directory / f"{safe_message}.inline{index}"
        temp = path.with_suffix(f".inline{index}.tmp")
        try:
            temp.write_bytes(data)
            os.replace(temp, path)
        except OSError:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                logger.debug("Could not unlink temp inline file %s", temp, exc_info=True)
            continue
        total += len(data)
        stored.append(
            {
                "cid": item.get("cid"),
                "part": item.get("part"),
                "content_type": item.get("content_type") or "image/png",
                "size": len(data),
                "file": path.name,
            }
        )
    return stored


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


def _sync_seen_remote(account: dict[str, Any], row: dict[str, Any]) -> None:
    """Write \\Seen back to IMAP in the background without blocking cached reads."""
    try:
        with imap.imap_session(account) as client:
            uidvalidity = imap.select_folder(client, row["folder"], readonly=False)
            if (
                uidvalidity
                and int(row["uidvalidity"])
                and uidvalidity != int(row["uidvalidity"])
            ):
                logger.warning(
                    "Skip background \\Seen sync for %s: folder %s UIDVALIDITY changed",
                    row["id"],
                    row["folder"],
                )
                return
            imap.add_flags(client, int(row["uid"]), ["\\Seen"])
    except (MailError, OSError, RuntimeError) as exc:
        logger.warning(
            "Background \\Seen sync failed for message %s: %s", row["id"], exc
        )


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
        if mark_read and not row.get("is_seen"):
            flags = _addresses_json(row.get("flags_json"))
            updated_flags = [
                flag for flag in flags if flag.lower() != "\\seen"
            ] + ["\\Seen"]
            fresh = db.update_message_flags(message_id, updated_flags)
            if fresh:
                row = fresh
            _SEEN_EXECUTOR.submit(_sync_seen_remote, dict(account), dict(row))
        return serialize_detail(row)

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
        raw, server_flags = imap.get_raw_message(
            client, int(row["uid"]), max_bytes=MAX_BODY_CACHE_BYTES
        )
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
    inline_meta = _cache_inline(account["id"], message_id, parsed.inline_images)
    db.save_message_body(
        message_id,
        body_html=parsed.body_html,
        body_text=parsed.body_text,
        attachments=parsed.attachments,
        inline_images=inline_meta,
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


def _select_and_verify_uidvalidity(
    client: Any, row: dict[str, Any], *, readonly: bool = False
) -> None:
    uidvalidity = imap.select_folder(client, row["folder"], readonly=readonly)
    if (
        uidvalidity
        and int(row["uidvalidity"])
        and uidvalidity != int(row["uidvalidity"])
    ):
        raise MailError(
            "邮件所在的文件夹已被服务器重建，请刷新后重试。",
            code="folder_rebuilt",
            hint="为防止误操作其他邮件，已中止本次操作，请先刷新该文件夹。",
            status_code=409,
        )


def _folder_action_payload(
    account_id: str,
    *,
    action: str,
    message_id: str,
    source_folder: str,
    target_folder: str | None = None,
    strategy: str | None = None,
) -> dict[str, Any]:
    acct_row = db.get_account(account_id)
    assert acct_row is not None
    result: dict[str, Any] = {
        "ok": True,
        "action": action,
        "message_id": message_id,
        "source_folder": source_folder,
        "account": serialize_account(_with_unread(acct_row)),
        "folders": [serialize_folder(item) for item in db.list_folders(account_id)],
    }
    if target_folder is not None:
        result["target_folder"] = target_folder
    if strategy is not None:
        result["strategy"] = strategy
    return result


def move_message(message_id: str, target_folder: str) -> dict[str, Any]:
    """Move a message to another folder on IMAP first, then update local cache."""
    row = db.get_message(message_id)
    if not row:
        raise MailError("找不到这封邮件。", code="message_not_found", status_code=404)
    account = db.get_account(row["account_id"])
    if not account:
        raise MailError(
            "邮件所属账户已被删除。", code="account_not_found", status_code=404
        )
    destination = (target_folder or "").strip()
    if not destination:
        raise MailError("请选择目标文件夹。", code="target_folder_missing")
    if destination == row["folder"]:
        raise MailError("邮件已经在目标文件夹中。", code="same_folder")
    folder_row = db.get_folder(account["id"], destination)
    if not folder_row:
        raise MailError(
            "目标文件夹不存在，请先刷新文件夹列表。",
            code="folder_not_found",
            status_code=404,
        )
    if not folder_row.get("selectable"):
        raise MailError("目标文件夹不支持存放邮件。", code="folder_not_selectable")

    with imap.imap_session(account) as client:
        _select_and_verify_uidvalidity(client, row, readonly=False)
        strategy = imap.move_messages(client, [int(row["uid"])], destination)

    deleted = db.delete_message_by_id(message_id)
    if deleted:
        _remove_message_cache_files(account["id"], [deleted])
    return _folder_action_payload(
        account["id"],
        action="move",
        message_id=message_id,
        source_folder=row["folder"],
        target_folder=destination,
        strategy=strategy,
    )


def archive_message(message_id: str) -> dict[str, Any]:
    """Move a message into the account's Archive folder."""
    row = db.get_message(message_id)
    if not row:
        raise MailError("找不到这封邮件。", code="message_not_found", status_code=404)
    archive_folder = db.find_special_folder(row["account_id"], "archive")
    if not archive_folder:
        raise MailError(
            "该账户没有可识别的「归档」文件夹。",
            code="archive_folder_missing",
            hint="请先刷新文件夹列表，或使用「移动到…」手动选择目标文件夹。",
        )
    if row["folder"] == archive_folder["name"]:
        raise MailError("这封邮件已经在归档文件夹中。", code="same_folder")
    result = move_message(message_id, archive_folder["name"])
    result["action"] = "archive"
    return result


def delete_message(message_id: str, *, permanent: bool = False) -> dict[str, Any]:
    """Move a message to Trash, or permanently delete it when confirmed."""
    row = db.get_message(message_id)
    if not row:
        raise MailError("找不到这封邮件。", code="message_not_found", status_code=404)
    account = db.get_account(row["account_id"])
    if not account:
        raise MailError(
            "邮件所属账户已被删除。", code="account_not_found", status_code=404
        )
    trash_folder = db.find_special_folder(account["id"], "trash")
    in_trash = bool(trash_folder and row["folder"] == trash_folder["name"])

    if not permanent:
        if in_trash:
            raise MailError(
                "垃圾箱内的邮件删除后无法恢复，请确认后再彻底删除。",
                code="confirm_permanent_delete",
            )
        if not trash_folder:
            raise MailError(
                "未找到该账户的「垃圾箱」文件夹。",
                code="trash_folder_missing",
                hint="请先刷新文件夹列表，或手动确认彻底删除。",
            )
        result = move_message(message_id, trash_folder["name"])
        result["action"] = "trash"
        return result

    with imap.imap_session(account) as client:
        _select_and_verify_uidvalidity(client, row, readonly=False)
        imap.delete_messages_permanently(client, [int(row["uid"])])

    deleted = db.delete_message_by_id(message_id)
    if deleted:
        _remove_message_cache_files(account["id"], [deleted])
    return _folder_action_payload(
        account["id"],
        action="delete_permanent",
        message_id=message_id,
        source_folder=row["folder"],
    )


def _cached_raw_path(row: dict[str, Any]) -> Path | None:
    raw_path = row.get("raw_path")
    safe_account = SAFE_ID_RE.sub("", str(row.get("account_id") or ""))
    if not raw_path or not safe_account:
        return None
    try:
        raw_root = RAW_DIR.resolve()
        account_root = (raw_root / safe_account).resolve()
        resolved = Path(str(raw_path)).resolve()
        if (
            account_root.is_relative_to(raw_root)
            and resolved.is_relative_to(account_root)
            and resolved.suffix.lower() == ".eml"
            and resolved.is_file()
        ):
            return resolved
    except (OSError, ValueError, RuntimeError):
        logger.debug("Invalid raw cache path", exc_info=True)
    return None


def _ensure_raw_bytes(
    row: dict[str, Any], account: dict[str, Any], *, max_bytes: int | None = None
) -> bytes:
    path = _cached_raw_path(row)
    if path is not None:
        try:
            with path.open("rb") as handle:
                raw = handle.read() if max_bytes is None else handle.read(max_bytes + 1)
            imap._check_raw_size(len(raw), max_bytes)
            return raw
        except OSError:
            logger.debug("Could not read cached raw file", exc_info=True)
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
        raw, _flags = imap.get_raw_message(client, int(row["uid"]), max_bytes=max_bytes)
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
    attachments = _addresses(row.get("attachments_json"))
    if index < 0 or index >= len(attachments):
        raise MailError(
            "附件不存在。", code="attachment_not_found", status_code=404
        )
    meta = attachments[index]
    raw = _ensure_raw_bytes(row, account, max_bytes=MAX_BODY_CACHE_BYTES)
    part = str(meta.get("part") or "").strip()
    try:
        data = (
            attachment_payload(raw, part)
            if part
            else attachment_from_raw(raw, index)[1]
        )
    except IndexError as exc:
        raise MailError(
            "附件不存在。", code="attachment_not_found", status_code=404
        ) from exc
    except ValueError as exc:
        raise MailError(str(exc), code="message_parse_limit", status_code=413) from exc
    except Exception as exc:
        raise MailError(
            "无法解析附件内容。", code="attachment_parse_failed", status_code=500
        ) from exc
    return meta, data


def _safe_inline_type(value: Any) -> str:
    ctype = str(value or "").split(";", 1)[0].strip().lower()
    return ctype if ctype in INLINE_SAFE_TYPES else "application/octet-stream"


def get_inline_file(message_id: str, index: int) -> tuple[str, Path]:
    row = db.get_message(message_id)
    if not row:
        raise MailError("找不到这封邮件。", code="message_not_found", status_code=404)
    items = _addresses(row.get("inline_json"))
    if index < 0 or index >= len(items):
        raise MailError(
            "内嵌图片不存在。", code="inline_not_found", status_code=404
        )
    item = items[index]
    safe_account = SAFE_ID_RE.sub("", row["account_id"])
    filename = str(item.get("file") or "")
    if not safe_account or not filename or "/" in filename or "\\" in filename:
        raise MailError("内嵌图片不存在。", code="inline_not_found", status_code=404)
    path = (RAW_DIR / safe_account / filename).resolve()
    if not path.is_relative_to(RAW_DIR.resolve()) or not path.is_file():
        raise MailError("内嵌图片不存在。", code="inline_not_found", status_code=404)
    return _safe_inline_type(item.get("content_type")), path


def get_inline(message_id: str, index: int) -> tuple[str, bytes]:
    content_type, path = get_inline_file(message_id, index)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise MailError(
            "无法读取内嵌图片。", code="inline_read_failed", status_code=500
        ) from exc
    return content_type, data


def mark_all_read(account_id: str, folder: str = "INBOX") -> dict[str, Any]:
    """Mark every unread message in a folder as read, on the server first."""
    account = db.get_account(account_id)
    if not account:
        raise MailError("账户不存在。", code="account_not_found", status_code=404)
    folder = (folder or "INBOX").strip()
    folder_row = db.get_folder(account_id, folder)
    if not folder_row:
        raise MailError(
            "找不到这个文件夹，请刷新文件夹列表。",
            code="folder_not_found",
            status_code=404,
        )
    if not folder_row.get("selectable"):
        raise MailError("这个文件夹不支持该操作。", code="folder_not_selectable")
    uids = db.unread_uids(account_id, folder)
    if uids:
        try:
            with imap.imap_session(account) as client:
                uidvalidity = imap.select_folder(client, folder, readonly=False)
                local_uidvalidity = int(folder_row.get("uidvalidity") or 0)
                if uidvalidity and local_uidvalidity and uidvalidity != local_uidvalidity:
                    raise MailError(
                        "邮件所在的文件夹已被服务器重建，请刷新后重试。",
                        code="folder_rebuilt",
                        status_code=409,
                    )
                imap.add_flags(client, uids, ["\\Seen"])
        except MailError as exc:
            db.update_account(account_id, {"sync_error": exc.message})
            raise
    marked = db.mark_folder_seen(account_id, folder)
    row = db.get_account(account_id)
    assert row is not None
    return {
        "ok": True,
        "marked": marked,
        "account": serialize_account(_with_unread(row)),
        "folders": [serialize_folder(item) for item in db.list_folders(account_id)],
    }


def mark_all_read_unified(folder: str = "INBOX") -> dict[str, Any]:
    total = 0
    warnings: list[str] = []
    accounts: list[dict[str, Any]] = []
    first_error: MailError | None = None
    for account in db.list_accounts():
        if not db.get_folder(account["id"], folder):
            continue
        try:
            result = mark_all_read(account["id"], folder)
        except MailError as exc:
            warnings.append(f"{account['email']}：{exc.message}")
            if first_error is None:
                first_error = exc
            continue
        total += int(result["marked"])
        accounts.append(result["account"])
    if first_error is not None and not accounts:
        raise first_error
    return {
        "ok": True,
        "marked": total,
        "accounts": accounts,
        "warnings": warnings,
    }


def get_raw_file(message_id: str) -> tuple[Path | None, bytes | None, str]:
    """Return a disk Path for streaming when cached, or raw bytes as fallback."""
    row = db.get_message(message_id)
    if not row:
        raise MailError("找不到这封邮件。", code="message_not_found", status_code=404)
    account = db.get_account(row["account_id"])
    if not account:
        raise MailError(
            "邮件所属账户已被删除。", code="account_not_found", status_code=404
        )
    subject = (
        re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", row.get("subject") or "mail")[:80]
        or "mail"
    )
    filename = f"{subject}.eml"
    cached = _cached_raw_path(row)
    if cached is not None:
        return cached, None, filename
    raw = _ensure_raw_bytes(row, account)
    fresh = db.get_message(message_id)
    cached = _cached_raw_path(fresh) if fresh else None
    if cached is not None:
        return cached, None, filename
    return None, raw, filename


def get_raw(message_id: str) -> tuple[bytes, str]:
    path, raw, filename = get_raw_file(message_id)
    if path is not None:
        return path.read_bytes(), filename
    assert raw is not None
    return raw, filename


def cache_stats() -> dict[str, Any]:
    """Report disk usage of local raw/ body cache without modifying any files."""
    files = 0
    total_bytes = 0
    if RAW_DIR.exists():
        raw_root = RAW_DIR.resolve()
        for root_str, _dirs, filenames in os.walk(raw_root):
            root_path = Path(root_str)
            for name in filenames:
                file_path = root_path / name
                try:
                    resolved = file_path.resolve()
                    if not resolved.is_relative_to(raw_root) or not resolved.is_file():
                        continue
                    total_bytes += resolved.stat().st_size
                    files += 1
                except OSError:
                    continue
    return {
        "files": files,
        "bytes": total_bytes,
        "cached_messages": db.count_cached_bodies(),
    }


def clear_body_cache(account_id: str | None = None) -> dict[str, Any]:
    """Remove local raw/ body cache files and reset body_cached=0 only.

    Never touches accounts, credentials, folders, or message index rows.
    """
    removed_files = 0
    freed_bytes = 0
    raw_root = RAW_DIR.resolve()
    target_dir = raw_root
    if account_id:
        safe_id = SAFE_ID_RE.sub("", account_id)
        if safe_id:
            target_dir = (RAW_DIR / safe_id).resolve()
    if target_dir.exists() and target_dir.is_relative_to(raw_root):
        for root_str, _dirs, filenames in os.walk(target_dir, topdown=False):
            root_path = Path(root_str)
            for name in filenames:
                file_path = root_path / name
                try:
                    resolved = file_path.resolve()
                    if not resolved.is_relative_to(raw_root) or not resolved.is_file():
                        continue
                    size = resolved.stat().st_size
                    resolved.unlink(missing_ok=True)
                    removed_files += 1
                    freed_bytes += size
                except OSError:
                    continue
            if root_path != raw_root:
                with contextlib.suppress(OSError):
                    root_path.rmdir()
    reset_messages = db.reset_body_cache(account_id)
    return {
        "ok": True,
        "removed_files": removed_files,
        "freed_bytes": freed_bytes,
        "reset_messages": reset_messages,
    }
