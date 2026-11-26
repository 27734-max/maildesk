from __future__ import annotations

from copy import deepcopy
from typing import Any

PROVIDERS: dict[str, dict[str, Any]] = {
    "gmail": {
        "key": "gmail",
        "label": "Google Gmail",
        "short": "G",
        "color": "#c4493b",
        "domains": ["gmail.com", "googlemail.com"],
        "auth_modes": ["password", "oauth"],
        "default_auth": "password",
        "password_label": "Google 应用专用密码",
        "password_placeholder": "16 位应用专用密码",
        "imap_host": "imap.gmail.com",
        "imap_port": 993,
        "imap_ssl": True,
        "smtp_host": "smtp.gmail.com",
        "smtp_port": 465,
        "smtp_security": "ssl",
        "oauth_provider": "google",
        "help": "gmail",
    },
    "outlook": {
        "key": "outlook",
        "label": "Microsoft Outlook",
        "short": "O",
        "color": "#2563a8",
        "domains": ["outlook.com", "hotmail.com", "live.com", "msn.com"],
        "auth_modes": ["oauth"],
        "default_auth": "oauth",
        "password_label": "",
        "password_placeholder": "",
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
        "imap_ssl": True,
        "smtp_host": "smtp.office365.com",
        "smtp_port": 587,
        "smtp_security": "starttls",
        "oauth_provider": "microsoft",
        "help": "outlook",
    },
    "qq": {
        "key": "qq",
        "label": "QQ 邮箱",
        "short": "Q",
        "color": "#2f7ec4",
        "domains": ["qq.com", "foxmail.com"],
        "auth_modes": ["password"],
        "default_auth": "password",
        "password_label": "QQ 邮箱授权码",
        "password_placeholder": "16 位授权码（不是 QQ 密码）",
        "imap_host": "imap.qq.com",
        "imap_port": 993,
        "imap_ssl": True,
        "smtp_host": "smtp.qq.com",
        "smtp_port": 465,
        "smtp_security": "ssl",
        "oauth_provider": None,
        "help": "qq",
    },
    "163": {
        "key": "163",
        "label": "网易 163 邮箱",
        "short": "163",
        "color": "#c8443a",
        "domains": ["163.com"],
        "auth_modes": ["password"],
        "default_auth": "password",
        "password_label": "网易邮箱授权码",
        "password_placeholder": "客户端授权密码",
        "imap_host": "imap.163.com",
        "imap_port": 993,
        "imap_ssl": True,
        "smtp_host": "smtp.163.com",
        "smtp_port": 465,
        "smtp_security": "ssl",
        "oauth_provider": None,
        "help": "netease",
    },
    "126": {
        "key": "126",
        "label": "网易 126 邮箱",
        "short": "126",
        "color": "#b03a35",
        "domains": ["126.com"],
        "auth_modes": ["password"],
        "default_auth": "password",
        "password_label": "网易邮箱授权码",
        "password_placeholder": "客户端授权密码",
        "imap_host": "imap.126.com",
        "imap_port": 993,
        "imap_ssl": True,
        "smtp_host": "smtp.126.com",
        "smtp_port": 465,
        "smtp_security": "ssl",
        "oauth_provider": None,
        "help": "netease",
    },
    "icloud": {
        "key": "icloud",
        "label": "Apple iCloud 邮箱",
        "short": "iC",
        "color": "#5b7f95",
        "domains": ["icloud.com", "me.com", "mac.com"],
        "auth_modes": ["password"],
        "default_auth": "password",
        "password_label": "Apple App 专用密码",
        "password_placeholder": "xxxx-xxxx-xxxx-xxxx",
        "imap_host": "imap.mail.me.com",
        "imap_port": 993,
        "imap_ssl": True,
        "smtp_host": "smtp.mail.me.com",
        "smtp_port": 587,
        "smtp_security": "starttls",
        "oauth_provider": None,
        "help": "icloud",
    },
    "custom": {
        "key": "custom",
        "label": "自定义 IMAP / SMTP",
        "short": "IM",
        "color": "#5b6a63",
        "domains": [],
        "auth_modes": ["password"],
        "default_auth": "password",
        "password_label": "密码 / 授权码",
        "password_placeholder": "邮箱密码或授权码",
        "imap_host": "",
        "imap_port": 993,
        "imap_ssl": True,
        "smtp_host": "",
        "smtp_port": 465,
        "smtp_security": "ssl",
        "oauth_provider": None,
        "help": "custom",
    },
}

PUBLIC_FIELDS = (
    "key",
    "label",
    "short",
    "color",
    "domains",
    "auth_modes",
    "default_auth",
    "password_label",
    "password_placeholder",
    "imap_host",
    "imap_port",
    "imap_ssl",
    "smtp_host",
    "smtp_port",
    "smtp_security",
    "oauth_provider",
    "help",
)


def public_providers() -> list[dict[str, Any]]:
    return [
        {field: deepcopy(provider[field]) for field in PUBLIC_FIELDS}
        for provider in PROVIDERS.values()
    ]


def get_provider(key: str) -> dict[str, Any]:
    try:
        return deepcopy(PROVIDERS[key])
    except KeyError as exc:
        raise KeyError(f"未知的邮箱类型: {key}") from exc


def is_netease(provider: str) -> bool:
    return provider in {"163", "126"}


def is_oauth_provider(provider: str) -> bool:
    return bool(get_provider(provider).get("oauth_provider"))
