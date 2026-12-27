"""The window icon needs different handling on macOS, where Tk ignores .ico artwork."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.gui import modern_app
from src.gui.modern_app import WizLightModernGUI


def _gui():
    return SimpleNamespace(root=Mock(), _asset_path=WizLightModernGUI._asset_path)


@pytest.fixture
def appkit(monkeypatch):
    ours, other = Mock(), Mock()
    ours.title.return_value = "WizLight"
    other.title.return_value = ""
    fake = Mock()
    fake.NSApplication.sharedApplication.return_value.windows.return_value = [other, ours]
    monkeypatch.setitem(sys.modules, "AppKit", fake)
    monkeypatch.setattr(modern_app.sys, "platform", "darwin")
    return SimpleNamespace(module=fake, ours=ours, other=other)


def test_windows_keeps_using_the_ico(monkeypatch):
    monkeypatch.setattr(modern_app.sys, "platform", "win32")
    gui = _gui()
    WizLightModernGUI._apply_window_icon(gui)
    (path,), _ = gui.root.iconbitmap.call_args
    assert Path(path).name == "wizlight.ico"


def test_macos_sets_dock_and_title_bar_artwork(appkit):
    gui = _gui()
    gui.root.title.return_value = "WizLight"
    WizLightModernGUI._apply_window_icon(gui)

    (path,), _ = gui.root.iconbitmap.call_args
    assert Path(path).name == "wizlight_icon.png"
    app = appkit.module.NSApplication.sharedApplication.return_value
    app.setApplicationIconImage_.assert_called_once()
    appkit.ours.standardWindowButton_.return_value.setImage_.assert_called_once()
    appkit.other.standardWindowButton_.assert_not_called()


def test_macos_app_bundle_keeps_its_own_dock_icon(appkit, monkeypatch):
    monkeypatch.setattr(modern_app.sys, "frozen", True, raising=False)
    gui = _gui()
    gui.root.title.return_value = "WizLight"
    gui._asset_path = lambda *parts: Path(modern_app.__file__).resolve().parents[2].joinpath(*parts)
    WizLightModernGUI._apply_window_icon(gui)

    app = appkit.module.NSApplication.sharedApplication.return_value
    app.setApplicationIconImage_.assert_not_called()
    appkit.ours.standardWindowButton_.return_value.setImage_.assert_called_once()


def test_icon_failure_does_not_stop_startup(appkit):
    appkit.module.NSImage.alloc.side_effect = RuntimeError("no AppKit")
    WizLightModernGUI._apply_window_icon(_gui())
