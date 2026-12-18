"""Bound request bodies before JSON or multipart parsing allocates resources."""

from __future__ import annotations

from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import MAX_ATTACHMENT_BYTES

MAX_UPLOAD_REQUEST_BYTES = MAX_ATTACHMENT_BYTES + 4 * 1024 * 1024
MAX_API_REQUEST_BYTES = 3 * 1024 * 1024


class RequestSizeLimitMiddleware:
    """Count actual ASGI bytes, including requests without Content-Length.

    The security middleware runs first. Authenticated write requests are held in
    bounded memory before the framework parses multipart data or opens files.
    Nothing from this buffer is persisted to disk by this middleware.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or not scope.get("path", "").startswith("/api/")
            or scope.get("method") not in {"POST", "PUT", "PATCH", "DELETE"}
        ):
            await self.app(scope, receive, send)
            return

        limit = (
            MAX_UPLOAD_REQUEST_BYTES
            if scope["path"] == "/api/send"
            else MAX_API_REQUEST_BYTES
        )
        lengths = [value for key, value in scope["headers"] if key.lower() == b"content-length"]
        if lengths:
            value = lengths[0].strip()
            if len(lengths) != 1 or not value.isdigit() or len(value) > 20:
                response = JSONResponse(
                    {"detail": "请求长度格式无效。", "code": "invalid_content_length"},
                    status_code=400,
                )
                await response(scope, receive, send)
                return
            if int(value) > limit:
                await self._too_large(scope, receive, send)
                return

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > limit:
                await self._too_large(scope, receive, send)
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        delivered = False

        async def replay() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                payload = bytes(body)
                body.clear()
                return {"type": "http.request", "body": payload, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    @staticmethod
    async def _too_large(scope: Scope, receive: Receive, send: Send) -> None:
        response = JSONResponse(
            {"detail": "请求内容过大，请缩小正文或附件后重试。", "code": "request_too_large"},
            status_code=413,
        )
        await response(scope, receive, send)
