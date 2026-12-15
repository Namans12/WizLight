"""Measure synthetic desktop page-switch time; does not control lights."""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.config import Config  # noqa: E402



def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=60)
    parser.add_argument("--prebuild", action="store_true", help="Finish normal idle page preparation before timing")
    parser.add_argument("--qt", action="store_true", help="Measure the optional PySide6 shell")
    args = parser.parse_args()
    if args.iterations < 1:
        parser.error("--iterations must be positive")

    with tempfile.TemporaryDirectory(prefix="wizlight-ui-benchmark-") as directory:
        config = Config(_config_path=Path(directory) / "config.json")
        if args.qt:
            from PySide6.QtWidgets import QApplication
            from src.gui.qt_preview import Preview

            qt = QApplication([])
            qt.setStyle("Fusion")
            app = Preview(config, offline=True)
            app.show()
            update, close = qt.processEvents, app.close

            def switch(view):
                app.nav[view].click()
        else:
            from src.gui import modern_app

            modern_app.is_tray_available = lambda: False
            app = modern_app.WizLightModernGUI(config=config)
            update, close = app.root.update, app._on_close

            def switch(view):
                app._view_buttons[view].invoke()
        try:
            update()
            if args.prebuild and not args.qt:
                while True:
                    app._prebuild_next_page()
                    if app._prebuild_after_id is None:
                        break
                    app.root.after_cancel(app._prebuild_after_id)
                    update()
            views = ("lights", "bulbs", "tools", "sync")
            samples = []
            callback_samples = []
            for index in range(args.iterations):
                started = time.perf_counter()
                switch(views[index % len(views)])
                callback_samples.append((time.perf_counter() - started) * 1000)
                update()
                samples.append((time.perf_counter() - started) * 1000)
            ordered = sorted(samples)
            print(json.dumps({
                "ui": "Qt" if args.qt else "Tk",
                "scope": "synthetic page navigation and event processing; no capture, network or lights",
                "iterations": len(samples),
                "prebuilt": args.prebuild,
                "callback_median_ms": round(statistics.median(callback_samples), 2),
                "median_ms": round(statistics.median(samples), 2),
                "p95_ms": round(ordered[min(len(ordered) - 1, (95 * len(ordered) + 99) // 100 - 1)], 2),
                "max_ms": round(max(samples), 2),
            }, indent=2))
        finally:
            close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
