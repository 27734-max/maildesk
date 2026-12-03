from __future__ import annotations

import re
from typing import Any

from app import db
from app.config import MAX_ATTACHMENT_BYTES, MAX_ATTACHMENTS
from app.mail import imap, smtp
from app.mail.errors import MailError
from app.mail.services.messages import get_attachment


def _clean_attachment_name(raw_name: str, fallback: str) -> str:
    base = (raw_name or fallback).replace("\\", "/").split("/")[-1]
    cleaned = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]+", "_", base).strip(" .")
    return cleaned[:240] or fallback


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
    forward_from_message_id: str | None = None,
    forward_attachment_indices: list[int] | None = None,
) -> dict[str, Any]:
    account = db.get_account(account_id)
    if not account:
        raise MailError("账户不存在。", code="account_not_found", status_code=404)
    if len(text) > 2 * 1024 * 1024:
        raise MailError("邮件正文过长（最多 2 MB）。", code="body_too_large")

    combined: list[tuple[str, str, bytes]] = []
    if forward_from_message_id and forward_attachment_indices:
        seen_indices: set[int] = set()
        for raw_idx in forward_attachment_indices:
            idx = int(raw_idx)
            if idx in seen_indices:
                continue
            seen_indices.add(idx)
            meta, data = get_attachment(forward_from_message_id, idx)
            filename = _clean_attachment_name(
                str(meta.get("filename") or ""), f"原附件-{idx + 1}"
            )
            content_type = str(meta.get("content_type") or "application/octet-stream")
            combined.append((filename, content_type, data))
    combined.extend(attachments)

    if len(combined) > MAX_ATTACHMENTS:
        raise MailError(
            f"附件最多 {MAX_ATTACHMENTS} 个。", code="too_many_attachments"
        )
    if sum(len(data) for _, _, data in combined) > MAX_ATTACHMENT_BYTES:
        raise MailError(
            "附件总大小不能超过 20 MB。", code="attachments_too_large"
        )

    result = smtp.prepare_and_send(
        account,
        to_value=to,
        cc_value=cc,
        bcc_value=bcc,
        subject=subject,
        text=text,
        attachments=combined,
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
