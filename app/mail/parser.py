from __future__ import annotations

import base64
import binascii
import codecs
import html as html_module
import json
import quopri
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email import policy
from email.header import decode_header, make_header
from email.message import Message
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any

import nh3

from app.config import MAX_BODY_CACHE_BYTES

ADDRESS_HEADERS = ("From", "To", "Cc", "Reply-To")


# ---------------------------------------------------------------------------
# Header helpers
# ---------------------------------------------------------------------------


def decode_mime_header(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    text = str(value)
    try:
        return str(make_header(decode_header(text)))
    except (LookupError, UnicodeDecodeError, ValueError):
        return text


def clean_header_value(value: Any, *, max_length: int = 4000) -> str:
    text = decode_mime_header(value)
    text = re.sub(r"[\r\n\t]+", " ", text).strip()
    return text[:max_length]


def parse_addresses(values: Iterable[Any] | None) -> list[dict[str, str]]:
    if not values:
        return []
    raw_values: list[str] = []
    for value in values:
        if value is None:
            continue
        raw_values.append(decode_mime_header(value))
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for name, address in getaddresses(raw_values):
        address = (address or "").strip()
        name = decode_mime_header(name).strip()
        if not address and name:
            address = name
            name = ""
        if not address:
            continue
        key = address.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append({"name": name[:200], "email": address[:320]})
    return result


def _parse_date(value: Any) -> int | None:
    text = clean_header_value(value)
    if not text:
        return None
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    try:
        return int(parsed.timestamp())
    except (OverflowError, OSError, ValueError):
        return None


def _timestamp(value: Any) -> int | None:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return int(value.timestamp())
    if isinstance(value, (int, float)):
        return int(value)
    return None


def parse_header_block(header_bytes: bytes) -> Message:
    return BytesParser(policy=policy.default).parsebytes(header_bytes or b"")


def parse_address_header(message: Message, name: str) -> list[dict[str, str]]:
    values = message.get_all(name, [])
    return parse_addresses(values)


# ---------------------------------------------------------------------------
# Text and preview helpers
# ---------------------------------------------------------------------------


class _HTMLTextExtractor(HTMLParser):
    BLOCK_TAGS = {
        "address",
        "article",
        "aside",
        "blockquote",
        "br",
        "div",
        "dl",
        "dt",
        "dd",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tr",
        "ul",
    }
    SKIP_TAGS = {"script", "style", "head", "title", "noscript"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")
        elif tag == "td" or tag == "th":
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in self.SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth and data:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    if not html:
        return ""
    parser = _HTMLTextExtractor()
    try:
        parser.feed(html)
        text = "".join(parser.parts)
    except Exception:
        text = re.sub(r"<[^>]+>", " ", html)
        text = html_module.unescape(text)
    return normalize_text(text)


def normalize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u200b", "").replace("\ufeff", "")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def make_snippet(text: str, limit: int = 180) -> str:
    text = normalize_text(text)
    text = text.replace("\n", " ")
    text = re.sub(r"\s{2,}", " ", text).strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


def decode_transfer(payload: bytes, encoding: str | None) -> bytes:
    encoding = (encoding or "").strip().lower()
    if encoding == "base64":
        compact = re.sub(rb"\s+", b"", payload)
        try:
            return base64.b64decode(
                compact + b"=" * (-len(compact) % 4), validate=False
            )
        except (binascii.Error, ValueError):
            return payload
    if encoding == "quoted-printable":
        try:
            return quopri.decodestring(payload)
        except (binascii.Error, ValueError):
            return payload
    return payload


def decode_bytes(
    payload: bytes, charset: str | None, encoding: str | None = None
) -> str:
    data = decode_transfer(payload, encoding)
    candidates: list[str] = []
    if charset:
        candidates.append(charset)
    candidates.extend(["utf-8", "gb18030", "big5", "latin-1"])
    seen: set[str] = set()
    for candidate in candidates:
        normalized = candidate.strip().strip('"').lower()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        try:
            codecs.lookup(normalized)
        except LookupError:
            continue
        try:
            return data.decode(normalized)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def _preview_from_partial(partial: bytes, message: Message) -> str:
    if not partial:
        return ""
    try:
        if message.is_multipart():
            boundary = message.get_boundary()
            if not boundary:
                return ""
            marker = b"--" + boundary.encode("utf-8", "replace")
            start = partial.find(marker)
            if start < 0:
                return ""
            start += len(marker)
            if partial[start : start + 2] == b"--":
                return ""
            nl = partial.find(b"\n", start)
            if nl < 0:
                return ""
            remainder = partial[nl + 1 :]
            end = remainder.find(b"\n" + marker)
            if end >= 0:
                remainder = remainder[:end]
            try:
                part = BytesParser(policy=policy.default).parsebytes(remainder)
            except Exception:
                part = None
            if part is not None and part.get_content_maintype() == "text":
                try:
                    content = part.get_content()
                    if isinstance(content, str):
                        if part.get_content_type() == "text/html":
                            return make_snippet(html_to_text(content))
                        return make_snippet(content)
                except Exception:
                    pass
            # Fall back to a conservative strip of the partial MIME block.
            text = remainder.decode("utf-8", "replace")
            text = re.sub(r"(?im)^(content-[a-z-]+|mime-version):.*$", "", text)
            text = re.sub(r"(?im)^--.*$", "", text)
            if re.search(r"(?i)<(html|body|div|p|br)\b", text):
                return make_snippet(html_to_text(text))
            return make_snippet(text)
        ctype = message.get_content_type()
        charset = message.get_content_charset()
        cte = message.get("Content-Transfer-Encoding")
        if ctype == "text/html":
            return make_snippet(html_to_text(decode_bytes(partial, charset, cte)))
        if ctype.startswith("text/"):
            return make_snippet(decode_bytes(partial, charset, cte))
    except Exception:
        return ""
    return ""


# ---------------------------------------------------------------------------
# BODYSTRUCTURE
# ---------------------------------------------------------------------------


def bodystructure_has_attachment(structure: Any) -> bool:
    """Best-effort attachment detection from an IMAP BODYSTRUCTURE response."""
    try:
        return bool(_scan_bodystructure(structure))
    except Exception:
        return False


def _param_value(params: Any, key: bytes) -> bytes | None:
    if not params:
        return None
    if (
        isinstance(params, tuple)
        and len(params) % 2 == 0
        and all(isinstance(params[i], (bytes, str)) for i in range(0, len(params), 2))
    ):
        pairs = zip(params[0::2], params[1::2])
    elif isinstance(params, (tuple, list)):
        pairs = []
        for item in params:
            if isinstance(item, (tuple, list)) and len(item) == 2:
                pairs.append(item)
    else:
        return None
    for name, value in pairs:
        if isinstance(name, bytes) and name.lower() == key:
            return value if isinstance(value, bytes) else str(value).encode()
        if isinstance(name, str) and name.encode().lower() == key:
            return value if isinstance(value, bytes) else str(value).encode()
    return None


def _find_disposition(part: Any) -> Any:
    """Locate the Content-Disposition field of a single-part BODYSTRUCTURE.

    RFC 3501 puts it at index 8 (after md5), but some servers omit the md5 slot,
    so scan the extension fields for an attachment/inline tuple instead of
    trusting a fixed index.
    """
    for candidate in part[7:]:
        if not isinstance(candidate, (tuple, list)) or not candidate:
            continue
        kind = candidate[0]
        text = kind.decode("ascii", "ignore") if isinstance(kind, bytes) else str(kind)
        if text.strip().lower() in {"attachment", "inline"}:
            return candidate
    return None


def _scan_bodystructure(part: Any) -> bool:
    if not isinstance(part, (tuple, list)) or not part:
        return False
    if isinstance(part[0], (tuple, list)):
        for child in part:
            if not isinstance(child, (tuple, list)):
                break
            if _scan_bodystructure(child):
                return True
        return False
    ctype = ""
    if len(part) > 1 and isinstance(part[0], bytes):
        ctype = (
            part[0].decode("ascii", "ignore").lower()
            + "/"
            + str(
                part[1].decode("ascii", "ignore")
                if isinstance(part[1], bytes)
                else part[1]
            ).lower()
        )
    params = part[2] if len(part) > 2 else None
    filename = _param_value(params, b"name")
    disposition = _find_disposition(part)
    disp_type = None
    disp_params = None
    if isinstance(disposition, (tuple, list)) and disposition:
        disp_type = (
            disposition[0].decode("ascii", "ignore").lower()
            if isinstance(disposition[0], bytes)
            else str(disposition[0]).lower()
        )
        if len(disposition) > 1:
            disp_params = disposition[1]
    disp_filename = _param_value(disp_params, b"filename")
    if disp_type == "attachment":
        return True
    if ctype == "message/rfc822":
        return True
    if (filename or disp_filename) and disp_type != "inline":
        return True
    return False


# ---------------------------------------------------------------------------
# MIME walking and full message parsing
# ---------------------------------------------------------------------------


@dataclass
class PartInfo:
    number: str
    part: Message


def iter_mime_parts(message: Message, prefix: str = "") -> Iterator[PartInfo]:
    if message.is_multipart():
        for index, child in enumerate(message.iter_parts(), start=1):
            number = f"{prefix}.{index}" if prefix else str(index)
            yield from iter_mime_parts(child, number)
    else:
        yield PartInfo(prefix or "1", message)


def _part_payload(part: Message) -> bytes:
    payload = part.get_payload(decode=True)
    if isinstance(payload, bytes):
        return payload
    raw = part.get_payload()
    if isinstance(raw, str):
        return decode_transfer(
            raw.encode("utf-8", "replace"), part.get("Content-Transfer-Encoding")
        )
    return b""


def _decode_part_text(part: Message) -> str:
    payload = _part_payload(part)
    return decode_bytes(payload, part.get_content_charset())


def _part_size(part: Message) -> int:
    payload = part.get_payload()
    if isinstance(payload, bytes):
        return len(payload)
    if isinstance(payload, str):
        cte = (part.get("Content-Transfer-Encoding") or "").lower()
        if cte == "base64":
            compact = re.sub(r"\s+", "", payload)
            return len(compact) * 3 // 4
        return len(payload.encode("utf-8", "replace"))
    return 0


def _safe_filename(name: str | None, fallback: str) -> str:
    name = clean_header_value(name) if name else ""
    if not name:
        return fallback
    name = name.replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]+", "_", name).strip(" .")
    return name[:240] or fallback


ALLOWED_TAGS = {
    "a",
    "abbr",
    "address",
    "article",
    "aside",
    "b",
    "big",
    "blockquote",
    "br",
    "caption",
    "center",
    "cite",
    "code",
    "col",
    "colgroup",
    "dd",
    "del",
    "details",
    "dfn",
    "div",
    "dl",
    "dt",
    "em",
    "figcaption",
    "figure",
    "font",
    "footer",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "i",
    "img",
    "ins",
    "kbd",
    "li",
    "main",
    "mark",
    "ol",
    "p",
    "pre",
    "q",
    "s",
    "samp",
    "section",
    "small",
    "span",
    "strike",
    "strong",
    "style",
    "sub",
    "summary",
    "sup",
    "table",
    "tbody",
    "td",
    "tfoot",
    "th",
    "thead",
    "time",
    "tr",
    "tt",
    "u",
    "ul",
    "var",
}

ALLOWED_ATTRS = {
    "*": {
        "class",
        "id",
        "style",
        "title",
        "dir",
        "lang",
        "align",
        "valign",
        "width",
        "height",
        "bgcolor",
        "color",
        "face",
        "size",
        "border",
        "cellpadding",
        "cellspacing",
    },
    "a": {"href", "name"},
    "img": {"src", "alt", "width", "height", "border", "hspace", "vspace", "loading"},
    "table": {"border", "cellpadding", "cellspacing", "width", "bgcolor", "align"},
    "td": {"colspan", "rowspan", "width", "height", "bgcolor", "align", "valign"},
    "th": {"colspan", "rowspan", "width", "height", "bgcolor", "align", "valign"},
    "col": {"span", "width"},
    "colgroup": {"span", "width"},
    "font": {"color", "face", "size"},
    "ol": {"start", "type"},
    "ul": {"type"},
}

CLEAN_CONTENT_TAGS = {
    "script",
    "iframe",
    "frame",
    "frameset",
    "object",
    "embed",
    "applet",
    "form",
    "input",
    "button",
    "textarea",
    "select",
    "option",
    "meta",
    "link",
    "base",
    "title",
    "head",
    "svg",
    "math",
    "template",
    "audio",
    "video",
    "source",
    "track",
    "canvas",
}

REMOTE_IMG_RE = re.compile(
    r"""(?is)<img\b[^>]*?\bsrc\s*=\s*["']?\s*(?:https?:)?//[^"'\s>]+"""
)
REMOTE_CSS_URL_RE = re.compile(r"""(?is)url\(\s*["']?\s*(?:https?:)?//""")


def _attribute_filter(tag: str, attr: str, value: str) -> str | None:
    lower = (value or "").strip().lower()
    if tag == "a" and attr == "href":
        if lower.startswith(("data:", "javascript:", "vbscript:")):
            return None
    if attr == "target":
        return None
    if tag == "img" and attr == "src":
        if lower.startswith(("javascript:", "vbscript:", "file:")):
            return None
    if attr == "id":
        # Avoid IDs from the email interfering with the host document.
        return None
    return value


def has_remote_images(html: str | None) -> bool:
    if not html:
        return False
    return bool(REMOTE_IMG_RE.search(html) or REMOTE_CSS_URL_RE.search(html))


def sanitize_html(html: str) -> str:
    try:
        cleaned = nh3.clean(
            html,
            tags=ALLOWED_TAGS,
            attributes=ALLOWED_ATTRS,
            attribute_filter=_attribute_filter,
            clean_content_tags=CLEAN_CONTENT_TAGS,
            url_schemes={"http", "https", "mailto", "tel", "data", "cid"},
            link_rel="noopener noreferrer nofollow",
            strip_comments=True,
        )
    except Exception:
        cleaned = html_module.escape(html)
    return cleaned.strip()


@dataclass
class ParsedBody:
    body_html: str | None
    body_text: str
    attachments: list[dict[str, Any]] = field(default_factory=list)
    inline_images: list[dict[str, Any]] = field(default_factory=list)
    snippet: str = ""
    remote_images: bool = False
    has_attachments: bool = False


@dataclass
class ParsedSummary:
    subject: str
    message_id: str | None
    in_reply_to: str | None
    references_header: str | None
    from_: list[dict[str, str]]
    to: list[dict[str, str]]
    cc: list[dict[str, str]]
    reply_to: list[dict[str, str]]
    date_ts: int
    internal_date_ts: int | None
    snippet: str
    flags: list[str]
    is_seen: bool
    is_flagged: bool
    is_answered: bool
    size: int
    has_attachments: bool


def _clean_message_id(value: Any) -> str | None:
    text = clean_header_value(value)
    if not text:
        return None
    return text[:1000]


def parse_summary(
    header_bytes: bytes,
    *,
    partial_body: bytes = b"",
    flags: Iterable[Any] = (),
    internal_date: Any = None,
    size: int = 0,
    bodystructure: Any = None,
) -> ParsedSummary:
    message = parse_header_block(header_bytes)
    flag_list = sorted(
        {
            (flag.decode("ascii", "ignore") if isinstance(flag, bytes) else str(flag))
            for flag in (flags or [])
        }
    )
    lowered = {flag.lower() for flag in flag_list}
    internal_ts = _timestamp(internal_date)
    date_ts = (
        _parse_date(message.get("Date"))
        or internal_ts
        or int(datetime.now(UTC).timestamp())
    )
    message_id = _clean_message_id(message.get("Message-ID"))
    in_reply_to = _clean_message_id(message.get("In-Reply-To"))
    references = clean_header_value(message.get("References")) or None
    subject = clean_header_value(message.get("Subject")) or "(无主题)"
    snippet = _preview_from_partial(partial_body, message) if partial_body else ""
    has_attachments = (
        bodystructure_has_attachment(bodystructure) if bodystructure else False
    )
    return ParsedSummary(
        subject=subject,
        message_id=message_id,
        in_reply_to=in_reply_to,
        references_header=references,
        from_=parse_address_header(message, "From"),
        to=parse_address_header(message, "To"),
        cc=parse_address_header(message, "Cc"),
        reply_to=parse_address_header(message, "Reply-To"),
        date_ts=date_ts,
        internal_date_ts=internal_ts,
        snippet=snippet,
        flags=flag_list,
        is_seen="\\seen" in lowered,
        is_flagged="\\flagged" in lowered,
        is_answered="\\answered" in lowered,
        size=max(0, int(size or 0)),
        has_attachments=has_attachments,
    )


def parse_raw_message(raw: bytes) -> ParsedBody:
    if len(raw) > MAX_BODY_CACHE_BYTES:
        raise ValueError("邮件内容过大，暂时无法在应用内打开。")
    message = BytesParser(policy=policy.default).parsebytes(raw)
    html_candidates: list[str] = []
    plain_candidates: list[str] = []
    attachments: list[dict[str, Any]] = []
    inline_images: list[dict[str, Any]] = []
    attachment_index = 0

    for info in iter_mime_parts(message):
        part = info.part
        disposition = (part.get_content_disposition() or "").lower()
        filename_raw = part.get_filename()
        filename = _safe_filename(filename_raw, "") if filename_raw else ""
        content_type = part.get_content_type()
        cid = clean_header_value(part.get("Content-ID")).strip().strip("<>")
        # Many clients mark CID images as "attachment" even when they are
        # embedded in the HTML. A Content-ID plus an image type is the useful
        # signal here; otherwise the same image would appear twice or break.
        is_inline_image = content_type.startswith("image/") and bool(cid)
        if is_inline_image:
            data = _part_payload(part)
            if data:
                # Keep the cid reference in the HTML and hand the bytes to the
                # caller, which stores them on disk next to the raw message.
                inline_images.append(
                    {
                        "part": info.number,
                        "cid": cid,
                        "content_type": content_type,
                        "size": len(data),
                        "data": data,
                    }
                )
            continue
        if filename or disposition == "attachment" or content_type == "message/rfc822":
            attachment_index += 1
            attachments.append(
                {
                    "index": len(attachments),
                    "part": info.number,
                    "filename": filename or f"附件-{attachment_index}",
                    "content_type": content_type,
                    "size": _part_size(part),
                }
            )
            continue
        if content_type == "text/html":
            html_candidates.append(_decode_part_text(part))
        elif content_type == "text/plain":
            plain_candidates.append(_decode_part_text(part))

    body_text = normalize_text(
        "\n\n".join(part.strip() for part in plain_candidates if part.strip())
    )
    html_body = next(
        (candidate for candidate in html_candidates if candidate.strip()), ""
    )
    if html_body:
        remote_images = bool(
            REMOTE_IMG_RE.search(html_body) or REMOTE_CSS_URL_RE.search(html_body)
        )
        sanitized = sanitize_html(html_body)
        body_html: str | None = sanitized or None
        if not body_text:
            body_text = html_to_text(sanitized)
    else:
        body_html = None
        remote_images = False
        if not body_text:
            body_text = "(此邮件没有可显示的文本内容)"

    snippet = make_snippet(body_text)
    return ParsedBody(
        body_html=body_html,
        body_text=body_text,
        attachments=attachments,
        inline_images=inline_images,
        snippet=snippet,
        remote_images=remote_images,
        has_attachments=bool(attachments),
    )


def _part_at(raw: bytes, part_number: str) -> Message | None:
    """Return the MIME part with the given IMAP part number, if present."""
    message = BytesParser(policy=policy.default).parsebytes(raw)
    for info in iter_mime_parts(message):
        if info.number == part_number:
            return info.part
    return None


def attachment_payload(raw: bytes, part_number: str) -> bytes:
    """Extract one attachment by its IMAP part number without rebuilding the
    full attachment list. Falls back to the whole-message parse result."""
    part = _part_at(raw, part_number)
    if part is None:
        raise IndexError("附件不存在")
    return _part_payload(part)


def inline_payload(raw: bytes, part_number: str) -> bytes:
    part = _part_at(raw, part_number)
    if part is None:
        raise IndexError("内嵌图片不存在")
    return _part_payload(part)


def attachment_from_raw(raw: bytes, index: int) -> tuple[dict[str, Any], bytes]:
    message = BytesParser(policy=policy.default).parsebytes(raw)
    attachments: list[tuple[dict[str, Any], Message]] = []
    attachment_index = 0
    for info in iter_mime_parts(message):
        part = info.part
        disposition = (part.get_content_disposition() or "").lower()
        filename_raw = part.get_filename()
        content_type = part.get_content_type()
        cid = clean_header_value(part.get("Content-ID")).strip().strip("<>")
        is_inline_image = content_type.startswith("image/") and bool(cid)
        if is_inline_image:
            continue
        if (
            filename_raw
            or disposition == "attachment"
            or content_type == "message/rfc822"
        ):
            attachment_index += 1
            filename = _safe_filename(filename_raw, f"附件-{attachment_index}")
            meta = {
                "index": len(attachments),
                "part": info.number,
                "filename": filename,
                "content_type": content_type,
                "size": _part_size(part),
            }
            attachments.append((meta, part))
    if index < 0 or index >= len(attachments):
        raise IndexError("附件不存在")
    meta, part = attachments[index]
    return meta, _part_payload(part)


def decode_json_list(value: str | None) -> list[dict[str, str]]:
    try:
        parsed = json.loads(value or "[]")
    except json.JSONDecodeError:
        return []
    return parsed if isinstance(parsed, list) else []
