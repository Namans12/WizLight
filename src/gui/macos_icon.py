"""Dock and title bar artwork for the macOS GUI."""

from __future__ import annotations

import sys
from pathlib import Path


def apply_macos_icon(root, icon_path: Path) -> None:
    """Show ``icon_path`` in the Dock and beside the window title.

    Tk's iconbitmap() only marks the window as representing a file, so macOS draws that
    file's generic document icon, and it never touches the Dock.
    """
    import AppKit

    image = AppKit.NSImage.alloc().initWithContentsOfFile_(str(icon_path))
    if image is None:
        return

    app = AppKit.NSApplication.sharedApplication()
    # An app bundle already has its Dock icon from wizlight.icns.
    if not getattr(sys, "frozen", False):
        app.setApplicationIconImage_(image)

    # A title bar icon only exists once the window represents a file; then swap its artwork.
    root.update_idletasks()
    root.iconbitmap(str(icon_path))
    title_image = image.copy()
    title_image.setSize_((16, 16))
    for window in app.windows():
        if window.title() == root.title():
            button = window.standardWindowButton_(AppKit.NSWindowDocumentIconButton)
            if button is not None:
                button.setImage_(title_image)
