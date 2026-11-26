"""Launch MailDesk as a local desktop-style application.

The HTTP server binds to loopback only. On Windows, Microsoft Edge (or Chrome)
is opened in app-window mode when available; otherwise the default browser is
used.
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent


def choose_port(value: str | None) -> int:
    if value:
        port = int(value)
    else:
        port = int(os.environ.get("MAILDESK_PORT", "8765"))
    if not 1 <= port <= 65535:
        raise ValueError("端口必须在 1 到 65535 之间。")
    return port


def health_url(port: int) -> str:
    return f"http://127.0.0.1:{port}/healthz"


def app_url(port: int) -> str:
    return f"http://127.0.0.1:{port}/"


def is_port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def is_maildesk_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(health_url(port), timeout=1.2) as response:
            payload = response.read(200).decode("utf-8", "replace")
        return '"app":"MailDesk"' in payload.replace(" ", "")
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def wait_until_ready(port: int, timeout: float = 25.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if is_maildesk_running(port):
            return True
        time.sleep(0.25)
    return False


def find_browser() -> str | None:
    candidates: list[str] = []
    for env_name in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(env_name)
        if not base:
            continue
        candidates.extend(
            [
                str(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
                str(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"),
            ]
        )
    for candidate in candidates:
        if Path(candidate).exists():
            return candidate
    for name in ("msedge", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


def open_window(url: str) -> None:
    browser = find_browser()
    if browser:
        try:
            subprocess.Popen(
                [
                    browser,
                    f"--app={url}",
                    "--window-size=1440,940",
                    "--no-first-run",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except OSError:
            pass
    webbrowser.open(url)


def open_when_ready(port: int, app_mode: bool = True) -> None:
    if wait_until_ready(port):
        if app_mode:
            open_window(app_url(port))
        else:
            webbrowser.open(app_url(port))
    else:
        print(f"\n[!] 服务启动较慢，请手动在浏览器打开：{app_url(port)}\n")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="启动 MailDesk 本地邮箱客户端")
    parser.add_argument("--port", default=None, help="本地监听端口，默认 8765")
    parser.add_argument(
        "--no-browser", action="store_true", help="只启动服务，不打开应用窗口"
    )
    parser.add_argument(
        "--no-window", action="store_true", help="使用默认浏览器而不是应用窗口模式"
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        port = choose_port(args.port)
    except ValueError as exc:
        print(f"端口配置错误：{exc}")
        return 2

    os.environ["MAILDESK_PORT"] = str(port)

    if is_port_open(port):
        if is_maildesk_running(port):
            print(f"MailDesk 已经在运行：{app_url(port)}")
            if not args.no_browser:
                if args.no_window:
                    webbrowser.open(app_url(port))
                else:
                    open_window(app_url(port))
            return 0
        print(f"端口 {port} 已被其他程序占用。")
        print("请关闭占用该端口的程序，或使用 --port 指定其他端口重新启动。")
        print(
            "注意：更换端口后，OAuth 回调地址也会随之改变，需要同步更新应用注册中的重定向 URI。"
        )
        return 3

    try:
        import uvicorn

        from app.config import DATA_DIR
        from app.main import create_app
    except ModuleNotFoundError as exc:
        print("缺少运行依赖：" + str(exc))
        print("请运行：.venv\\Scripts\\python.exe -m pip install -r requirements.txt")
        return 4

    print()
    print("  MailDesk · 邮枢")
    print("  ─────────────────────────────────────────")
    print(f"  本地地址   {app_url(port)}")
    print(f"  数据目录   {DATA_DIR}")
    print("  隐私说明   服务仅监听 127.0.0.1；邮件直连服务商")
    print("  关闭方式   关闭此窗口，或在窗口中按 Ctrl+C")
    print()

    if not args.no_browser:
        thread = threading.Thread(
            target=open_when_ready,
            args=(port, not args.no_window),
            daemon=True,
        )
        thread.start()

    application = create_app()
    uvicorn.run(
        application,
        host="127.0.0.1",
        port=port,
        log_level="info",
        access_log=False,
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nMailDesk 已停止。")
        raise SystemExit(0)
