from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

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
