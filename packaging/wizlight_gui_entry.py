"""Frozen desktop entrypoint for WizLight."""

import sys
import tempfile
from pathlib import Path

from src.core.async_runtime import configure_event_loop_policy


configure_event_loop_policy()

from src.core.config import Config  # noqa: E402
from src.gui.modern_app import WizLightModernGUI, main  # noqa: E402


def smoke_test():
    """Exercise the bundled desktop UI without reading the user's lights or starting capture."""
    with tempfile.TemporaryDirectory(prefix="wizlight-smoke-") as directory:
        gui = WizLightModernGUI(config=Config(_config_path=Path(directory) / "config.json"))
        try:
            gui._present_window()
            if gui._current_view != "bulbs":
                raise RuntimeError("Expected first-run bulb setup")
            for key in ("lights", "sync", "tools", "bulbs"):
                gui._view_buttons[key].invoke()
                gui.root.update()
                if gui._current_view != key:
                    raise RuntimeError(f"Could not open {key}")
            if not gui._tray or not gui._tray.is_running:
                raise RuntimeError("Tray failed to start")
            gui.root.withdraw()
            gui._minimized_to_tray = True
            gui._tray.on_show()
            gui.root.update()
            if gui._minimized_to_tray or gui.root.state() == "withdrawn":
                raise RuntimeError("Tray restore failed")
        finally:
            gui._quit_app()


if __name__ == "__main__":
    if "--smoke-test" in sys.argv:
        smoke_test()
    else:
        main()
