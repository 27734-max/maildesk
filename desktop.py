"""Native desktop entry point for MailDesk.

This module starts the loopback-only FastAPI server in a background thread and
presents the UI in a WebView2 desktop window. It is the entry point used by the
packaged MailDesk.exe.
"""

from __future__ import annotations

import ctypes
import logging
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
PROJECT_ROOT = Path(__file__).resolve().parent


def _enable_high_dpi() -> None:
    """Keep WebView2 layout and Windows window scaling in sync on HiDPI screens."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _fatal(title: str, message: str) -> None:
    logging.exception("%s: %s", title, message)
    if os.name == "nt":
        try:
            ctypes.windll.user32.MessageBoxW(None, message, title, 0x10)
            return
        except Exception:
            pass
    print(f"{title}\n\n{message}", file=sys.stderr)


def _is_health_ready(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1.0) as response:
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
        except Exception:
            pass
        scale = max(1.0, dpi / 96.0)
        logical_width = (work.right - work.left) / scale
        logical_height = (work.bottom - work.top) / scale
        width = max(980, min(default_width, int(logical_width - 64)))
        height = max(640, min(default_height, int(logical_height - 64)))
        return width, height
    except Exception:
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
            logging.exception("Local server stopped unexpectedly")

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
    """Small wrapper around pystray: open window / quit from the notification area."""

    def __init__(self, icon_path: Path, window, on_exit) -> None:
        self.window = window
        self.on_exit = on_exit
        self._icon = None
        self._thread: threading.Thread | None = None
        self._notified = False
        try:
            import pystray
            from PIL import Image
        except Exception:
            logging.exception(
                "系统托盘组件不可用（pystray/Pillow 未安装），关闭按钮将退出程序"
            )
            return
        try:
            if not icon_path.is_file():
                logging.warning("托盘图标文件不存在：%s", icon_path)
                return
            image = Image.open(icon_path).convert("RGBA")
            self._icon = pystray.Icon(
                "maildesk",
                image,
                APP_TITLE,
                menu=pystray.Menu(
                    pystray.MenuItem("打开 MailDesk", self._open, default=True),
                    pystray.Menu.SEPARATOR,
                    pystray.MenuItem("退出", self._exit),
                ),
            )
        except Exception:
            logging.exception("创建托盘图标失败")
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
        logging.info("System tray icon started")

    def _run(self) -> None:
        try:
            self._icon.run()
        except Exception:
            logging.exception("托盘图标循环意外结束")

    def _open(self, _icon=None, _item=None) -> None:
        try:
            self.window.show()
            self.window.restore()
        except Exception:
            logging.exception("从托盘恢复窗口失败")

    def _exit(self, _icon=None, _item=None) -> None:
        try:
            self.on_exit()
        except Exception:
            logging.exception("托盘退出操作失败")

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
            logging.debug("托盘气泡提示失败", exc_info=True)

    def stop(self) -> None:
        icon = self._icon
        if icon is None:
            return
        self._icon = None
        try:
            icon.stop()
            logging.info("System tray icon stopped")
        except Exception:
            logging.debug("停止托盘图标失败", exc_info=True)


def main() -> int:
    _enable_high_dpi()
    port = DEFAULT_PORT
    os.environ["MAILDESK_PORT"] = str(port)
    os.environ["MAILDESK_DESKTOP"] = "1"

    try:
        from app.config import DATA_DIR, ensure_dirs
    except Exception:
        _fatal("MailDesk 启动失败", "应用组件缺失，请重新安装 MailDesk。\n\n" + traceback.format_exc())
        return 1

    try:
        ensure_dirs()
        logging.basicConfig(
            filename=str(DATA_DIR / "maildesk.log"),
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            encoding="utf-8",
        )
    except OSError:
        pass

    server_thread: _UvicornThread | None = None
    external_instance = False
    if _is_port_open(port):
        if _is_health_ready(port):
            external_instance = True
            logging.info("Attaching to an already running MailDesk instance on port %s", port)
        else:
            _fatal(
                "MailDesk 无法启动",
                f"本地端口 {port} 已被其他程序占用。\n\n"
                "请关闭占用该端口的程序后重试。MailDesk 需要固定端口来完成 OAuth 回调。",
            )
            return 2
    else:
        try:
            from app.main import create_app

            application = create_app()
            server_thread = _UvicornThread(application, port)
            server_thread.start()
        except Exception:
            _fatal("MailDesk 启动失败", "无法启动本地服务：\n\n" + traceback.format_exc())
            return 3
        if not _wait_until_ready(port):
            if server_thread:
                server_thread.stop()
            _fatal("MailDesk 启动失败", "本地服务启动超时。请查看数据目录中的 maildesk.log。")
            return 4

    try:
        import webview
    except Exception:
        if server_thread:
            server_thread.stop()
        _fatal(
            "缺少桌面组件",
            "未能加载 WebView2 桌面组件。\n\n"
            "请确认 Windows 已安装 Microsoft Edge WebView2 Runtime，然后重新启动 MailDesk。",
        )
        return 5

    icon_path = PROJECT_ROOT / "assets" / "maildesk.ico"
    if getattr(sys, "frozen", False):
        icon_path = Path(sys._MEIPASS) / "assets" / "maildesk.ico"  # noqa: SLF001

    tray: TrayController | None = None
    try:
        (DATA_DIR / "webview").mkdir(parents=True, exist_ok=True)
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        webview.settings["ALLOW_DOWNLOADS"] = True
        window_width, window_height = _available_window_size()
        logging.info("Creating desktop window at %sx%s DIP", window_width, window_height)
        window = webview.create_window(
            APP_TITLE,
            f"http://127.0.0.1:{port}/",
            width=window_width,
            height=window_height,
            min_size=(min(1080, window_width), min(700, window_height)),
            resizable=True,
            text_select=True,
            background_color="#edf2f0",
        )

        def log_viewport() -> None:
            try:
                metrics = window.evaluate_js(
                    "JSON.stringify({w:innerWidth,h:innerHeight,dpr:devicePixelRatio,"
                    "screenW:screen.width,screenH:screen.height,docW:document.documentElement.clientWidth})"
                )
                logging.info(
                    "Desktop viewport: %s window=%sx%s", metrics, window.width, window.height
                )
            except Exception:
                logging.debug("Could not read desktop viewport", exc_info=True)

        window.events.loaded += lambda: threading.Timer(1.2, log_viewport).start()

        exit_requested = {"value": False}

        def request_exit() -> None:
            if exit_requested["value"]:
                return
            exit_requested["value"] = True
            logging.info("Exit requested from tray")
            try:
                window.destroy()
            except Exception:
                logging.exception("从托盘退出时关闭窗口失败")
                if tray is not None:
                    tray.stop()

        tray = TrayController(icon_path, window, request_exit)
        if tray.available:
            tray.start()
        else:
            logging.warning("系统托盘不可用，关闭窗口将直接退出程序")

        def on_closing() -> bool:
            action = _close_action(exit_requested["value"], bool(tray and tray.available))
            if action == "close":
                return True
            try:
                window.hide()
            except Exception:
                logging.exception("隐藏窗口失败，改为直接关闭")
                return True
            if tray is not None:
                tray.notify_hidden()
            logging.info("Window hidden to system tray")
            return False

        window.events.closing += on_closing

        webview.start(
            debug=os.environ.get("MAILDESK_WEBVIEW_DEBUG") == "1",
            private_mode=False,
            storage_path=str(DATA_DIR / "webview"),
            icon=str(icon_path) if icon_path.exists() else None,
        )
    except Exception:
        _fatal("MailDesk 窗口启动失败", "无法创建应用窗口：\n\n" + traceback.format_exc())
        if server_thread:
            server_thread.stop()
        return 6
    finally:
        if tray is not None:
            tray.stop()
        if server_thread:
            server_thread.stop()
            server_thread.join(timeout=4)
        if not external_instance:
            logging.info("MailDesk stopped")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(0)
