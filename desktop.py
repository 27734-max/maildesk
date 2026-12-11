"""Native desktop entry point for MailDesk.

This module starts the loopback-only FastAPI server in a background thread and
presents the UI in a WebView2 desktop window. It is the entry point used by the
packaged MailDesk.exe.
"""

from __future__ import annotations

import ctypes
import json
import logging
import logging.handlers
import os
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

APP_TITLE = "MailDesk · 邮枢"
DEFAULT_PORT = 8765
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 3
PROJECT_ROOT = Path(__file__).resolve().parent
logger = logging.getLogger("maildesk.desktop")


def _enable_high_dpi() -> None:
    """Keep WebView2 layout and Windows window scaling in sync on HiDPI screens."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            logger.debug("Could not enable DPI awareness", exc_info=True)


def _fatal(title: str, message: str) -> None:
    logger.error("%s: %s", title, message, exc_info=sys.exc_info()[0] is not None)
    if os.name == "nt":
        try:
            ctypes.windll.user32.MessageBoxW(None, message, title, 0x10)
            return
        except (AttributeError, OSError):
            logger.debug("MessageBoxW unavailable, falling back to stderr", exc_info=True)
    print(f"{title}\n\n{message}", file=sys.stderr)


def _configure_logging(
    data_dir: Path,
    *,
    max_bytes: int = LOG_MAX_BYTES,
    backup_count: int = LOG_BACKUP_COUNT,
) -> logging.handlers.RotatingFileHandler:
    """Attach a UTF-8 RotatingFileHandler for maildesk.log."""
    log_path = data_dir / "maildesk.log"
    handler = logging.handlers.RotatingFileHandler(
        log_path,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    return handler


_LOOPBACK_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1 = 19
_DWMWA_CAPTION_COLOR = 35
_DWMWA_TEXT_COLOR = 36
# COLORREF is 0x00BBGGRR
_CAPTION_DARK_COLORREF = 0x00171919   # #191917
_CAPTION_LIGHT_COLORREF = 0x00EEF3F5  # #F5F3EE
_TEXT_DARK_COLORREF = 0x00DCE3E6      # #E6E3DC
_TEXT_LIGHT_COLORREF = 0x00232526     # #262523


def _find_window_hwnd(window) -> int:
    """Resolve the native Win32 HWND for a pywebview window."""
    if os.name != "nt" or window is None:
        return 0
    try:
        native = getattr(window, "native", None)
        handle = getattr(native, "Handle", None) if native is not None else None
        if handle is not None:
            to_int64 = getattr(handle, "ToInt64", None)
            if callable(to_int64):
                hwnd = int(to_int64())
                if hwnd:
                    return hwnd
            hwnd = int(handle)
            if hwnd:
                return hwnd
    except (AttributeError, TypeError, ValueError, OSError):
        logger.debug("Could not read native HWND from pywebview handle", exc_info=True)
    try:
        title = getattr(window, "title", None) or APP_TITLE
        hwnd = int(ctypes.windll.user32.FindWindowW(None, str(title)) or 0)
        if hwnd:
            return hwnd
    except (AttributeError, OSError, ValueError):
        logger.debug("FindWindowW lookup failed", exc_info=True)
    try:
        from ctypes import wintypes

        target_pid = os.getpid()
        found = [0]

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _enum_cb(hwnd, _lparam):
            pid = wintypes.DWORD()
            ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == target_pid and ctypes.windll.user32.IsWindowVisible(hwnd):
                length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    found[0] = int(hwnd)
                    return False
            return True

        ctypes.windll.user32.EnumWindows(_enum_cb, 0)
        return found[0]
    except (AttributeError, OSError, ValueError):
        logger.debug("EnumWindows HWND lookup failed", exc_info=True)
        return 0


def _set_window_dark_titlebar(window, dark: bool) -> bool:
    """Sync Windows DWM native title bar appearance with the active app theme."""
    if os.name != "nt":
        return False
    hwnd = _find_window_hwnd(window)
    if not hwnd:
        return False
    try:
        dwmapi = ctypes.windll.dwmapi
        use_dark = ctypes.c_int(1 if dark else 0)
        applied = False
        for attr in (
            _DWMWA_USE_IMMERSIVE_DARK_MODE,
            _DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1,
        ):
            res = dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(attr),
                ctypes.byref(use_dark),
                ctypes.sizeof(use_dark),
            )
            if res == 0:
                applied = True
                break
        # Windows 11 (22000+): tint caption & text to match MailDesk's gentle palette.
        caption = ctypes.c_uint(
            _CAPTION_DARK_COLORREF if dark else _CAPTION_LIGHT_COLORREF
        )
        dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            ctypes.c_uint(_DWMWA_CAPTION_COLOR),
            ctypes.byref(caption),
            ctypes.sizeof(caption),
        )
        text = ctypes.c_uint(_TEXT_DARK_COLORREF if dark else _TEXT_LIGHT_COLORREF)
        dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            ctypes.c_uint(_DWMWA_TEXT_COLOR),
            ctypes.byref(text),
            ctypes.sizeof(text),
        )
        return applied
    except (AttributeError, OSError, ValueError):
        logger.debug("Could not update DWM title bar theme", exc_info=True)
        return False


def _wake_window(window) -> None:
    """Show and restore the desktop window (e.g. from tray or second launch)."""
    window.show()
    window.restore()


def _request_wake(port: int, timeout: float = 2.0) -> bool:
    """Ask an already-running local MailDesk desktop instance to show its window."""
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/desktop/wake",
        data=b"",
        headers={"X-MailDesk-Wake": "1"},
        method="POST",
    )
    try:
        with _LOOPBACK_OPENER.open(req, timeout=timeout) as response:
            payload = json.loads(response.read(512).decode("utf-8", "replace"))
        return bool(isinstance(payload, dict) and payload.get("woken"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return False


def _acquire_single_instance_mutex(port: int) -> tuple[object | None, bool]:
    """Create a per-user Windows mutex so concurrent launches do not race."""
    if os.name != "nt":
        return None, False
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.CreateMutexW(
            None, False, f"Local\\MailDesk_SingleInstance_{port}"
        )
        if not handle:
            return None, False
        already_exists = ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
        return handle, already_exists
    except (AttributeError, OSError):
        logger.debug("Could not create single-instance mutex", exc_info=True)
        return None, False


def _release_single_instance_mutex(handle: object | None) -> None:
    if not handle or os.name != "nt":
        return
    try:
        ctypes.windll.kernel32.CloseHandle(handle)
    except (AttributeError, OSError):
        logger.debug("Could not close single-instance mutex handle", exc_info=True)


def _is_health_ready(port: int) -> bool:
    try:
        with _LOOPBACK_OPENER.open(f"http://127.0.0.1:{port}/healthz", timeout=1.0) as response:
            payload = response.read(256).decode("utf-8", "replace")
        return '"app":"MailDesk"' in payload.replace(" ", "")
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def _wait_until_ready(port: int, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _is_health_ready(port):
            return True
        time.sleep(0.2)
    return False


def _available_window_size(default_width: int = 1460, default_height: int = 940) -> tuple[int, int]:
    """Choose a window size that fits the current monitor, in DIPs."""
    if os.name != "nt":
        return default_width, default_height
    try:
        import ctypes
        from ctypes import wintypes

        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", wintypes.LONG),
                ("top", wintypes.LONG),
                ("right", wintypes.LONG),
                ("bottom", wintypes.LONG),
            ]

        work = RECT()
        if not ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0):
            return default_width, default_height
        dpi = 96
        try:
            dpi = int(ctypes.windll.user32.GetDpiForSystem())
        except (AttributeError, OSError, ValueError):
            logger.debug("GetDpiForSystem unavailable, using 96 DPI", exc_info=True)
        scale = max(1.0, dpi / 96.0)
        logical_width = (work.right - work.left) / scale
        logical_height = (work.bottom - work.top) / scale
        width = max(980, min(default_width, int(logical_width - 64)))
        height = max(640, min(default_height, int(logical_height - 64)))
        return width, height
    except (AttributeError, OSError, ValueError):
        return default_width, default_height


def _is_port_open(port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex(("127.0.0.1", port)) == 0


class _UvicornThread(threading.Thread):
    def __init__(self, application, port: int) -> None:
        super().__init__(name="MailDeskServer", daemon=True)
        import uvicorn

        config = uvicorn.Config(
            application,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            access_log=False,
            log_config=None,
        )
        self.server = uvicorn.Server(config)
        # Signal handlers cannot be installed from a non-main thread.
        self.server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

    def run(self) -> None:
        try:
            self.server.run()
        except Exception:
            logger.exception("Local server stopped unexpectedly")

    def stop(self) -> None:
        self.server.should_exit = True


def _close_action(exiting: bool, tray_available: bool) -> str:
    """Decide what the window close button should do.

    Returns "close" when the app is really exiting (or when the tray could not
    be created and closing must keep its old meaning), otherwise "hide".
    """
    if exiting or not tray_available:
        return "close"
    return "hide"


class TrayController:
    """Small wrapper around pystray: open window / sync / compose / quit from tray."""

    def __init__(
        self,
        icon_path: Path,
        window,
        on_exit,
        *,
        on_sync=None,
        on_compose=None,
    ) -> None:
        self.window = window
        self.on_exit = on_exit
        self.on_sync = on_sync
        self.on_compose = on_compose
        self._icon = None
        self._thread: threading.Thread | None = None
        self._notified = False
        self._lock = threading.Lock()
        self._unread = 0
        self._last_mail_notify_at = 0.0
        self._suppressed_count = 0
        try:
            import pystray
            from PIL import Image
        except Exception:
            logger.exception(
                "系统托盘组件不可用（pystray/Pillow 未安装），关闭按钮将退出程序"
            )
            return
        try:
            if not icon_path.is_file():
                logger.warning("托盘图标文件不存在：%s", icon_path)
                return
            image = Image.open(icon_path).convert("RGBA")
            self._icon = pystray.Icon(
                "maildesk",
                image,
                APP_TITLE,
                menu=pystray.Menu(
                    pystray.MenuItem("打开 MailDesk", self._open, default=True),
                    pystray.MenuItem("立即同步", self._sync),
                    pystray.MenuItem("写邮件", self._compose),
                    pystray.Menu.SEPARATOR,
                    pystray.MenuItem("退出", self._exit),
                ),
            )
        except Exception:
            logger.exception("创建托盘图标失败")
            self._icon = None

    @property
    def available(self) -> bool:
        return self._icon is not None

    def start(self) -> None:
        if self._icon is None:
            return
        self._thread = threading.Thread(
            target=self._run, name="MailDeskTray", daemon=True
        )
        self._thread.start()
        logger.info("System tray icon started")

    def _run(self) -> None:
        try:
            self._icon.run()
        except Exception:
            logger.exception("托盘图标循环意外结束")

    def _open(self, _icon=None, _item=None) -> None:
        try:
            _wake_window(self.window)
        except Exception:
            logger.exception("从托盘恢复窗口失败")

    def _sync(self, _icon=None, _item=None) -> None:
        if not callable(self.on_sync):
            return
        try:
            self.on_sync()
        except Exception:
            logger.exception("从托盘触发立即同步失败")

    def _compose(self, _icon=None, _item=None) -> None:
        try:
            _wake_window(self.window)
        except Exception:
            logger.exception("从托盘恢复窗口失败")
        if not callable(self.on_compose):
            return
        try:
            self.on_compose()
        except Exception:
            logger.exception("从托盘触发写邮件失败")

    def _exit(self, _icon=None, _item=None) -> None:
        try:
            self.on_exit()
        except Exception:
            logger.exception("托盘退出操作失败")

    def update_unread(self, unread: int) -> str:
        """Update tray hover tooltip with the current unread message count."""
        count = max(0, int(unread))
        title = f"{APP_TITLE} ({count} 封未读)" if count > 0 else APP_TITLE
        with self._lock:
            self._unread = count
            icon = self._icon
        if icon is not None:
            try:
                icon.title = title
            except Exception:
                logger.debug("更新托盘悬停提示失败", exc_info=True)
        return title

    def notify_new_mail(
        self,
        count: int,
        *,
        subject: str = "",
        sender: str = "",
        min_interval: float = 30.0,
    ) -> bool:
        """Show a coalesced desktop notification for newly synced unread mail."""
        incoming = max(0, int(count))
        if incoming <= 0:
            return False
        now = time.monotonic()
        with self._lock:
            icon = self._icon
            if icon is None:
                return False
            if (
                self._last_mail_notify_at > 0.0
                and (now - self._last_mail_notify_at) < max(0.0, float(min_interval))
            ):
                self._suppressed_count += incoming
                return False
            total = incoming + self._suppressed_count
            self._suppressed_count = 0
            self._last_mail_notify_at = now

        clean_subject = (subject or "").strip()
        clean_sender = (sender or "").strip()
        title = f"收到 {total} 封新邮件"
        if total == 1 and (clean_subject or clean_sender):
            if clean_sender and clean_subject:
                message = f"{clean_sender}：{clean_subject}"
            else:
                message = clean_subject or clean_sender
        elif clean_sender and clean_subject:
            message = f"最新：{clean_sender} - {clean_subject}"
        elif clean_subject:
            message = f"最新：{clean_subject}"
        else:
            message = "点击系统托盘图标打开 MailDesk 查看。"
        try:
            icon.notify(message[:200], title)
            return True
        except Exception:
            logger.debug("托盘新邮件通知失败", exc_info=True)
            return False

    def notify_hidden(self) -> None:
        """Show a balloon once, so the first close does not look like a crash."""
        if self._icon is None or self._notified:
            return
        self._notified = True
        try:
            self._icon.notify(
                "MailDesk 仍在后台运行，右键托盘图标可以退出。",
                "已最小化到系统托盘",
            )
        except Exception:
            logger.debug("托盘气泡提示失败", exc_info=True)

    def stop(self) -> None:
        icon = self._icon
        if icon is None:
            return
        self._icon = None
        try:
            icon.stop()
            logger.info("System tray icon stopped")
        except Exception:
            logger.debug("停止托盘图标失败", exc_info=True)


def main() -> int:
    _enable_high_dpi()
    port = DEFAULT_PORT
    os.environ["MAILDESK_PORT"] = str(port)
    os.environ["MAILDESK_DESKTOP"] = "1"

    try:
        from app.config import DATA_DIR, ensure_dirs
    except ImportError:
        _fatal("MailDesk 启动失败", "应用组件缺失，请重新安装 MailDesk。\n\n" + traceback.format_exc())
        return 1

    try:
        ensure_dirs()
        _configure_logging(DATA_DIR)
    except OSError:
        logger.debug("Could not configure rotating file logger", exc_info=True)

    mutex_handle, mutex_exists = _acquire_single_instance_mutex(port)
    if mutex_exists:
        if _wait_until_ready(port, timeout=5.0):
            _request_wake(port)
        logger.info("Another MailDesk desktop instance is already running; exiting")
        _release_single_instance_mutex(mutex_handle)
        return 0

    application = None
    server_thread: _UvicornThread | None = None
    external_instance = False
    if _is_port_open(port):
        if _is_health_ready(port):
            if _request_wake(port):
                logger.info(
                    "Woke existing MailDesk desktop instance on port %s; exiting", port
                )
                _release_single_instance_mutex(mutex_handle)
                return 0
            external_instance = True
            logger.info("Attaching to an already running MailDesk instance on port %s", port)
        else:
            _fatal(
                "MailDesk 无法启动",
                f"本地端口 {port} 已被其他程序占用。\n\n"
                "请关闭占用该端口的程序后重试。MailDesk 需要固定端口来完成 OAuth 回调。",
            )
            _release_single_instance_mutex(mutex_handle)
            return 2
    else:
        try:
            from app.main import create_app

            application = create_app()
            server_thread = _UvicornThread(application, port)
            server_thread.start()
        except Exception:  # noqa: BLE001
            _fatal("MailDesk 启动失败", "无法启动本地服务：\n\n" + traceback.format_exc())
            _release_single_instance_mutex(mutex_handle)
            return 3
        if not _wait_until_ready(port):
            if server_thread:
                server_thread.stop()
            _fatal("MailDesk 启动失败", "本地服务启动超时。请查看数据目录中的 maildesk.log。")
            _release_single_instance_mutex(mutex_handle)
            return 4

    try:
        import webview
    except (ImportError, OSError, RuntimeError):
        if server_thread:
            server_thread.stop()
        _fatal(
            "缺少桌面组件",
            "未能加载 WebView2 桌面组件。\n\n"
            "请确认 Windows 已安装 Microsoft Edge WebView2 Runtime，然后重新启动 MailDesk。",
        )
        _release_single_instance_mutex(mutex_handle)
        return 5

    icon_path = PROJECT_ROOT / "assets" / "maildesk.ico"
    if getattr(sys, "frozen", False):
        icon_path = Path(sys._MEIPASS) / "assets" / "maildesk.ico"

    tray: TrayController | None = None
    try:
        (DATA_DIR / "webview").mkdir(parents=True, exist_ok=True)
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        webview.settings["ALLOW_DOWNLOADS"] = True
        window_width, window_height = _available_window_size()
        logger.info("Creating desktop window at %sx%s DIP", window_width, window_height)
        window = webview.create_window(
            APP_TITLE,
            f"http://127.0.0.1:{port}/",
            width=window_width,
            height=window_height,
            min_size=(min(1080, window_width), min(700, window_height)),
            resizable=True,
            text_select=True,
            background_color="#f5f3ee",
        )
        if application is not None:
            application.state.wake_callback = lambda: _wake_window(window)
            application.state.theme_callback = lambda theme: _set_window_dark_titlebar(
                window, str(theme).strip().lower() == "dark"
            )

        def sync_initial_theme() -> None:
            try:
                active = window.evaluate_js("document.documentElement.dataset.theme || 'light'")
                _set_window_dark_titlebar(window, str(active).strip().lower() == "dark")
            except Exception:
                logger.debug("Could not sync initial window title bar theme", exc_info=True)

        def log_viewport() -> None:
            try:
                metrics = window.evaluate_js(
                    "JSON.stringify({w:innerWidth,h:innerHeight,dpr:devicePixelRatio,"
                    "screenW:screen.width,screenH:screen.height,docW:document.documentElement.clientWidth})"
                )
                logger.info(
                    "Desktop viewport: %s window=%sx%s", metrics, window.width, window.height
                )
            except Exception:
                logger.debug("Could not read desktop viewport", exc_info=True)

        def on_loaded() -> None:
            sync_initial_theme()
            threading.Timer(1.2, log_viewport).start()

        window.events.loaded += on_loaded

        exit_requested = {"value": False}

        def request_exit() -> None:
            if exit_requested["value"]:
                return
            exit_requested["value"] = True
            logger.info("Exit requested from tray")
            try:
                window.destroy()
            except Exception:
                logger.exception("从托盘退出时关闭窗口失败")
                if tray is not None:
                    tray.stop()

        def dispatch_desktop_action(action: str) -> None:
            handled = False
            try:
                result = window.evaluate_js(
                    "Boolean(window.__maildeskDesktopAction && "
                    f"window.__maildeskDesktopAction({json.dumps(action)}))"
                )
                handled = bool(result)
            except Exception:
                logger.debug(
                    "Direct JS dispatch for tray action %s failed; queuing",
                    action,
                    exc_info=True,
                )
            if not handled and application is not None:
                pending = getattr(application.state, "pending_desktop_actions", None)
                if isinstance(pending, list) and len(pending) < 10:
                    pending.append(action)

        tray = TrayController(
            icon_path,
            window,
            request_exit,
            on_sync=lambda: dispatch_desktop_action("sync"),
            on_compose=lambda: dispatch_desktop_action("compose"),
        )
        if tray.available:
            tray.start()
        else:
            logger.warning("系统托盘不可用，关闭窗口将直接退出程序")

        if application is not None:
            def _on_tray_status(
                unread: int, new_messages: int, subject: str, sender: str
            ) -> bool:
                if tray is None or not tray.available:
                    return False
                tray.update_unread(unread)
                if new_messages > 0:
                    return tray.notify_new_mail(
                        new_messages, subject=subject, sender=sender
                    )
                return False

            application.state.tray_status_callback = _on_tray_status

        def on_closing() -> bool:
            action = _close_action(exit_requested["value"], bool(tray and tray.available))
            if action == "close":
                return True
            try:
                window.hide()
            except Exception:
                logger.exception("隐藏窗口失败，改为直接关闭")
                return True
            if tray is not None:
                tray.notify_hidden()
            logger.info("Window hidden to system tray")
            return False

        window.events.closing += on_closing

        webview.start(
            debug=os.environ.get("MAILDESK_WEBVIEW_DEBUG") == "1",
            private_mode=False,
            storage_path=str(DATA_DIR / "webview"),
            icon=str(icon_path) if icon_path.exists() else None,
        )
    except Exception:  # noqa: BLE001
        _fatal("MailDesk 窗口启动失败", "无法创建应用窗口：\n\n" + traceback.format_exc())
        if server_thread:
            server_thread.stop()
        return 6
    finally:
        if application is not None:
            application.state.wake_callback = None
            application.state.tray_status_callback = None
            application.state.theme_callback = None
        if tray is not None:
            tray.stop()
        if server_thread:
            server_thread.stop()
            server_thread.join(timeout=4)
        _release_single_instance_mutex(mutex_handle)
        if not external_instance:
            logger.info("MailDesk stopped")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(0) from None
