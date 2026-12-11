from __future__ import annotations

import html
import logging
import mimetypes
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.base import BaseHTTPMiddleware

from app import __version__, db
from app.config import (
    APP_VERSION,
    GOOGLE_REDIRECT_URI,
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENTS,
    MICROSOFT_REDIRECT_URI,
    ensure_dirs,
)
from app.mail import imap, oauth, service
from app.mail.errors import MailError
from app.mail.oauth import normalize_tenant
from app.oauth_state import (
    claim_pending,
    complete_pending,
    create_pending,
    get_pending,
    make_pkce_pair,
    pending_public,
)
from app.security import EncryptionError

# Ensure Windows registry quirks (mapping .js to text/plain) never break native ES Modules.
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")

logger = logging.getLogger("maildesk")
_FILES_DEFAULT = File(default=None)
STATIC_DIR = Path(__file__).resolve().parent / "static"
CALLBACK_PATHS = {
    "/api/oauth/google/callback",
    "/api/oauth/microsoft/callback",
}
# Inline images are loaded by a sandboxed <iframe>, which cannot send the
# session header; they use a per-message HMAC in the query string instead.
INLINE_PATH_RE = re.compile(r"^/api/messages/([^/]+)/inline/(\d+)$")
# The reader frame is a full HTML document with its own CSP header, so the
# global CSP and X-Frame-Options must not be applied to it.
FRAME_DOC_PATH_RE = re.compile(r"^/api/messages/([^/]+)/body$")


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


class AccountCreateRequest(BaseModel):
    provider: str
    email: str
    display_name: str | None = None
    password: str | None = None
    auth_type: str | None = None
    username: str | None = None
    save_sent: bool = False
    signature: str | None = ""
    imap_host: str | None = None
    imap_port: int | None = None
    imap_ssl: bool | None = None
    imap_security: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_security: str | None = None


class AccountUpdateRequest(BaseModel):
    display_name: str | None = None
    signature: str | None = None
    save_sent: bool | None = None
    color: str | None = None
    password: str | None = None
    username: str | None = None
    imap_host: str | None = None
    imap_port: int | None = None
    imap_ssl: bool | None = None
    imap_security: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_security: str | None = None


class SyncRequest(BaseModel):
    folder: str = "INBOX"
    mode: str = "auto"
    limit: int | None = None


class ReadAllRequest(BaseModel):
    folder: str = "INBOX"


class OpenMessageRequest(BaseModel):
    mark_read: bool = True


class FlagsRequest(BaseModel):
    seen: bool | None = None
    flagged: bool | None = None


class MoveMessageRequest(BaseModel):
    folder: str


class DeleteMessageRequest(BaseModel):
    permanent: bool = False


class TrayStateRequest(BaseModel):
    unread: int = 0
    new_messages: int = 0
    latest_subject: str | None = None
    latest_sender: str | None = None


class DesktopThemeRequest(BaseModel):
    theme: str = "light"


class OAuthStartRequest(BaseModel):
    client_id: str | None = ""
    client_secret: str | None = ""
    tenant: str | None = "common"
    save_sent: bool = False


# ---------------------------------------------------------------------------
# Security middleware
# ---------------------------------------------------------------------------


def _hostname(host_header: str) -> str:
    host = (host_header or "").split(",", 1)[0].strip()
    if host.startswith("["):
        end = host.find("]")
        return host[1:end].lower() if end > 0 else ""
    if host.count(":") == 1:
        return host.rsplit(":", 1)[0].lower()
    return host.lower()


def _matches_token(provided: str, expected: str) -> bool:
    """Constant-time compare that tolerates non-ASCII input.

    `secrets.compare_digest` raises TypeError when a str contains non-ASCII
    characters, which would turn a malformed token into a 500 instead of a 401.
    """
    try:
        return secrets.compare_digest(
            provided.encode("utf-8", "surrogateescape"),
            expected.encode("utf-8", "surrogateescape"),
        )
    except (TypeError, UnicodeError):
        return False


class SecurityMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: FastAPI, token: str, testing: bool = False) -> None:  # type: ignore[override]
        super().__init__(app)
        self.token = token
        self.testing = testing

    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        hostname = _hostname(request.headers.get("host", ""))
        allowed = {"127.0.0.1", "localhost", "::1"}
        if self.testing:
            allowed.add("testserver")
        if hostname not in allowed:
            return JSONResponse(
                {"detail": "拒绝访问：应用只接受本机连接。", "code": "forbidden_host"},
                status_code=403,
            )

        path = request.url.path
        frame_doc = bool(FRAME_DOC_PATH_RE.match(path))
        if path.startswith("/api/") and path not in CALLBACK_PATHS:
            provided = request.headers.get("x-maildesk-token", "")
            authorized = _matches_token(provided, self.token)
            if not authorized:
                match = INLINE_PATH_RE.match(path)
                if match:
                    authorized = service.verify_inline_token(
                        match.group(1),
                        int(match.group(2)),
                        request.query_params.get("k"),
                    )
                else:
                    body_match = FRAME_DOC_PATH_RE.match(path)
                    if body_match:
                        authorized = service.verify_body_token(
                            body_match.group(1), request.query_params.get("k")
                        )
            if not authorized:
                return JSONResponse(
                    {
                        "detail": "会话令牌无效，请刷新页面后重试。",
                        "code": "invalid_session",
                    },
                    status_code=401,
                )

        content_length = request.headers.get("content-length")
        if path == "/api/send" and content_length:
            try:
                if int(content_length) > MAX_ATTACHMENT_BYTES + 4 * 1024 * 1024:
                    return JSONResponse(
                        {
                            "detail": "上传内容过大，附件总大小不能超过 20 MB。",
                            "code": "request_too_large",
                        },
                        status_code=413,
                    )
            except ValueError:
                pass

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if not frame_doc:
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; font-src 'self' data:; "
                "connect-src 'self'; frame-src 'self' data: blob:; media-src 'self' data: blob:; "
                "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
            )
        response.headers["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=()"
        )
        if path == "/" or path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response


# ---------------------------------------------------------------------------
# OAuth callback page
# ---------------------------------------------------------------------------


def _callback_page(
    *,
    title: str,
    message: str,
    detail: str = "",
    hint: str = "",
    success: bool,
) -> HTMLResponse:
    accent = "#0e6b5b" if success else "#b54a3a"
    mark = "✓" if success else "!"
    detail_html = f'<p class="detail">{html.escape(detail)}</p>' if detail else ""
    hint_html = f'<p class="hint">{html.escape(hint)}</p>' if hint else ""
    body = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} · MailDesk</title>
<style>
  :root {{ color-scheme: light; }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; min-height: 100vh; display: grid; place-items: center;
    background: #f5f2ea; color: #22302b;
    font-family: "Segoe UI", "Microsoft YaHei UI", -apple-system, sans-serif;
    padding: 28px;
  }}
  .card {{
    width: 100%; max-width: 430px; background: #fffdf8; border: 1px solid #e4ded2;
    border-radius: 20px; padding: 36px 32px; box-shadow: 0 18px 48px rgba(44, 50, 42, .08);
    text-align: center;
  }}
  .mark {{
    width: 56px; height: 56px; border-radius: 50%; display: grid; place-items: center;
    margin: 0 auto 20px; background: {accent}12; color: {accent};
    font-size: 28px; font-weight: 700; border: 1px solid {accent}30;
  }}
  h1 {{ font-size: 22px; margin: 0 0 10px; letter-spacing: -.02em; }}
  p {{ line-height: 1.7; color: #5e6a63; font-size: 14px; margin: 0; }}
  .detail {{ color: {accent}; margin-top: 14px; font-weight: 600; word-break: break-word; }}
  .hint {{ margin-top: 12px; text-align: left; background: #f7f3ea; border-radius: 10px; padding: 12px 14px; font-size: 13px; }}
  .foot {{ margin-top: 24px; font-size: 12px; color: #93a099; }}
</style>
</head>
<body>
  <main class="card">
    <div class="mark">{mark}</div>
    <h1>{html.escape(title)}</h1>
    <p>{html.escape(message)}</p>
    {detail_html}
    {hint_html}
    <p class="foot">MailDesk · 本地邮箱客户端</p>
  </main>
</body>
</html>"""
    return HTMLResponse(body, status_code=200)


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------


def create_app(*, testing: bool = False) -> FastAPI:
    token = secrets.token_urlsafe(32)
    log_level = logging.INFO if not testing else logging.WARNING
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        ensure_dirs()
        db.init_db()
        logger.info("MailDesk %s started; data directory ready.", APP_VERSION)
        try:
            yield
        finally:
            imap.close_all_connections()

    app = FastAPI(
        title="MailDesk",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.token = token
    app.state.testing = testing
    app.state.wake_callback = None
    app.state.tray_status_callback = None
    app.state.pending_desktop_actions = []
    app.add_middleware(SecurityMiddleware, token=token, testing=testing)

    @app.exception_handler(MailError)
    async def mail_error_handler(_request: Request, exc: MailError) -> JSONResponse:
        return JSONResponse(
            {
                "detail": exc.message,
                "code": exc.code,
                "hint": exc.hint,
                "details": exc.details,
            },
            status_code=exc.status_code,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        fields = [
            ".".join(str(part) for part in error.get("loc", ()))
            for error in exc.errors()
        ]
        logger.info("Request validation failed for fields: %s", ", ".join(fields))
        return JSONResponse(
            {
                "detail": "提交的内容格式不正确，请检查后重试。",
                "code": "validation_error",
                "hint": "请刷新页面；如果问题持续出现，请检查输入字段。",
            },
            status_code=422,
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled error on %s", request.url.path, exc_info=exc)
        return JSONResponse(
            {
                "detail": "应用遇到了意外错误。",
                "code": "internal_error",
                "hint": "请重试；若问题持续出现，请查看启动窗口中的日志。",
            },
            status_code=500,
        )

    # ------------------------------------------------------------------
    # Pages and health
    # ------------------------------------------------------------------

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"ok": True, "app": "MailDesk", "version": APP_VERSION}

    @app.post("/desktop/wake")
    def desktop_wake(request: Request) -> JSONResponse:
        if request.headers.get("x-maildesk-wake") != "1":
            return JSONResponse(
                {"detail": "缺少唤醒标识。", "code": "forbidden_wake"},
                status_code=403,
            )
        callback = getattr(app.state, "wake_callback", None)
        if callable(callback):
            try:
                callback()
                return JSONResponse({"ok": True, "woken": True})
            except Exception:
                logger.exception("Desktop wake callback failed")
                return JSONResponse({"ok": False, "woken": False}, status_code=500)
        return JSONResponse({"ok": True, "woken": False})

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        index_path = STATIC_DIR / "index.html"
        try:
            content = index_path.read_text(encoding="utf-8")
        except OSError:
            return HTMLResponse("<h1>MailDesk 界面文件缺失</h1>", status_code=500)
        content = content.replace("__MAILDESK_TOKEN__", token).replace(
            "__MAILDESK_VERSION__", APP_VERSION
        )
        return HTMLResponse(content)

    @app.get("/api/health")
    def api_health() -> dict[str, Any]:
        return service.health()

    @app.get("/api/bootstrap")
    def bootstrap() -> dict[str, Any]:
        return service.bootstrap()

    @app.get("/api/cache/stats")
    def cache_stats() -> dict[str, Any]:
        return service.cache_stats()

    @app.post("/api/cache/clear")
    def cache_clear() -> dict[str, Any]:
        return service.clear_body_cache()

    @app.post("/api/desktop/tray-state")
    def desktop_tray_state(payload: TrayStateRequest) -> dict[str, Any]:
        callback = getattr(app.state, "tray_status_callback", None)
        notified = False
        if callable(callback):
            try:
                notified = bool(
                    callback(
                        max(0, int(payload.unread)),
                        max(0, int(payload.new_messages)),
                        (payload.latest_subject or "").strip(),
                        (payload.latest_sender or "").strip(),
                    )
                )
            except Exception:
                logger.debug("Desktop tray status callback failed", exc_info=True)
        return {"ok": True, "notified": notified}

    @app.post("/api/desktop/theme")
    def desktop_theme(payload: DesktopThemeRequest) -> dict[str, Any]:
        theme = "dark" if str(payload.theme or "").strip().lower() == "dark" else "light"
        callback = getattr(app.state, "theme_callback", None)
        applied = False
        if callable(callback):
            try:
                applied = bool(callback(theme))
            except Exception:
                logger.debug("Desktop theme callback failed", exc_info=True)
        return {"ok": True, "theme": theme, "applied": applied}

    @app.get("/api/desktop/actions")
    def desktop_actions() -> dict[str, Any]:
        pending = getattr(app.state, "pending_desktop_actions", None)
        if not isinstance(pending, list) or not pending:
            return {"actions": []}
        actions = list(pending)
        pending.clear()
        return {"actions": actions}

    # ------------------------------------------------------------------
    # Accounts
    # ------------------------------------------------------------------

    @app.get("/api/accounts")
    def accounts() -> dict[str, Any]:
        return {
            "accounts": [service.serialize_account(row) for row in db.list_accounts()]
        }

    @app.post("/api/accounts")
    def create_account(payload: AccountCreateRequest) -> dict[str, Any]:
        data = payload.model_dump()
        account = service.create_password_account(data)
        return {"account": account}

    @app.patch("/api/accounts/{account_id}")
    def update_account(
        account_id: str, payload: AccountUpdateRequest
    ) -> dict[str, Any]:
        account = service.update_account(
            account_id, payload.model_dump(exclude_unset=True)
        )
        return {"account": account}

    @app.delete("/api/accounts/{account_id}")
    def delete_account(account_id: str) -> dict[str, Any]:
        service.delete_account(account_id)
        return {"ok": True}

    @app.post("/api/accounts/{account_id}/test")
    def test_account(account_id: str) -> dict[str, Any]:
        return service.test_account(account_id)

    @app.post("/api/accounts/{account_id}/read-all")
    def mark_account_read(account_id: str, payload: ReadAllRequest) -> dict[str, Any]:
        return service.mark_all_read(account_id, payload.folder)

    # ------------------------------------------------------------------
    # Folders and syncing
    # ------------------------------------------------------------------

    @app.get("/api/accounts/{account_id}/folders")
    def folders(
        account_id: str,
        refresh: bool = Query(default=False),
    ) -> dict[str, Any]:
        return {"folders": service.list_folders(account_id, refresh=refresh)}

    @app.post("/api/accounts/{account_id}/sync")
    def sync_folder(account_id: str, payload: SyncRequest) -> dict[str, Any]:
        return service.sync_folder(
            account_id, payload.folder, payload.mode, payload.limit
        )

    @app.get("/api/inbox")
    def unified_inbox(
        query: str = Query(default="", max_length=200),
        filter: str = Query(default="all"),
        limit: int = Query(default=60, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        return service.list_unified_inbox(
            query=query,
            message_filter=filter,
            limit=limit,
            offset=offset,
        )

    @app.post("/api/inbox/read-all")
    def mark_inbox_read() -> dict[str, Any]:
        return service.mark_all_read_unified()

    @app.get("/api/accounts/{account_id}/messages")
    def messages(
        account_id: str,
        folder: str = Query(default="INBOX"),
        query: str = Query(default="", max_length=200),
        filter: str = Query(default="all"),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        return service.list_messages(
            account_id,
            folder,
            query=query,
            message_filter=filter,
            limit=limit,
            offset=offset,
        )

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------

    @app.post("/api/messages/{message_id}/open")
    def open_message(
        message_id: str, payload: OpenMessageRequest | None = None
    ) -> dict[str, Any]:
        mark_read = payload.mark_read if payload else True
        return {"message": service.open_message(message_id, mark_read=mark_read)}

    @app.post("/api/messages/{message_id}/flags")
    def set_flags(message_id: str, payload: FlagsRequest) -> dict[str, Any]:
        return {
            "message": service.set_message_flags(
                message_id, seen=payload.seen, flagged=payload.flagged
            )
        }

    @app.post("/api/messages/{message_id}/move")
    def move_message(message_id: str, payload: MoveMessageRequest) -> dict[str, Any]:
        return service.move_message(message_id, payload.folder)

    @app.post("/api/messages/{message_id}/archive")
    def archive_message(message_id: str) -> dict[str, Any]:
        return service.archive_message(message_id)

    @app.post("/api/messages/{message_id}/delete")
    def delete_message(
        message_id: str, payload: DeleteMessageRequest | None = None
    ) -> dict[str, Any]:
        permanent = bool(payload.permanent) if payload else False
        return service.delete_message(message_id, permanent=permanent)

    @app.get("/api/messages/{message_id}/body")
    def message_body(
        message_id: str,
        request: Request,
        remote: bool = Query(default=False),
        theme: str = Query(default="light"),
    ) -> HTMLResponse:
        host_header = (request.headers.get("host") or "").split(",", 1)[0].strip()
        parent_origin = f"{request.url.scheme}://{host_header}" if host_header else None
        doc_html, csp = service.email_document(
            message_id,
            allow_remote=remote,
            parent_origin=parent_origin,
            theme=theme,
        )
        return HTMLResponse(
            doc_html,
            headers={
                "Content-Security-Policy": csp,
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
            },
        )

    @app.get("/api/messages/{message_id}/inline/{index}")
    def download_inline(message_id: str, index: int) -> Response:
        content_type, path = service.get_inline_file(message_id, index)
        return FileResponse(
            path,
            media_type=content_type,
            headers={
                # Render inside <img>, but never as a top-level document.
                "Content-Disposition": 'attachment; filename="inline"',
            },
        )

    @app.get("/api/messages/{message_id}/attachments/{index}")
    def download_attachment(message_id: str, index: int) -> Response:
        meta, data = service.get_attachment(message_id, index)
        filename = str(meta.get("filename") or "attachment")
        encoded = quote(filename, safe="")
        headers = {
            "Content-Disposition": f"attachment; filename=\"attachment\"; filename*=UTF-8''{encoded}",
            "Cache-Control": "no-store",
        }
        return Response(
            content=data,
            media_type=str(meta.get("content_type") or "application/octet-stream"),
            headers=headers,
        )

    @app.get("/api/messages/{message_id}/raw")
    def download_raw(message_id: str) -> Response:
        path, data, filename = service.get_raw_file(message_id)
        encoded = quote(filename, safe="")
        headers = {
            "Content-Disposition": f"attachment; filename=\"mail.eml\"; filename*=UTF-8''{encoded}",
            "Cache-Control": "no-store",
        }
        if path is not None:
            return FileResponse(
                path,
                media_type="message/rfc822",
                headers=headers,
            )
        return Response(
            content=data or b"",
            media_type="message/rfc822",
            headers=headers,
        )

    # ------------------------------------------------------------------
    # Sending
    # ------------------------------------------------------------------

    @app.post("/api/send")
    def send_mail(
        account_id: str = Form(...),
        to: str = Form(default=""),
        cc: str = Form(default=""),
        bcc: str = Form(default=""),
        subject: str = Form(default=""),
        text: str = Form(default=""),
        reply_to_message_id: str = Form(default=""),
        forward_from_message_id: str = Form(default=""),
        forward_attachment_indices: str = Form(default=""),
        attachments: list[UploadFile] | None = _FILES_DEFAULT,
    ) -> dict[str, Any]:
        files = attachments or []
        forward_indices: list[int] = []
        raw_indices = (forward_attachment_indices or "").strip()
        if raw_indices:
            for part in raw_indices.split(","):
                token_str = part.strip()
                if not token_str:
                    continue
                try:
                    idx = int(token_str)
                except ValueError as exc:
                    raise MailError(
                        "转发附件索引格式不正确。", code="invalid_forward_attachment"
                    ) from exc
                if idx < 0:
                    raise MailError(
                        "转发附件索引格式不正确。", code="invalid_forward_attachment"
                    )
                forward_indices.append(idx)
        if len(files) + len(set(forward_indices)) > MAX_ATTACHMENTS:
            raise MailError(
                f"附件最多 {MAX_ATTACHMENTS} 个。", code="too_many_attachments"
            )
        prepared: list[tuple[str, str, bytes]] = []
        total = 0
        try:
            for index, upload in enumerate(files, start=1):
                data = upload.file.read(MAX_ATTACHMENT_BYTES + 1)
                total += len(data)
                if total > MAX_ATTACHMENT_BYTES:
                    raise MailError(
                        "附件总大小不能超过 20 MB。",
                        code="attachments_too_large",
                    )
                raw_name = (
                    (upload.filename or f"附件-{index}")
                    .replace("\\", "/")
                    .split("/")[-1]
                )
                raw_name = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]+", "_", raw_name).strip(
                    " ."
                )
                filename = raw_name[:240] or f"附件-{index}"
                content_type = upload.content_type or "application/octet-stream"
                prepared.append((filename, content_type, data))
        finally:
            for upload in files:
                try:
                    upload.file.close()
                except OSError:
                    logger.debug("Could not close uploaded attachment file", exc_info=True)
        result = service.send_email(
            account_id,
            to=to,
            cc=cc,
            bcc=bcc,
            subject=subject,
            text=text,
            attachments=prepared,
            reply_to_message_id=reply_to_message_id.strip() or None,
            forward_from_message_id=forward_from_message_id.strip() or None,
            forward_attachment_indices=forward_indices or None,
        )
        return result

    # ------------------------------------------------------------------
    # OAuth
    # ------------------------------------------------------------------

    @app.post("/api/oauth/{provider}/start")
    def oauth_start(provider: str, payload: OAuthStartRequest) -> dict[str, Any]:
        if provider not in {"google", "microsoft"}:
            raise MailError("不支持的 OAuth 服务。", code="unsupported_oauth_provider")
        saved = service.get_oauth_start_config(provider)
        client_id = (payload.client_id or "").strip() or saved["client_id"]
        client_secret = (payload.client_secret or "").strip() or saved["client_secret"]
        if not client_id:
            raise MailError(
                "请先填写 OAuth 客户端 ID。",
                code="oauth_client_missing",
                hint="点击「如何配置」查看对应平台的申请步骤。",
            )
        if provider == "google" and not client_secret:
            raise MailError(
                "Google OAuth 需要客户端密钥。",
                code="oauth_secret_missing",
                hint="请在 Google Cloud 的「桌面应用」OAuth 客户端中复制客户端密钥。",
            )
        tenant = normalize_tenant(payload.tenant) if provider == "microsoft" else ""
        redirect = (
            GOOGLE_REDIRECT_URI if provider == "google" else MICROSOFT_REDIRECT_URI
        )
        verifier, challenge = make_pkce_pair()
        item = create_pending(
            provider=provider,
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect,
            code_verifier=verifier,
            tenant=tenant,
            save_sent=bool(payload.save_sent),
        )
        auth_url = oauth.build_authorization_url(
            provider,
            client_id=client_id,
            redirect=redirect,
            state=item.state,
            code_challenge=challenge,
            tenant=tenant or "common",
        )
        return {
            "auth_url": auth_url,
            "state": item.state,
            "redirect_uri": redirect,
        }

    @app.get("/api/oauth/pending/{state}")
    def oauth_pending(state: str) -> dict[str, Any]:
        return pending_public(get_pending(state))

    @app.get("/api/oauth/{provider}/callback")
    def oauth_callback(
        provider: str,
        request: Request,
        code: str = Query(default=""),
        state: str = Query(default=""),
        error: str = Query(default=""),
        error_description: str = Query(default=""),
    ) -> HTMLResponse:
        if provider not in {"google", "microsoft"}:
            return _callback_page(
                title="无法完成授权",
                message="不支持的授权服务。",
                success=False,
            )
        item = get_pending(state)
        if item is None or item.provider != provider:
            return _callback_page(
                title="授权链接已失效",
                message="没有找到对应的授权请求。请回到 MailDesk 重新发起授权。",
                success=False,
            )
        if item.status != "pending":
            if item.status == "success" and item.account:
                return _callback_page(
                    title="授权已完成",
                    message="这个邮箱已经连接成功，可以关闭此窗口。",
                    detail=item.account.get("email", ""),
                    success=True,
                )
            return _callback_page(
                title="授权未完成",
                message=item.error or "上一次授权没有完成，请重新发起。",
                hint=item.hint or "",
                success=False,
            )
        if not claim_pending(state):
            # Another callback request is already exchanging this code.
            return _callback_page(
                title="授权正在处理中",
                message="这个授权请求正在处理中，请稍候片刻。",
                success=False,
            )
        if error:
            text = f"授权服务返回了错误：{error[:200]}"
            complete_pending(state, error=text, hint=error_description[:500] or None)
            return _callback_page(
                title="授权未完成",
                message=text,
                hint=error_description[:500],
                success=False,
            )
        if not code:
            complete_pending(state, error="授权服务没有返回授权码，请重试。")
            return _callback_page(
                title="授权未完成",
                message="授权服务没有返回授权码，请回到 MailDesk 重试。",
                success=False,
            )
        try:
            tokens = oauth.exchange_code(
                provider,
                code=code,
                client_id=item.client_id,
                client_secret=item.client_secret or None,
                redirect=item.redirect_uri,
                code_verifier=item.code_verifier,
                tenant=item.tenant,
            )
            account = service.create_or_update_oauth_account(
                tokens, save_sent=item.save_sent
            )
            try:
                service.save_oauth_client_config(
                    provider,
                    item.client_id,
                    item.client_secret or None,
                    item.tenant or None,
                )
            except Exception:
                logger.warning(
                    "OAuth client configuration could not be saved", exc_info=True
                )
            complete_pending(state, account=account)
            return _callback_page(
                title="授权成功",
                message="邮箱已连接到 MailDesk，可以关闭此窗口返回应用。",
                detail=account.get("email", ""),
                success=True,
            )
        except MailError as exc:
            complete_pending(state, error=exc.message, hint=exc.hint)
            return _callback_page(
                title="授权未完成",
                message=exc.message,
                hint=exc.hint or "",
                success=False,
            )
        except EncryptionError as exc:
            complete_pending(state, error=str(exc))
            return _callback_page(title="授权未完成", message=str(exc), success=False)
        except Exception:
            logger.exception("OAuth callback failed")
            complete_pending(state, error="连接邮箱时发生了意外错误，请稍后重试。")
            return _callback_page(
                title="授权未完成",
                message="连接邮箱时发生了意外错误，请稍后重试。",
                hint="可查看启动窗口中的日志排查。",
                success=False,
            )

    # ------------------------------------------------------------------
    # Static assets
    # ------------------------------------------------------------------

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    return app


app = create_app()
