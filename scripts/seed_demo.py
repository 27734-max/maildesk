r"""Create a throwaway demo database for UI checks and screenshots.

Usage:
    $env:MAILDESK_DATA_DIR = (Join-Path $PWD "data-demo")
    .venv\Scripts\python.exe scripts\seed_demo.py

This file never contains real credentials and is not used by the application.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("MAILDESK_DATA_DIR", str(PROJECT_ROOT / "data-demo"))

from app import db  # isort: skip
from app.config import DATA_DIR  # isort: skip
from app.security import encrypt_json  # isort: skip


DEMO_SENTINEL = ".maildesk-demo"


def _is_demo_data_dir(path: Path) -> bool:
    """True only for directories this script is allowed to wipe.

    The data directory can be overridden with MAILDESK_DATA_DIR, which is also
    how the real application points at a user's mailbox store. Deleting that
    directory would destroy credentials and cached mail, so the reset below
    refuses anything that is not obviously a throwaway demo directory.
    """
    if (path / DEMO_SENTINEL).exists():
        return True
    name = path.name.lower()
    return name == "data-demo" or name.startswith("data-demo")


def reset() -> None:
    if DATA_DIR.exists() and not _is_demo_data_dir(DATA_DIR):
        raise SystemExit(
            f"拒绝重置：{DATA_DIR} 看起来不是演示数据目录。\n"
            "请把 MAILDESK_DATA_DIR 指向 data-demo 之类的专用目录，"
            "或先确认该目录可以被安全删除。"
        )
    if DATA_DIR.exists():
        shutil.rmtree(DATA_DIR, ignore_errors=True)
    db.init_db()
    with contextlib.suppress(OSError):
        (DATA_DIR / DEMO_SENTINEL).write_text("MailDesk demo data\n", encoding="utf-8")


def ago(days: int = 0, hours: int = 0, minutes: int = 0) -> int:
    return int(
        (
            datetime.now(UTC)
            - timedelta(days=days, hours=hours, minutes=minutes)
        ).timestamp()
    )


def inline_svg() -> str:
    svg = """<svg xmlns="http://www.w3.org/2000/svg" width="520" height="150" viewBox="0 0 520 150"><rect width="520" height="150" rx="14" fill="#e7f0e8"/><circle cx="70" cy="75" r="34" fill="#0e6b5b"/><path d="M55 75h30M70 60v30" stroke="#f4ead4" stroke-width="4" stroke-linecap="round"/><text x="125" y="70" font-family="Segoe UI, sans-serif" font-size="24" fill="#213b31" font-weight="700">MailDesk</text><text x="125" y="99" font-family="Segoe UI, sans-serif" font-size="14" fill="#607569">把邮件留在这台电脑上。</text></svg>"""
    import base64

    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def make_body_html(
    kicker: str, heading: str, paragraphs: list[str], image: bool = False
) -> str:
    image_html = (
        f'<img src="{inline_svg()}" alt="MailDesk" style="width:100%;max-width:520px;border-radius:14px;margin:18px 0;">'
        if image
        else ""
    )
    body = "".join(
        f'<p style="margin:0 0 13px;line-height:1.8;color:#35453d;">{p}</p>'
        for p in paragraphs
    )
    return f"""<div style="font-family:'Segoe UI','Microsoft YaHei UI',Arial,sans-serif;max-width:640px;">
<div style="font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:#0e6b5b;font-weight:700;margin-bottom:8px;">{kicker}</div>
<h2 style="font-family:Georgia,'Songti SC',serif;font-size:25px;line-height:1.35;color:#1e2d26;margin:0 0 16px;">{heading}</h2>
{image_html}
{body}
<div style="margin-top:22px;padding-top:15px;border-top:1px solid #e7e1d5;color:#8b968f;font-size:11px;line-height:1.7;">这封邮件来自 MailDesk 演示数据，仅用于界面预览。</div>
</div>"""


def add_account(spec: dict) -> dict:
    account = db.create_account(
        {
            "provider": spec["provider"],
            "email": spec["email"],
            "display_name": spec["name"],
            "color": spec["color"],
            "auth_type": spec["auth_type"],
            "secret_enc": encrypt_json(
                {"password": "demo"}
                if spec["auth_type"] == "password"
                else {
                    "access_token": "demo",
                    "refresh_token": "demo",
                    "expires_at": int(time.time()) + 3600,
                    "provider": "google"
                    if spec["provider"] == "gmail"
                    else "microsoft",
                    "client_id": "demo",
                    "client_secret": "",
                    "tenant": "common",
                }
            ),
            "imap_host": "imap.example.com",
            "imap_port": 993,
            "imap_ssl": True,
            "smtp_host": "smtp.example.com",
            "smtp_port": 465,
            "smtp_security": "ssl",
            "username": spec["email"],
            "save_sent": False,
            "signature": spec.get("signature", ""),
        }
    )
    return account


FOLDERS = [
    ("INBOX", "inbox"),
    ("Sent", "sent"),
    ("Drafts", "drafts"),
    ("Archive", "archive"),
    ("Junk", "junk"),
    ("Trash", "trash"),
    ("Projects", None),
    ("Receipts", None),
]


def seed_folders(account_id: str) -> None:
    folders = [
        {
            "name": name,
            "delimiter": "/",
            "flags": [f"\\{special.title()}"] if special else [],
            "special_use": special,
            "selectable": True,
        }
        for name, special in FOLDERS
    ]
    db.replace_folders(account_id, folders)
    for name, _special in FOLDERS:
        db.set_folder_uidvalidity(account_id, name, 1)


def add_message(
    account_id: str,
    *,
    folder: str,
    uid: int,
    sender: tuple[str, str],
    subject: str,
    body: str,
    body_text: str,
    seen: bool,
    flagged: bool,
    date_ts: int,
    attachments: list[dict] | None = None,
    recipients: list[tuple[str, str]] | None = None,
    remote_images: bool = False,
) -> None:
    message_id = f"<demo-{account_id[:5]}-{folder.lower()}-{uid}@maildesk.local>"
    local_id = db.message_local_id(account_id, folder, 1, uid)
    account = db.get_account(account_id)
    my_address = account["email"] if account else "me@example.com"
    flags = []
    if seen:
        flags.append("\\Seen")
    if flagged:
        flags.append("\\Flagged")
    db.upsert_messages(
        [
            {
                "id": local_id,
                "account_id": account_id,
                "folder": folder,
                "uid": uid,
                "uidvalidity": 1,
                "message_id": message_id,
                "in_reply_to": None,
                "references_header": None,
                "subject": subject,
                "from": [{"name": sender[0], "email": sender[1]}],
                "to": [
                    {
                        "name": account["display_name"] if account else "林默",
                        "email": my_address,
                    }
                ],
                "cc": [],
                "reply_to": [],
                "date_ts": date_ts,
                "internal_date_ts": date_ts,
                "snippet": body_text[:180],
                "flags": flags,
                "is_seen": seen,
                "is_flagged": flagged,
                "is_answered": False,
                "size": len(body),
                "has_attachments": bool(attachments),
            }
        ]
    )
    attachments = attachments or []
    if attachments:
        for index, item in enumerate(attachments):
            item["index"] = index
    db.save_message_body(
        local_id,
        body_html=body,
        body_text=body_text,
        attachments=attachments,
        snippet=body_text[:180],
        has_attachments=bool(attachments),
        raw_path=None,
    )


def main() -> None:
    print(f"Demo data directory: {DATA_DIR}")
    reset()
    accounts = [
        add_account(
            {
                "provider": "gmail",
                "email": "lin.mo@gmail.com",
                "name": "林默",
                "color": "#0e6b5b",
                "auth_type": "oauth",
                "signature": "林默\n产品设计 · 上海",
            }
        ),
        add_account(
            {
                "provider": "qq",
                "email": "linmo@qq.com",
                "name": "林默 QQ",
                "color": "#3b6ea8",
                "auth_type": "password",
            }
        ),
        add_account(
            {
                "provider": "163",
                "email": "linmo@163.com",
                "name": "网易邮箱",
                "color": "#c4633f",
                "auth_type": "password",
            }
        ),
        add_account(
            {
                "provider": "outlook",
                "email": "lin.mo@outlook.com",
                "name": "Lin Mo",
                "color": "#7a5aa6",
                "auth_type": "oauth",
            }
        ),
    ]
    for account in accounts:
        seed_folders(account["id"])
        db.update_account(account["id"], {"last_sync_at": db.now_iso()})

    gmail = accounts[0]["id"]
    qq = accounts[1]["id"]
    netease = accounts[2]["id"]
    outlook = accounts[3]["id"]

    inbox_messages = [
        {
            "uid": 1,
            "sender": ("周予安", "yuan.zhou@atelier-studio.cn"),
            "subject": "秋季品牌册的最后一版排版",
            "text": "Lin 你好，排版已经按昨天的反馈调整：封面字体收窄了一级，内页留白也更克制。附件里是终稿和用于印刷的 PDF。如果今天下午前没有其他意见，我就安排打样了。",
            "seen": False,
            "flagged": True,
            "date_ts": ago(minutes=32),
            "attachments": [
                {
                    "part": "2",
                    "filename": "秋季品牌册_终稿.pdf",
                    "content_type": "application/pdf",
                    "size": 4823311,
                },
                {
                    "part": "3",
                    "filename": "印刷说明.txt",
                    "content_type": "text/plain",
                    "size": 2140,
                },
            ],
        },
        {
            "uid": 2,
            "sender": ("Notion", "team@notionmail.com"),
            "subject": "你本周的工作区动态",
            "text": "本周有 12 条页面更新，其中 3 条与你共享。产品路线图有新的评论，设计系统新增了两个组件说明。在浏览器中打开 Notion 查看完整动态。",
            "seen": False,
            "flagged": False,
            "date_ts": ago(hours=2),
        },
        {
            "uid": 3,
            "sender": ("GitHub", "notifications@github.com"),
            "subject": "[maildesk] 3 个新的 pull request 需要你查看",
            "text": "#184 Add OAuth refresh handling — 2 comments。#181 Improve empty state for inbox — approved。#179 Fix NetEase IMAP ID command — merged。",
            "seen": True,
            "flagged": False,
            "date_ts": ago(hours=5),
        },
        {
            "uid": 4,
            "sender": ("Mia Chen", "mia.chen@northstar.co"),
            "subject": "Re: 下周三的访谈提纲",
            "text": "好的，我补了两个关于「第一次打开邮箱时的感受」的问题，放在第 6 页。另外访谈对象确认了，周三上午 10 点，线上。会议链接我稍后发日历邀请。",
            "seen": True,
            "flagged": False,
            "date_ts": ago(days=1, hours=1),
        },
        {
            "uid": 5,
            "sender": ("Apple", "no_reply@apple.com"),
            "subject": "你的 Apple ID 已在新设备上登录",
            "text": "你的 Apple ID 刚刚在一台 Windows 设备上登录。如果这是你本人操作，可以忽略此邮件。如果不是，请立即更改密码。",
            "seen": True,
            "flagged": False,
            "date_ts": ago(days=1, hours=6),
        },
        {
            "uid": 6,
            "sender": ("Substack Daily", "digest@substack.com"),
            "subject": "The quiet web is coming back",
            "text": "This week: slow software, personal websites, and why small tools feel different. Read the full issue online.",
            "seen": False,
            "flagged": False,
            "date_ts": ago(days=2, hours=2),
        },
        {
            "uid": 7,
            "sender": ("人事行政部", "hr@company.cn"),
            "subject": "关于 11 月团建安排的通知",
            "text": "各位同事：11 月团建定于最后一个周五下午，地点在滨江公园。请在下方链接中确认是否参加，截止时间为本周五 18:00。",
            "seen": True,
            "flagged": False,
            "date_ts": ago(days=3),
        },
        {
            "uid": 8,
            "sender": ("Airbnb", "automated@airbnb.com"),
            "subject": "Your reservation is confirmed",
            "text": "Your stay in Hangzhou is confirmed for Dec 12 – Dec 15. Check-in after 3:00 PM. Free cancellation until Dec 5.",
            "seen": True,
            "flagged": False,
            "date_ts": ago(days=4),
        },
        {
            "uid": 9,
            "sender": ("书架", "hello@bookshelf.fm"),
            "subject": "你订阅的《设计中的设计》已更新",
            "text": "原研哉在新增章节里谈到「空」的设计。打开书架继续阅读。",
            "seen": True,
            "flagged": False,
            "date_ts": ago(days=7),
        },
        {
            "uid": 10,
            "sender": ("陈序", "xu.chen@studio-east.com"),
            "subject": "照片原片，以及一个不情之请",
            "text": "照片都整理在共享文件夹里了，原片很大，慢慢下。另外想问，你上次提到的那本关于字体排印的书，方便借我看看吗？",
            "seen": True,
            "flagged": False,
            "date_ts": ago(days=11),
        },
    ]

    for item in inbox_messages:
        uid = item["uid"]
        sender = item["sender"]
        subject = item["subject"]
        text = item["text"]
        add_message(
            gmail,
            folder="INBOX",
            uid=uid,
            sender=sender,
            subject=subject,
            body=make_body_html(
                "INBOX · " + sender[0],
                subject,
                [text],
                image=(uid in {1, 4}),
            ),
            body_text=text,
            seen=item["seen"],
            flagged=item["flagged"],
            date_ts=item["date_ts"],
            attachments=item.get("attachments"),
        )

    # A second account's inbox gives the account switcher something to show.
    add_message(
        qq,
        folder="INBOX",
        uid=1,
        sender=("微信公众平台", "noreply@weixin.qq.com"),
        subject="你的公众号本周数据已生成",
        body=make_body_html(
            "QQ MAIL",
            "本周内容数据",
            ["阅读量 2,841，分享 96，新增关注 32。", "点击查看完整数据报告。"],
        ),
        body_text="阅读量 2,841，分享 96，新增关注 32。点击查看完整数据报告。",
        seen=False,
        flagged=False,
        date_ts=ago(hours=3),
    )
    add_message(
        qq,
        folder="INBOX",
        uid=2,
        sender=("腾讯会议", "meeting@tencent.com"),
        subject="会议「设计评审」将在 30 分钟后开始",
        body=make_body_html(
            "TENCENT MEETING",
            "设计评审",
            ["会议时间：今天 16:00", "会议号：328 110 944", "点击加入会议。"],
        ),
        body_text="会议时间：今天 16:00。会议号：328 110 944。",
        seen=True,
        flagged=False,
        date_ts=ago(hours=8),
    )

    add_message(
        netease,
        folder="INBOX",
        uid=1,
        sender=("豆瓣电影", "movie@douban.com"),
        subject="你标记想看的电影有新的排片",
        body=make_body_html(
            "DOUBAN",
            "本周院线新片",
            ["《完美的日子》新增了两家影院排片。", "《好东西》点映场次已开放。"],
        ),
        body_text="《完美的日子》新增了两家影院排片。《好东西》点映场次已开放。",
        seen=False,
        flagged=True,
        date_ts=ago(days=1, hours=4),
    )

    add_message(
        outlook,
        folder="INBOX",
        uid=1,
        sender=("Microsoft 365", "no-reply@microsoft.com"),
        subject="Your subscription renewal is coming up",
        body=make_body_html(
            "MICROSOFT 365",
            "Renewal reminder",
            [
                "Microsoft 365 Personal will renew on Dec 1, 2026.",
                "Manage your subscription in account.microsoft.com.",
            ],
        ),
        body_text="Microsoft 365 Personal will renew on Dec 1, 2026. Manage your subscription in account.microsoft.com.",
        seen=True,
        flagged=False,
        date_ts=ago(days=2, hours=5),
    )

    # Sent / drafts / archive examples for the Gmail account.
    add_message(
        gmail,
        folder="Sent",
        uid=21,
        sender=("林默", "lin.mo@gmail.com"),
        subject="Re: 秋季品牌册的最后一版排版",
        body=make_body_html(
            "SENT",
            "Re: 秋季品牌册",
            [
                "收到，我下午三点前给你最终确认。",
                "打样前记得把封面纸张克重再确认一次。",
            ],
        ),
        body_text="收到，我下午三点前给你最终确认。打样前记得把封面纸张克重再确认一次。",
        seen=True,
        flagged=False,
        date_ts=ago(minutes=24),
    )
    add_message(
        gmail,
        folder="Drafts",
        uid=22,
        sender=("林默", "lin.mo@gmail.com"),
        subject="关于新的工作方式（草稿）",
        body=make_body_html(
            "DRAFT",
            "关于新的工作方式",
            ["最近在尝试把邮箱当作一个真正的收件箱，而不是任务列表。", "（尚未完成）"],
        ),
        body_text="最近在尝试把邮箱当作一个真正的收件箱，而不是任务列表。",
        seen=True,
        flagged=False,
        date_ts=ago(days=2),
    )
    add_message(
        gmail,
        folder="Archive",
        uid=23,
        sender=("Stripe", "receipts@stripe.com"),
        subject="Your receipt from MailDesk Studio",
        body=make_body_html(
            "RECEIPT",
            "Payment received",
            ["$24.00 paid on Nov 12, 2026.", "Thank you for your business."],
        ),
        body_text="$24.00 paid on Nov 12, 2026. Thank you for your business.",
        seen=True,
        flagged=False,
        date_ts=ago(days=14),
    )
    add_message(
        gmail,
        folder="Projects",
        uid=24,
        sender=("设计系统小组", "design-system@company.cn"),
        subject="组件命名规范 v2 讨论稿",
        body=make_body_html(
            "PROJECT",
            "组件命名规范 v2",
            ["统一使用领域名词 + 变体后缀，不再使用颜色命名。", "请在周五前留下评论。"],
        ),
        body_text="统一使用领域名词 + 变体后缀，不再使用颜色命名。请在周五前留下评论。",
        seen=False,
        flagged=False,
        date_ts=ago(days=1, hours=2),
    )

    print(f"Demo ready at {DATA_DIR}")
    print(f"Accounts: {len(accounts)}; Gmail inbox messages: {len(inbox_messages)}")


if __name__ == "__main__":
    main()
