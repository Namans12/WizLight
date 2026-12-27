"""Tk 9 reports an empty menu's index as "", which tkinter before the GH-103685 fix rejects."""

import tkinter
from types import SimpleNamespace

import pytest

from src.gui.ctk_compat import install_tk9_menu_index_patch


def _menu(raw_index):
    def getint(value):
        try:
            return int(value)
        except ValueError:
            raise tkinter.TclError(f'expected integer but got "{value}"') from None

    return SimpleNamespace(_w=".menu", tk=SimpleNamespace(call=lambda *_: raw_index, getint=getint))


@pytest.mark.parametrize(
    ("raw_index", "expected"),
    [("", None), ("none", None), ("0", 0), ("3", 3), (2, 2)],
)
def test_menu_index_accepts_tk8_and_tk9_results(monkeypatch, raw_index, expected):
    monkeypatch.setattr(tkinter.Menu, "index", tkinter.Menu.index)
    install_tk9_menu_index_patch()
    assert tkinter.Menu.index(_menu(raw_index), "end") == expected
