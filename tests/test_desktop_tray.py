from __future__ import annotations

import ctypes
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import desktop
from desktop import TrayController, _close_action


def test_close_button_hides_only_when_tray_is_available():
    assert _close_action(exiting=False, tray_available=True) == "hide"
    assert _close_action(exiting=True, tray_available=True) == "close"
    assert _close_action(exiting=False, tray_available=False) == "close"
    assert _close_action(exiting=True, tray_available=False) == "close"


class _FakeWindow:
    def __init__(self) -> None:
        self.shown = 0
        self.restored = 0
        self.hidden = 0

    def show(self) -> None:
        self.shown += 1

    def restore(self) -> None:
        self.restored += 1

    def hide(self) -> None:
        self.hidden += 1


def test_tray_controller_degrades_when_icon_is_missing():
    base = Path(tempfile.mkdtemp(prefix="maildesk-tray-"))
    try:
        window = _FakeWindow()
        tray = TrayController(base / "missing.ico", window, lambda: None)
        assert tray.available is False
        # All operations must be safe no-ops instead of raising.
        tray.start()
        tray.notify_hidden()
        tray.stop()
        assert window.shown == 0
        assert window.hidden == 0
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_tray_open_restores_the_window():
    icon = Path(__file__).resolve().parent.parent / "assets" / "maildesk.ico"
    if not icon.is_file():
        return
    window = _FakeWindow()
    tray = TrayController(icon, window, lambda: None)
    if not tray.available:
        return
    try:
        tray._open()
        assert window.shown == 1
        assert window.restored == 1
    finally:
        tray.stop()


@pytest.mark.parametrize(("payload", "theme"), [({"theme": " DARK "}, "dark"), ({}, "light")])
def test_desktop_theme_reports_resolved_appearance(client, payload, theme):
    callback = Mock(return_value=True)
    client.app.state.theme_callback = callback
    response = client.post("/api/desktop/theme", json=payload)
    assert response.status_code == 200
    assert response.json() == {"ok": True, "theme": theme, "applied": True}
    callback.assert_called_once_with(theme)


@pytest.mark.parametrize("callback", [None, Mock(return_value=False), Mock(side_effect=OSError)])
def test_desktop_theme_is_best_effort(client, callback):
    client.app.state.theme_callback = callback
    response = client.post("/api/desktop/theme", json={"theme": "dark"})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "theme": "dark", "applied": False}


def test_desktop_theme_requires_session_token(client):
    callback = Mock()
    client.app.state.theme_callback = callback
    del client.headers["X-MailDesk-Token"]
    assert client.post("/api/desktop/theme", json={"theme": "dark"}).status_code == 401
    callback.assert_not_called()


@pytest.mark.parametrize(
    ("dark", "legacy", "caption", "text"),
    [
        (True, False, 0x171919, 0xDCE3E6),
        (False, False, 0xEEF3F5, 0x232526),
        (True, True, 0x171919, 0xDCE3E6),
    ],
)
def test_titlebar_sets_immersive_mode_and_caption_colors(monkeypatch, dark, legacy, caption, text):
    # Use a synthetic WinForms handle and a stub DWM; no native window or OS call is needed.
    hwnd = 0x12345
    window = SimpleNamespace(native=SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: hwnd)))
    calls = []

    def set_attribute(handle, attr, data, size):
        assert handle.value == hwnd
        assert size == ctypes.sizeof(ctypes.c_uint32)
        calls.append(
            (attr.value, ctypes.cast(data, ctypes.POINTER(ctypes.c_uint32)).contents.value)
        )
        return -1 if legacy and attr.value in (20, 35, 36) else 0

    monkeypatch.setattr(desktop, "os", SimpleNamespace(name="nt"))
    dwm = SimpleNamespace(DwmSetWindowAttribute=set_attribute)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(dwmapi=dwm), raising=False)
    assert desktop._set_window_dark_titlebar(window, dark) is True
    expected = [(20, int(dark))]
    if legacy:
        expected.append((19, int(dark)))
    assert calls == [*expected, (35, caption), (36, text)]


@pytest.mark.parametrize(("platform", "hwnd"), [("posix", 101), ("nt", 0)])
def test_titlebar_without_native_window_skips_dwm(monkeypatch, platform, hwnd):
    monkeypatch.setattr(desktop, "os", SimpleNamespace(name=platform))
    lookup = Mock(return_value=hwnd)
    monkeypatch.setattr(desktop, "_find_window_hwnd", lookup)
    dwm = Mock()
    monkeypatch.setattr(ctypes, "windll", dwm, raising=False)
    assert desktop._set_window_dark_titlebar(None, True) is False
    assert lookup.call_count == int(platform == "nt")
    assert not dwm.mock_calls
