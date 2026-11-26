from __future__ import annotations

from typing import Any


class MailError(RuntimeError):
    """A user-facing mail error with a stable machine code and optional hint."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "mail_error",
        hint: str | None = None,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.hint = hint
        self.status_code = status_code
        self.details = details or {}
