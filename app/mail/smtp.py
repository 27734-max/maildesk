from __future__ import annotations

import base64
import html as html_module
import logging
import mimetypes
import re
import smtplib
import socket
import ssl
from collections.abc import Iterable
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage
from email.utils import format_datetime, formataddr, getaddresses, make_msgid
from typing import Any

from app import db
from app.config import APP_VERSION, MAX_ATTACHMENT_BYTES, MAX_ATTACHMENTS
from app.mail import oauth
from app.mail.errors import MailError
from app.security import EncryptionError, decrypt_json

SMTP_TIMEOUT = 30
EMAIL_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")
logger = logging.getLogger("maildesk.smtp")


def _close_smtp(server: smtplib.SMTP | None) -> None:
    if server is None:
        return
    try:
        server.quit()
    except (smtplib.SMTPException, OSError):
        logger.debug("Ignoring error while closing SMTP connection", exc_info=True)


def _decode_smtp_error(exc: smtplib.SMTPResponseException) -> str:
    detail = exc.smtp_error
    if isinstance(detail, bytes):
        detail = detail.decode("utf-8", "replace")
    return str(detail or "").strip()


def friendly_smtp_error(exc: BaseException) -> MailError:
    if isinstance(exc, MailError):
        return exc
    text = str(exc)
    lowered = text.lower()
    if isinstance(exc, smtplib.SMTPResponseException):
        try:
            smtp_code = int(getattr(exc, "smtp_code", 0) or 0)
        except (TypeError, ValueError):
            smtp_code = 0
        # 4xx is a transient failure (greylisting, mailbox busy, throttling);
        # retrying later usually succeeds, so do not send users hunting for a
        # problem in their message content.
        if 400 <= smtp_code < 500:
            return MailError(
                f"邮件服务器暂时无法接收邮件（{smtp_code}）。",
                code="smtp_temporary_failure",
                hint="这是临时失败，请稍后重试；不需要修改邮件内容或附件。",
                status_code=503,
                details={"smtp_code": smtp_code},
            )
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        detail = _decode_smtp_error(exc)
        if (
            "application-specific password" in detail.lower()
            or "web browser" in detail.lower()
        ):
            hint = (
                "Gmail 需要先在账号安全设置中创建「应用专用密码」，不能用账号主密码。"
            )
        elif (
            "basic authentication is disabled" in detail.lower()
            or "smtp aad" in detail.lower()
        ):
            hint = "该 Outlook 账户已停用基本身份验证，请使用 OAuth 登录。"
        else:
            hint = "请检查邮箱地址与授权码/应用专用密码；QQ、网易需要使用授权码，并确认已开启 SMTP 服务。"
        return MailError(
            "SMTP 登录失败，服务器拒绝了授权。",
            code="smtp_auth_failed",
            hint=hint,
            status_code=400,
        )
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return MailError(
            "发件地址被服务器拒绝。",
            code="sender_refused",
            hint="请确认发件邮箱地址与登录账号一致，或检查邮箱的发信限制。",
            status_code=400,
        )
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return MailError(
            "收件人地址被服务器拒绝。",
            code="recipients_refused",
            hint="请检查收件人地址是否正确，或对方邮箱是否拒收。",
            status_code=400,
        )
    if isinstance(exc, smtplib.SMTPDataError):
        return MailError(
            "邮件内容被服务器拒绝。",
            code="message_refused",
            hint="邮件可能包含被拦截的内容或附件，请调整后重试。",
            status_code=400,
        )
    if isinstance(exc, (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError)):
        return MailError(
            "无法连接发件服务器。",
            code="smtp_connect_failed",
            hint="请检查网络、SMTP 服务器地址和端口；Outlook 请确认使用 587 端口与 STARTTLS。",
            status_code=502,
        )
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return MailError(
            "连接发件服务器超时。",
            code="smtp_timeout",
            hint="请检查网络或代理设置后重试。",
            status_code=502,
        )
    if "certificate" in lowered or isinstance(exc, ssl.SSLError):
        return MailError(
            "发件服务器的 TLS 安全连接失败。",
            code="smtp_tls_error",
            hint="请检查系统时间、网络代理和防火墙设置。",
            status_code=502,
        )
    return MailError(
        f"发送邮件失败：{text[:400] or '未知错误'}",
        code="smtp_error",
        hint="请稍后重试，或检查邮箱网页版是否正常。",
        status_code=502,
    )


def _smtp_login(server: smtplib.SMTP, account: dict[str, Any]) -> None:
    try:
        auth_data = decrypt_json(account["secret_enc"])
    except EncryptionError as exc:
        raise MailError(str(exc), code="credential_error", status_code=500) from exc
    if account["auth_type"] == "oauth":
        token = oauth.ensure_access_token(account, auth_data)
        auth_string = f"user={account['username']}\x01auth=Bearer {token}\x01\x01"
        encoded = base64.b64encode(auth_string.encode("utf-8")).decode("ascii")
        code, response = server.docmd("AUTH", "XOAUTH2 " + encoded)
        if code != 235:
            detail = (
                response.decode("utf-8", "replace")
                if isinstance(response, bytes)
                else str(response)
            )
            raise MailError(
                "发件服务器拒绝了 OAuth 授权。",
                code="smtp_oauth_failed",
                hint="请重新连接该邮箱以更新授权；并确认 Outlook 应用已授予 SMTP.Send 权限。",
                status_code=401,
                details={"server": detail[:300]},
            )
    else:
        password = auth_data.get("password")
        if not password:
            raise MailError(
                "邮箱凭据缺失，请重新添加账户。",
                code="credentials_missing",
                status_code=401,
            )
        server.login(account["username"], password)


def _connect(account: dict[str, Any]) -> smtplib.SMTP:
    host = account["smtp_host"]
    port = int(account["smtp_port"])
    security = (account["smtp_security"] or "ssl").lower()
    context = ssl.create_default_context()
    server: smtplib.SMTP | None = None
    try:
        if security == "ssl":
            server = smtplib.SMTP_SSL(host, port, timeout=SMTP_TIMEOUT, context=context)
        else:
            server = smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT)
            server.ehlo()
            if security == "starttls" or security == "tls":
                server.starttls(context=context)
                server.ehlo()
        server.ehlo()
        _smtp_login(server, account)
        return server
    except MailError:
        _close_smtp(server)
        raise
    except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
        _close_smtp(server)
        raise friendly_smtp_error(exc) from exc


def test_smtp(account: dict[str, Any]) -> None:
    try:
        server = _connect(account)
    except (MailError, smtplib.SMTPException, OSError, ssl.SSLError) as exc:
        raise friendly_smtp_error(exc) from exc
    try:
        server.noop()
    finally:
        _close_smtp(server)


def parse_recipients(values: Iterable[str] | str | None) -> list[tuple[str, str]]:
    if values is None:
        return []
    raw_values = (
        [values]
        if isinstance(values, str)
        else [str(value) for value in values if value]
    )
    raw_values = [value.replace("；", ",").replace(";", ",") for value in raw_values]
    result: list[tuple[str, str]] = []
    seen: set[str] = set()
    for name, address in getaddresses(raw_values):
        address = (address or "").strip()
        name = (name or "").strip()
        if not address:
            continue
        if "\r" in address or "\n" in address:
            raise MailError("收件人地址格式不正确。", code="invalid_address")
        if not EMAIL_RE.match(address):
            raise MailError(
                f"收件人地址格式不正确：{address[:120]}",
                code="invalid_address",
                hint="请使用「姓名 <name@example.com>」或纯邮箱地址格式。",
            )
        key = address.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append((name[:120], address[:320]))
        if len(result) > 50:
            raise MailError("收件人过多（最多 50 个）。", code="too_many_recipients")
    return result


def _format_addresses(addresses: list[tuple[str, str]]) -> str:
    return ", ".join(formataddr((name, address)) for name, address in addresses)


def _clean_subject(subject: str) -> str:
    if "\r" in subject or "\n" in subject:
        raise MailError("主题中不能包含换行符。", code="invalid_subject")
    subject = subject.strip()
    if len(subject) > 998:
        subject = subject[:998]
    return subject


def text_to_html(text: str) -> str:
    escaped = html_module.escape(text)
    url_re = re.compile(r"(https?://[^\s<]+)")
    escaped = url_re.sub(
        lambda match: (
            f'<a href="{match.group(1)}" target="_blank" rel="noopener noreferrer">{match.group(1)}</a>'
        ),
        escaped,
    )
    paragraphs = []
    quote_lines: list[str] = []

    def flush_quote() -> None:
        nonlocal quote_lines
        if quote_lines:
            paragraphs.append(
                '<blockquote style="margin:0 0 12px;padding-left:12px;border-left:2px solid #d7d2c7;color:#66716b;">'
                + "<br>".join(quote_lines)
                + "</blockquote>"
            )
            quote_lines = []

    for line in escaped.split("\n"):
        if line.startswith("&gt;"):
            quote_lines.append(line[4:])
            continue
        flush_quote()
        paragraphs.append(
            '<div style="min-height:1.6em;">' + (line or "&nbsp;") + "</div>"
        )
    flush_quote()
    return (
        "<div style=\"font-family:'Segoe UI','Microsoft YaHei UI',Arial,sans-serif;"
        'font-size:15px;line-height:1.65;color:#24312d;word-wrap:break-word;">'
        + "".join(paragraphs)
        + "</div>"
    )


def _wrap_message_id(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    if not value.startswith("<"):
        value = f"<{value}>"
    return value


def build_message(
    account: dict[str, Any],
    *,
    to: list[tuple[str, str]],
    cc: list[tuple[str, str]],
    bcc: list[tuple[str, str]],
    subject: str,
    text: str,
    attachments: list[tuple[str, str, bytes]],
    reply_to_message: dict[str, Any] | None = None,
) -> tuple[EmailMessage, str, list[str]]:
    if not (to or cc or bcc):
        raise MailError("请至少填写一个收件人。", code="no_recipients")
    if any(len(name) > 240 for name, _type, _data in attachments):
        raise MailError("附件文件名过长。", code="invalid_attachment")
    if len(attachments) > MAX_ATTACHMENTS:
        raise MailError(f"附件最多 {MAX_ATTACHMENTS} 个。", code="too_many_attachments")
    total_size = sum(len(data) for _, _, data in attachments)
    if total_size > MAX_ATTACHMENT_BYTES:
        raise MailError(
            "附件总大小超过 20 MB，请压缩或分批发送。",
            code="attachments_too_large",
        )

    sender_email = account["email"]
    display_name = account.get("display_name") or account["email"].split("@")[0]
    subject = _clean_subject(subject)
    if reply_to_message is not None:
        original_subject = reply_to_message.get("subject") or ""
        if not subject:
            subject = (
                original_subject
                if original_subject.lower().startswith("re:")
                else f"Re: {original_subject}"
            )
        message_id = (reply_to_message.get("message_id") or "").strip()
        references = (reply_to_message.get("references_header") or "").strip()
        if message_id:
            references = f"{references} {message_id}".strip()
    else:
        message_id = ""
        references = ""

    msg = EmailMessage(policy=policy.SMTP)
    msg["From"] = formataddr((display_name, sender_email))
    if to:
        msg["To"] = _format_addresses(to)
    if cc:
        msg["Cc"] = _format_addresses(cc)
    msg["Subject"] = subject
    msg["Date"] = format_datetime(datetime.now(UTC))
    domain = sender_email.split("@", 1)[1] if "@" in sender_email else None
    msg["Message-ID"] = make_msgid(domain=domain)
    msg["X-Mailer"] = f"MailDesk {APP_VERSION}"
    if reply_to_message is not None:
        if message_id:
            msg["In-Reply-To"] = _wrap_message_id(message_id)
        if references:
            msg["References"] = " ".join(
                _wrap_message_id(part)
                for part in re.findall(r"<[^>]+>|[^\s]+", references)
                if part.strip()
            )

    plain_text = text.rstrip() + "\n"
    msg.set_content(plain_text)
    msg.add_alternative(text_to_html(text.rstrip()), subtype="html")
    for filename, content_type, data in attachments:
        ctype = (content_type or "").split(";", 1)[0].strip().lower()
        maintype, _, subtype = ctype.partition("/")
        if not maintype or not subtype:
            guessed, _ = mimetypes.guess_type(filename)
            maintype, _, subtype = (guessed or "application/octet-stream").partition(
                "/"
            )
        try:
            msg.add_attachment(
                data, maintype=maintype, subtype=subtype, filename=filename
            )
        except Exception as exc:
            raise MailError(
                f"无法添加附件「{filename}」。",
                code="attachment_error",
            ) from exc

    recipients: list[str] = []
    for group in (to, cc, bcc):
        recipients.extend(address for _, address in group)
    # De-duplicate envelope recipients while preserving order.
    recipients = list(dict.fromkeys(recipients))
    return msg, sender_email, recipients


def send_raw_message(
    account: dict[str, Any],
    msg: EmailMessage,
    sender: str,
    recipients: list[str],
) -> bytes:
    """Send the message and return the exact serialized payload.

    The payload is serialized once and reused by the caller (for the optional
    "save to Sent" step) instead of serializing a second copy.
    """
    try:
        server = _connect(account)
    except Exception as exc:
        raise friendly_smtp_error(exc) from exc
    try:
        payload = msg.as_bytes(policy=policy.SMTP)
        server.sendmail(sender, recipients, payload)
        return payload
    except (smtplib.SMTPException, OSError, ssl.SSLError, ValueError) as exc:
        raise friendly_smtp_error(exc) from exc
    finally:
        _close_smtp(server)


def prepare_and_send(
    account: dict[str, Any],
    *,
    to_value: str,
    cc_value: str,
    bcc_value: str,
    subject: str,
    text: str,
    attachments: list[tuple[str, str, bytes]],
    reply_to_message_id: str | None = None,
) -> dict[str, Any]:
    to = parse_recipients(to_value)
    cc = parse_recipients(cc_value)
    bcc = parse_recipients(bcc_value)
    original = None
    if reply_to_message_id:
        from app.mail.parser import decode_json_list

        original = db.get_message(reply_to_message_id)
        if not original:
            raise MailError(
                "找不到原邮件，无法建立回复。",
                code="reply_source_missing",
                status_code=404,
            )
        if original["account_id"] != account["id"]:
            raise MailError(
                "回复邮件必须使用原邮件的邮箱账户。", code="account_mismatch"
            )
        if not to:
            from_list = decode_json_list(original.get("from_json"))
            reply_list = decode_json_list(original.get("reply_to_json"))
            to_list = decode_json_list(original.get("to_json"))
            account_email = str(account["email"]).casefold()
            sent_by_me = any(
                str(item.get("email", "")).casefold() == account_email
                for item in from_list
            )
            candidates = to_list if sent_by_me else (reply_list or from_list)
            to = [
                (str(item.get("name") or "")[:120], str(item.get("email") or "")[:320])
                for item in candidates
                if item.get("email")
            ]
            if not to:
                raise MailError(
                    "原邮件没有可用的回复地址，请手动填写收件人。",
                    code="no_reply_address",
                )
    msg, sender, recipients = build_message(
        account,
        to=to,
        cc=cc,
        bcc=bcc,
        subject=subject,
        text=text,
        attachments=attachments,
        reply_to_message=original,
    )
    payload = send_raw_message(account, msg, sender, recipients)
    return {
        "ok": True,
        "message_id": str(msg.get("Message-ID", "")),
        "recipients": recipients,
        "raw": payload,
    }
