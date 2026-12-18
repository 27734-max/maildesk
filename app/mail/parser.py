from __future__ import annotations

import base64
import binascii
import codecs
import html as html_module
import json
import logging
import quopri
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email import policy
from email.feedparser import BytesFeedParser
from email.header import decode_header, make_header
from email.message import Message
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import unquote

import nh3

from app.config import MAX_BODY_CACHE_BYTES

ADDRESS_HEADERS = ("From", "To", "Cc", "Reply-To")
logger = logging.getLogger("maildesk.parser")


MAX_MIME_DEPTH = 40
MAX_MIME_PARTS = 1000
MAX_STYLESHEET_CHARS = 256 * 1024
MAX_CSS_DEPTH = 16


class _LimitedMimeParser(BytesFeedParser):
    """Stop before the stdlib's recursive MIME parser exhausts its stack."""

    def __init__(self) -> None:
        self._parts_seen = 0
        super().__init__(policy=policy.default)

    def _new_message(self) -> None:
        # BytesFeedParser creates a message before descending into each part.
        # Checking its active stack here bounds work during parsing, rather
        # than walking an already allocated, potentially hostile MIME tree.
        if len(self._msgstack) >= MAX_MIME_DEPTH or self._parts_seen >= MAX_MIME_PARTS:
            raise ValueError("邮件 MIME 结构过于复杂，无法安全解析。")
        self._parts_seen += 1
        super()._new_message()


def _parse_mime_message(raw: bytes) -> Message:
    if len(raw) > MAX_BODY_CACHE_BYTES:
        raise ValueError("邮件内容过大，暂时无法在应用内解析。")
    feed = _LimitedMimeParser()
    feed.feed(raw)
    return feed.close()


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
    BLOCK_TAGS = frozenset({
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
    })
    SKIP_TAGS = frozenset({"script", "style", "head", "title", "noscript"})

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
    except (ValueError, TypeError, AssertionError):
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
            except (ValueError, TypeError, LookupError):
                part = None
            if part is not None and part.get_content_maintype() == "text":
                try:
                    content = part.get_content()
                    if isinstance(content, str):
                        if part.get_content_type() == "text/html":
                            return make_snippet(html_to_text(content))
                        return make_snippet(content)
                except (ValueError, TypeError, LookupError, KeyError):
                    logger.debug("Could not decode partial text MIME block", exc_info=True)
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
    except (ValueError, TypeError, LookupError, KeyError):
        return ""
    return ""


# ---------------------------------------------------------------------------
# BODYSTRUCTURE
# ---------------------------------------------------------------------------


def bodystructure_has_attachment(structure: Any) -> bool:
    """Best-effort attachment detection from an IMAP BODYSTRUCTURE response."""
    try:
        return bool(_scan_bodystructure(structure, budget=[MAX_MIME_PARTS]))
    except (ValueError, TypeError, IndexError, KeyError):
        return False


def _param_value(params: Any, key: bytes) -> bytes | None:
    if not params:
        return None
    if (
        isinstance(params, tuple)
        and len(params) % 2 == 0
        and all(isinstance(params[i], (bytes, str)) for i in range(0, len(params), 2))
    ):
        pairs = zip(params[0::2], params[1::2], strict=False)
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


def _scan_bodystructure(
    part: Any, depth: int = 0, budget: list[int] | None = None
) -> bool:
    if budget is None:
        budget = [MAX_MIME_PARTS]
    if depth >= MAX_MIME_DEPTH or budget[0] <= 0:
        return False
    budget[0] -= 1
    if not isinstance(part, (tuple, list)) or not part:
        return False
    if isinstance(part[0], (tuple, list)):
        for child in part:
            if not isinstance(child, (tuple, list)):
                break
            if _scan_bodystructure(child, depth + 1, budget):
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
    return bool((filename or disp_filename) and disp_type != "inline")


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

_CSS_COMMENT_RE = re.compile(r"/\*.*?(?:\*/|$)", re.DOTALL)
_CSS_HEX_ESCAPE_RE = re.compile(r"\\([0-9a-fA-F]{1,6})\s?")
_CSS_SIMPLE_ESCAPE_RE = re.compile(r"\\([^0-9a-fA-F\r\n])")
_CSS_URL_RE = re.compile(r"""(?is)url\(\s*(?:"([^"]*)"|'([^']*)'|([^)]*))\s*\)""")
_CSS_IMAGE_SET_RE = re.compile(r"""(?is)(?:-webkit-)?image-set\(""")
_CSS_STYLE_TAG_RE = re.compile(r"(?is)(<style\b[^>]*>)(.*?)(</style>)")
_CSS_STYLE_ATTR_RE = re.compile(
    r"""(?is)(\sstyle\s*=\s*)(?:"([^"]*)"|'([^']*)')"""
)
_CSS_FORBIDDEN_PROPS = {"behavior", "-moz-binding", "binding"}
_CSS_FORBIDDEN_VALUE_TOKENS = (
    "expression(",
    "javascript:",
    "vbscript:",
    "@import",
    "-moz-binding",
    "behavior:",
)
_CSS_SAFE_DATA_IMG_RE = re.compile(
    r"(?i)^data:image/(?:png|jpe?g|gif|webp|bmp)(?:;charset=[^;,]+)?;base64,"
)
_CSS_ROOT_SELECTOR_RE = re.compile(
    r"(?i)^(?:(?::root|html|body)(?=$|[\s>+~.#:\[])(?:\s*(?:>|\+|~)?\s*)?)+"
)
_CID_REF_RE = re.compile(r"""cid:([^"'\s<>()]+)""", re.IGNORECASE)


def _decode_css_escapes(text: str) -> str:
    def _hex_sub(match: re.Match[str]) -> str:
        try:
            codepoint = int(match.group(1), 16)
            if 0 < codepoint <= 0x10FFFF:
                return chr(codepoint)
        except ValueError:
            pass
        return ""

    decoded = _CSS_HEX_ESCAPE_RE.sub(_hex_sub, text)
    return _CSS_SIMPLE_ESCAPE_RE.sub(r"\1", decoded)


def _strip_css_comments(css: str) -> str:
    return _CSS_COMMENT_RE.sub("", css)


def _is_safe_css_url(raw_url: str, *, allow_remote: bool) -> bool:
    cleaned = _decode_css_escapes((raw_url or "").strip()).strip().strip("\"'")
    # Remove ASCII control characters and whitespace used in scheme obfuscation.
    compact = re.sub(r"[\x00-\x20]+", "", cleaned).lower()
    if not compact:
        return False
    if compact.startswith(("javascript:", "vbscript:", "file:", "about:", "blob:")):
        return False
    if compact.startswith("cid:"):
        return True
    if compact.startswith("data:"):
        return bool(_CSS_SAFE_DATA_IMG_RE.match(compact))
    if compact.startswith(("http://", "https://", "//")):
        return allow_remote
    # Unknown schemes (e.g. ftp:, gopher:) are rejected.
    if re.match(r"^[a-z][a-z0-9+.-]*:", compact):
        return False
    return False


def _split_css_tokens(text: str, delimiter: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    quote_char: str | None = None
    escaped = False
    for ch in text:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\":
            buf.append(ch)
            escaped = True
            continue
        if quote_char is not None:
            buf.append(ch)
            if ch == quote_char:
                quote_char = None
            continue
        if ch in ("'", '"'):
            quote_char = ch
            buf.append(ch)
            continue
        if ch in ("(", "["):
            depth += 1
            buf.append(ch)
            continue
        if ch in (")", "]"):
            depth = max(0, depth - 1)
            buf.append(ch)
            continue
        if ch == delimiter and depth == 0:
            parts.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    if buf:
        parts.append("".join(buf))
    return parts


def _sanitize_css_declarations(decls: str, *, allow_remote: bool = True) -> str:
    cleaned_decls = _strip_css_comments(decls or "")
    kept: list[str] = []
    for item in _split_css_tokens(cleaned_decls, ";"):
        item = item.strip()
        if not item or ":" not in item:
            continue
        prop_raw, val_raw = item.split(":", 1)
        prop = prop_raw.strip()
        val = val_raw.strip()
        if not prop or not val:
            continue
        prop_norm = re.sub(r"[\x00-\x20]+", "", _decode_css_escapes(prop)).lower()
        if not re.fullmatch(r"-?[a-z][a-z0-9-]*", prop_norm):
            continue
        if prop_norm in _CSS_FORBIDDEN_PROPS:
            continue
        val_decoded = _decode_css_escapes(val)
        val_compact = re.sub(r"[\x00-\x20]+", "", val_decoded).lower()
        if any(token in val_compact for token in _CSS_FORBIDDEN_VALUE_TOKENS):
            continue
        if prop_norm == "position":
            pos_val = val_decoded.split("!", 1)[0].strip().lower()
            if pos_val in {"fixed", "sticky"}:
                continue
        # Validate every url(...) inside the property value.
        urls = list(_CSS_URL_RE.finditer(val_decoded))
        if any(
            not _is_safe_css_url(
                m.group(1) or m.group(2) or m.group(3) or "", allow_remote=allow_remote
            )
            for m in urls
        ):
            continue
        if _CSS_IMAGE_SET_RE.search(val_decoded):
            # image-set accepts bare string URLs. Drop it rather than allowing
            # unvalidated relative paths to reach the local application.
            continue
        kept.append(f"{prop_norm}: {val}")
    return "; ".join(kept)


def _scope_selector_list(selector_text: str, scope: str) -> str:
    scoped: list[str] = []
    scope_prefix_re = re.compile(
        rf"^{re.escape(scope)}(?=$|[\s>+~.#:\[])", re.IGNORECASE
    )
    for raw_sel in _split_css_tokens(selector_text, ","):
        sel = raw_sel.strip()
        if not sel or sel.startswith("@"):
            continue
        if scope_prefix_re.match(sel):
            scoped.append(sel)
            continue
        if _CSS_ROOT_SELECTOR_RE.match(sel):
            rewritten = _CSS_ROOT_SELECTOR_RE.sub(f"{scope} ", sel, count=1).strip()
            # Keep pseudo/class attachments on body/html clean (e.g. body.dark -> .maildesk-body.dark).
            if re.match(r"(?i)^(?::root|html|body)([.#:\[])", sel):
                rewritten = re.sub(
                    r"(?i)^(?::root|html|body)", scope, sel, count=1
                ).strip()
            scoped.append(rewritten or scope)
        else:
            scoped.append(f"{scope} {sel}")
    return ", ".join(scoped)


def _find_matching_brace(text: str, open_pos: int) -> int:
    depth = 0
    quote_char: str | None = None
    escaped = False
    i = open_pos
    n = len(text)
    while i < n:
        ch = text[i]
        if escaped:
            escaped = False
            i += 1
            continue
        if ch == "\\":
            escaped = True
            i += 1
            continue
        if quote_char is not None:
            if ch == quote_char:
                quote_char = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote_char = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n - 1


def _find_semicolon_or_brace(text: str, start: int) -> tuple[int, str]:
    quote_char: str | None = None
    escaped = False
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if escaped:
            escaped = False
            i += 1
            continue
        if ch == "\\":
            escaped = True
            i += 1
            continue
        if quote_char is not None:
            if ch == quote_char:
                quote_char = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote_char = ch
        elif ch in (";", "{"):
            return i, ch
        i += 1
    return n, ""


def sanitize_stylesheet(
    css: str,
    *,
    allow_remote: bool = True,
    scope: str | None = ".maildesk-body",
    _depth: int = 0,
) -> str:
    """Strip dangerous CSS constructs and scope selectors to the email container."""
    if len(css) > MAX_STYLESHEET_CHARS or _depth >= MAX_CSS_DEPTH:
        return ""
    text = _strip_css_comments(css or "")
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        while i < n and text[i] in " \t\r\n;}":
            i += 1
        if i >= n:
            break
        pos, ch = _find_semicolon_or_brace(text, i)
        prelude = text[i:pos].strip()
        if not ch:
            break
        if ch == ";":
            # Drop all top-level statement at-rules (@import, @charset, @namespace).
            i = pos + 1
            continue
        # ch == "{"
        end = _find_matching_brace(text, pos)
        inner = text[pos + 1 : end]
        i = end + 1
        if not prelude:
            continue
        prelude_norm = _decode_css_escapes(prelude).strip().lower()
        if prelude_norm.startswith("@"):
            at_name = prelude_norm.split(None, 1)[0].split("(", 1)[0]
            if at_name in {"@import", "@charset", "@namespace", "@document", "@page"}:
                continue
            if at_name in {"@media", "@supports", "@layer", "@container"}:
                cleaned_inner = sanitize_stylesheet(
                    inner, allow_remote=allow_remote, scope=scope, _depth=_depth + 1
                )
                if cleaned_inner:
                    out.append(f"{prelude} {{\n{cleaned_inner}\n}}")
                continue
            if at_name in {"@keyframes", "@-webkit-keyframes"}:
                cleaned_inner = sanitize_stylesheet(
                    inner, allow_remote=allow_remote, scope=None, _depth=_depth + 1
                )
                if cleaned_inner:
                    out.append(f"{prelude} {{\n{cleaned_inner}\n}}")
                continue
            if at_name == "@font-face":
                cleaned_decls = _sanitize_css_declarations(
                    inner, allow_remote=allow_remote
                )
                if cleaned_decls:
                    out.append(f"@font-face {{ {cleaned_decls} }}")
                continue
            continue
        cleaned_decls = _sanitize_css_declarations(inner, allow_remote=allow_remote)
        if not cleaned_decls:
            continue
        selector = _scope_selector_list(prelude, scope) if scope else prelude
        if selector:
            out.append(f"{selector} {{ {cleaned_decls} }}")
    result = "\n".join(out)
    # Prevent breaking out of <style> blocks via crafted CSS strings.
    result = re.sub(r"(?i)</style", "<\\/style", result)
    return result.strip()


def sanitize_inline_style(
    value: str, *, allow_remote: bool = True
) -> str | None:
    cleaned = _sanitize_css_declarations(value, allow_remote=allow_remote)
    return cleaned or None


def sanitize_email_styles(
    html: str, *, allow_remote: bool = True, scope: str | None = ".maildesk-body"
) -> str:
    """Sanitize <style> blocks and inline style attributes in email HTML."""
    if not html:
        return ""

    def _clean_style_tag(match: re.Match[str]) -> str:
        cleaned = sanitize_stylesheet(
            match.group(2), allow_remote=allow_remote, scope=scope
        )
        if not cleaned:
            return ""
        return f"<style>{cleaned}</style>"

    def _clean_style_attr(match: re.Match[str]) -> str:
        raw_val = match.group(2) if match.group(2) is not None else (match.group(3) or "")
        unescaped = html_module.unescape(raw_val)
        cleaned = sanitize_inline_style(unescaped, allow_remote=allow_remote)
        if not cleaned:
            return ""
        return f' style="{html_module.escape(cleaned, quote=True)}"'

    result = _CSS_STYLE_TAG_RE.sub(_clean_style_tag, html)
    result = _CSS_STYLE_ATTR_RE.sub(_clean_style_attr, result)
    return result


def _referenced_cids(html_body: str) -> set[str]:
    if not html_body:
        return set()
    refs: set[str] = set()
    for match in _CID_REF_RE.finditer(html_body):
        raw = match.group(1).strip()
        if not raw:
            continue
        refs.add(raw.casefold())
        refs.add(unquote(raw).casefold())
    return refs


def _cid_is_referenced(cid: str, refs: set[str]) -> bool:
    if not cid or not refs:
        return False
    norm = cid.strip().casefold()
    return norm in refs or unquote(norm) in refs


def _attribute_filter(
    tag: str, attr: str, value: str, *, allow_remote: bool = True
) -> str | None:
    lower = (value or "").strip().lower()
    if (
        tag == "a"
        and attr == "href"
        and lower.startswith(("data:", "javascript:", "vbscript:"))
    ):
        return None
    if attr == "target":
        return None
    if tag == "img" and attr == "src":
        # Relative paths resolve against the privileged application origin.
        # Only CID images (rewritten after sanitization), raster data images,
        # and explicitly enabled absolute web images may load automatically.
        if lower.startswith("cid:"):
            return value
        if _CSS_SAFE_DATA_IMG_RE.match(lower):
            return value
        if allow_remote and lower.startswith(("http://", "https://", "//")):
            return value
        return None
    if attr == "id":
        # Avoid IDs from the email interfering with the host document.
        return None
    if attr == "style":
        return sanitize_inline_style(value, allow_remote=allow_remote)
    return value


def has_remote_images(html: str | None) -> bool:
    if not html:
        return False
    return bool(REMOTE_IMG_RE.search(html) or REMOTE_CSS_URL_RE.search(html))


def sanitize_html(html: str, *, allow_remote: bool = True) -> str:
    try:
        cleaned = nh3.clean(
            html,
            tags=ALLOWED_TAGS,
            attributes=ALLOWED_ATTRS,
            attribute_filter=lambda tag, attr, value: _attribute_filter(
                tag, attr, value, allow_remote=allow_remote
            ),
            clean_content_tags=CLEAN_CONTENT_TAGS,
            url_schemes={"http", "https", "mailto", "tel", "data", "cid"},
            link_rel="noopener noreferrer nofollow",
            strip_comments=True,
        )
        cleaned = sanitize_email_styles(cleaned, allow_remote=allow_remote)
    except (ValueError, TypeError, RuntimeError):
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
    message = _parse_mime_message(raw)
    html_candidates: list[str] = []
    plain_candidates: list[str] = []
    part_entries: list[tuple[PartInfo, str, str, str, str]] = []

    for info in iter_mime_parts(message):
        part = info.part
        disposition = (part.get_content_disposition() or "").lower()
        filename_raw = part.get_filename()
        filename = _safe_filename(filename_raw, "") if filename_raw else ""
        content_type = part.get_content_type()
        cid = clean_header_value(part.get("Content-ID")).strip().strip("<>")
        if (
            not filename
            and disposition != "attachment"
            and content_type == "text/html"
            and not cid
        ):
            html_candidates.append(_decode_part_text(part))
        elif (
            not filename
            and disposition != "attachment"
            and content_type == "text/plain"
            and not cid
        ):
            plain_candidates.append(_decode_part_text(part))
        else:
            part_entries.append((info, disposition, filename, content_type, cid))

    body_text = normalize_text(
        "\n\n".join(part.strip() for part in plain_candidates if part.strip())
    )
    html_body = next(
        (candidate for candidate in html_candidates if candidate.strip()), ""
    )
    cid_refs = _referenced_cids(html_body)

    attachments: list[dict[str, Any]] = []
    inline_images: list[dict[str, Any]] = []
    attachment_index = 0

    for info, disposition, filename, content_type, cid in part_entries:
        part = info.part
        # Only treat an image with a Content-ID as an inline image when the
        # HTML body actually references it via `cid:`. Unreferenced CID images
        # (or images in plain-text-only mail) stay downloadable as attachments.
        is_referenced_inline = (
            content_type.startswith("image/")
            and bool(cid)
            and _cid_is_referenced(cid, cid_refs)
        )
        if is_referenced_inline:
            data = _part_payload(part)
            if data:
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
        if (
            filename
            or disposition == "attachment"
            or content_type == "message/rfc822"
            or (content_type.startswith("image/") and bool(cid))
        ):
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
    message = _parse_mime_message(raw)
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


def attachment_from_raw(raw: bytes, index: int) -> tuple[dict[str, Any], bytes]:
    message = _parse_mime_message(raw)
    parts = list(iter_mime_parts(message))
    html_body = ""
    for info in parts:
        part = info.part
        disposition = (part.get_content_disposition() or "").lower()
        if (
            not part.get_filename()
            and disposition != "attachment"
            and part.get_content_type() == "text/html"
        ):
            candidate = _decode_part_text(part)
            if candidate.strip():
                html_body = candidate
                break
    cid_refs = _referenced_cids(html_body)

    attachments: list[tuple[dict[str, Any], Message]] = []
    attachment_index = 0
    for info in parts:
        part = info.part
        disposition = (part.get_content_disposition() or "").lower()
        filename_raw = part.get_filename()
        content_type = part.get_content_type()
        cid = clean_header_value(part.get("Content-ID")).strip().strip("<>")
        is_referenced_inline = (
            content_type.startswith("image/")
            and bool(cid)
            and _cid_is_referenced(cid, cid_refs)
        )
        if is_referenced_inline:
            continue
        if (
            filename_raw
            or disposition == "attachment"
            or content_type == "message/rfc822"
            or (content_type.startswith("image/") and bool(cid))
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
