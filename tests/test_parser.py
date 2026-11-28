from __future__ import annotations

from email import policy
from email.message import EmailMessage
from email.utils import formataddr

from app.mail import parser


def build_raw_message() -> bytes:
    msg = EmailMessage(policy=policy.default)
    msg["From"] = formataddr(("周予安", "yuan.zhou@example.com"))
    msg["To"] = formataddr(("林默", "lin@example.com"))
    msg["Cc"] = "cc@example.com"
    msg["Subject"] = "秋季品牌册的最后一版排版"
    msg["Message-ID"] = "<source@example.com>"
    msg["References"] = "<root@example.com>"
    msg["Date"] = "Thu, 26 Nov 2026 14:53:00 +0800"
    msg.set_content("这是纯文本正文。\n第二行。")
    msg.add_alternative(
        """<html><body>
        <p>HTML 正文 <strong>加粗</strong></p>
        <img src="https://tracker.example.com/pixel.png" alt="pixel">
        <img src="cid:inline-logo" alt="logo">
        <script>alert('xss')</script>
        <a href="javascript:alert(1)">bad link</a>
        </body></html>""",
        subtype="html",
    )
    logo = b"\x89PNG\r\n\x1a\nfake"
    msg.get_payload()[1].add_related(
        logo, maintype="image", subtype="png", cid="<inline-logo>", filename="logo.png"
    )
    msg.add_attachment(
        b"attachment contents",
        maintype="application",
        subtype="pdf",
        filename="说明.pdf",
    )
    return msg.as_bytes()


def test_parse_raw_message_html_sanitization_and_attachments():
    result = parser.parse_raw_message(build_raw_message())
    assert result.body_html is not None
    assert "<script" not in result.body_html.lower()
    assert "javascript:" not in result.body_html.lower()
    # Inline images stay as cid references and are handed to the caller as
    # bytes so they can be stored outside the database.
    assert "cid:inline-logo" in result.body_html
    assert "data:image/png;base64," not in result.body_html
    assert len(result.inline_images) == 1
    inline = result.inline_images[0]
    assert inline["cid"] == "inline-logo"
    assert inline["content_type"] == "image/png"
    assert inline["data"].startswith(b"\x89PNG")
    assert result.remote_images is True
    assert len(result.attachments) == 1
    assert result.attachments[0]["filename"] == "说明.pdf"
    assert result.attachments[0]["content_type"] == "application/pdf"
    assert result.attachments[0]["part"] == "2"
    assert "这是纯文本正文" in result.body_text
    assert result.has_attachments is True


def test_attachment_payload_by_part_number():
    raw = build_raw_message()
    assert parser.attachment_payload(raw, "2") == b"attachment contents"
    try:
        parser.attachment_payload(raw, "99")
    except IndexError:
        pass
    else:
        raise AssertionError("expected IndexError")


def test_extract_attachment():
    raw = build_raw_message()
    meta, data = parser.attachment_from_raw(raw, 0)
    assert meta["filename"] == "说明.pdf"
    assert data == b"attachment contents"
    try:
        parser.attachment_from_raw(raw, 99)
    except IndexError:
        pass
    else:
        raise AssertionError("expected IndexError")


def test_parse_summary():
    header_bytes = (
        b"From: =?UTF-8?B?5ZGo5LqI5a6J?= <yuan@example.com>\r\n"
        b"To: Lin <lin@example.com>\r\n"
        b"Subject: =?UTF-8?B?5rWL6K+V5Li76aKY?=\r\n"
        b"Message-ID: <abc@example.com>\r\n"
        b"In-Reply-To: <parent@example.com>\r\n"
        b"References: <root@example.com> <parent@example.com>\r\n"
        b"Date: Thu, 26 Nov 2026 10:00:00 +0800\r\n"
        b"\r\n"
    )
    summary = parser.parse_summary(
        header_bytes,
        flags=[b"\\Seen", b"\\Flagged"],
        internal_date=None,
        size=1234,
        bodystructure=(
            (b"TEXT", b"PLAIN", (b"CHARSET", b"UTF-8"), None, None, b"7BIT", 10, 1),
            (b"APPLICATION", b"PDF", (b"NAME", b"a.pdf"), None, None, b"BASE64", 400),
            b"MIXED",
        ),
    )
    assert summary.subject == "测试主题"
    assert summary.from_[0] == {"name": "周予安", "email": "yuan@example.com"}
    assert summary.message_id == "<abc@example.com>"
    assert summary.in_reply_to == "<parent@example.com>"
    assert summary.is_seen is True
    assert summary.is_flagged is True
    assert summary.has_attachments is True
    assert summary.size == 1234
    assert summary.date_ts > 0


def test_sanitizer_blocks_dangerous_urls_and_scripts():
    cleaned = parser.sanitize_html(
        '<p onclick="alert(1)">ok</p><script>alert(1)</script>'
        '<a href="javascript:alert(2)">bad</a>'
        '<a href="https://example.com">good</a>'
        '<iframe src="https://example.com"></iframe>'
    )
    assert "script" not in cleaned.lower()
    assert "javascript:" not in cleaned.lower()
    assert "iframe" not in cleaned.lower()
    assert 'href="https://example.com"' in cleaned
    assert ">ok<" in cleaned


def test_html_to_text_and_snippet():
    text = parser.html_to_text(
        "<p>你好&nbsp;世界</p><p>第二段</p><script>ignore</script>"
    )
    assert "你好" in text
    assert "第二段" in text
    assert "ignore" not in text
    snippet = parser.make_snippet("  " + "a" * 200 + "  ")
    assert len(snippet) <= 181
    assert snippet.endswith("…")


def test_parse_recipients_handles_names_and_semicolons():
    from app.mail.smtp import parse_recipients

    recipients = parse_recipients("周予安 <yuan@example.com>；Lin <lin@example.com>")
    assert recipients == [
        ("周予安", "yuan@example.com"),
        ("Lin", "lin@example.com"),
    ]


def test_build_message_threading_and_bcc():
    from app.mail.smtp import build_message

    account = {
        "email": "lin@example.com",
        "display_name": "林默",
        "signature": "",
    }
    original = {
        "subject": "原主题",
        "message_id": "<source@example.com>",
        "references_header": "<root@example.com>",
    }
    msg, sender, recipients = build_message(
        account,
        to=[("周予安", "yuan@example.com")],
        cc=[],
        bcc=[("密送", "bcc@example.com")],
        subject="Re: 原主题",
        text="收到。",
        attachments=[("说明.txt", "text/plain", b"hello")],
        reply_to_message=original,
    )
    assert sender == "lin@example.com"
    assert recipients == ["yuan@example.com", "bcc@example.com"]
    assert msg["In-Reply-To"] == "<source@example.com>"
    assert "<root@example.com> <source@example.com>" in msg["References"]
    assert msg["Bcc"] is None
    assert msg.get_content_type() == "multipart/mixed"

    parts = list(msg.iter_attachments())
    assert parts[0].get_filename() == "说明.txt"
    assert parts[0].get_payload(decode=True) == b"hello"


def test_text_to_html_escapes_and_linkifies():
    from app.mail.smtp import text_to_html

    html = text_to_html("hello <b>world</b>\nhttps://example.com/x?q=1&b=2")
    assert "&lt;b&gt;" in html
    assert 'href="https://example.com/x?q=1&amp;b=2"' in html
    assert "world" in html
