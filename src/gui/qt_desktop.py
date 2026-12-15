"""Qt desktop integrations. Network and microphone operations stay off the GUI thread."""
from __future__ import annotations

import asyncio
import copy
import json
import sys
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFileDialog, QMenu, QMessageBox, QSystemTrayIcon

from src import __version__
from src.core.bulb_controller import PRESETS
from src.core.device_identity import mac_identity
from src.core.diagnostics import build_diagnostics_report
from src.features.bulb_recovery import fetch_fresh_identity, recover_saved_bulbs
from src.features.clap_detector import ClapConfig, ClapDetector


async def check_lights(controller, bulbs, *, recover=False):
    """Read fresh identities without clearing the running engine's mapper cache."""
    async def probe(bulb):
        state = await asyncio.wait_for(controller.get_state(bulb.ip), 1.8)
        expected = mac_identity(bulb.mac)
        if expected and await fetch_fresh_identity(controller, bulb.ip) != expected:
            return None
        return state

    replies = await asyncio.gather(*(probe(b) for b in bulbs), return_exceptions=True)
    states = {b.ip: state for b, state in zip(bulbs, replies)
              if state is not None and not isinstance(state, BaseException)}
    missing = {b.ip for b in bulbs if b.screen_sync_enabled and b.ip not in states and mac_identity(b.mac)}
    moves = await recover_saved_bulbs(controller, bulbs, target_ips=missing) if recover and missing else []
    return states, moves


def link_summary(links):
    lines = []
    for link in links:
        text = [link["ip"]]
        if link.get("paused"):
            text.append("idle")
        elif not link.get("reachable"):
            text.append("no recent reply")
        for key, fmt in (("rtt_ms", "{:.0f} ms RTT"), ("awake_pct", "{:.0f}% awake"),
                         ("confirm_ms", "{:.0f} ms to confirm"), ("rssi", "{} dBm"),
                         ("max_reply_gap_ms", "longest gap {:.0f} ms")):
            if link.get(key) is not None:
                text.append(fmt.format(link[key]))
        text.append(f"{link['confirmed']}/{link['updates']} confirmed")
        if link.get("stale_events"):
            text.append(f"{link['recoveries']}/{link['stale_events']} recoveries")
        lines.append(" · ".join(text))
    return "\n".join(lines) or "Link monitoring is off."


class DesktopActions:
    """Actions shared by the Qt window, keyboard shortcuts and native tray menu."""

    def setup_desktop(self):
        self.reconfigure = QTimer(self, singleShot=True, interval=800)
        self.reconfigure.timeout.connect(self.restart_sync)
        self.poll_lights = QTimer(self, interval=5000)
        self.poll_lights.timeout.connect(self.refresh_dashboard)
        self.watchdog = QTimer(self, interval=30000)
        self.watchdog.timeout.connect(self.check_session)
        self.clapped.connect(self.on_clap, Qt.ConnectionType.QueuedConnection)
        self.tray = None
        self.tray_menu = self.make_menu()
        if not self.offline and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.windowIcon(), self)
            self.tray.setToolTip("WizLight")
            self.tray.setContextMenu(self.tray_menu)
            self.tray.activated.connect(self.tray_clicked)
            self.tray.show()
        self.hide_button.setVisible(self.tray is not None)
        if not self.offline:
            self.poll_lights.start()

    def make_menu(self):
        menu = QMenu(self)

        def action(parent, name, fn):
            item = QAction(name, parent)
            item.triggered.connect(lambda: fn())
            parent.addAction(item)
            return item

        action(menu, "Show WizLight", self.restore_window)
        menu.addSeparator()
        self.tray_sync = action(menu, "Start sync", self.tray_toggle)
        self.tray_clap = action(menu, "Start clap detection", self.toggle_clap)
        self.tray_power = action(menu, "Toggle lights", lambda: self.command("toggle_all"))
        self.tray_levels = menu.addMenu("Brightness")
        for percent in (30, 60, 100):
            action(self.tray_levels, f"{percent}%", lambda p=percent: self.quick_level((255 * p + 50) // 100))
        self.tray_white = menu.addMenu("White temperature")
        for kelvin in (2700, 4000, 6500):
            action(self.tray_white, f"{kelvin} K", lambda k=kelvin: self.quick_white(k))
        self.tray_presets = menu.addMenu("Presets")
        for key in PRESETS:
            action(self.tray_presets, key.title(), lambda k=key: self.preset(k))
        self.tray_monitors = menu.addMenu("Display")
        self.tray_monitors.aboutToShow.connect(self.fill_monitors)
        menu.addSeparator()
        self.tray_quit = action(menu, "Quit WizLight", self.close)
        self.tray_quit.setMenuRole(QAction.MenuRole.NoRole)
        return menu

    def tray_clicked(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.restore_window()

    def restore_window(self):
        if not self.closing:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def tray_toggle(self):
        if not self.sync_active() and not self.targets():
            self.restore_window()
        self.toggle()

    def fill_monitors(self):
        self.tray_monitors.clear()
        for i in range(self.monitor.count()):
            item = self.tray_monitors.addAction(self.monitor.itemText(i))
            item.setCheckable(True)
            item.setChecked(i == self.monitor.currentIndex())
            item.triggered.connect(lambda _, index=i: self.monitor.setCurrentIndex(index))
        self.tray_monitors.addSeparator()
        self.tray_monitors.addAction("Manage displays").triggered.connect(self.manage_displays)

    def manage_displays(self):
        self.restore_window()
        self.show_page("sync")
        self.refresh_monitors()
        self.views["sync"].ensureWidgetVisible(self.monitor)
        self.monitor.setFocus()

    def quick_level(self, value):
        if self.level.value() == value:
            self.command("turn_on_all", value)
        else:
            self.level.setValue(value)

    def quick_white(self, kelvin):
        if self.warmth.value() == kelvin:
            self.command("set_color_temp_all", kelvin, self.level.value())
        else:
            self.warmth.setValue(kelvin)

    def toggle_clap(self):
        if self.pending or self.closing:
            return
        if self.detector:
            detector, self.detector = self.detector, None
            self.config.clap.enabled = False
            self.save()
            self.run_job("Stopping microphone…", asyncio.to_thread(detector.stop),
                         lambda _: self.status.setText("Microphone off."))
            return
        if not self.manual_targets():
            self.status.setText("Verify lights before starting clap detection.")
            return
        options = vars(self.config.clap).copy()
        options.pop("enabled")
        token = object()
        detector = ClapDetector(lambda: self.clapped.emit(token), ClapConfig(**options))

        def listening(_):
            self.detector, self.clap_token = detector, token
            self.config.clap.enabled = True
            self.save()
            self.status.setText("Listening for two claps." if options["double_clap"] else "Listening for one clap.")

        async def start():
            try:
                await asyncio.to_thread(detector.start)
            except Exception as exc:
                raise RuntimeError(f"Microphone could not start. Check input and permission. {exc}") from exc

        self.run_job("Starting microphone…", start(), listening)

    def on_clap(self, token):
        if self.detector is None or token is not self.clap_token or self.pending or self.closing:
            return
        # Stop first so the next screen frame cannot override the power command.
        if self.sync_active():
            self.stop_sync(after=lambda: self.command("toggle_all"))
        else:
            self.command("toggle_all")

    def runtime(self):
        if not self.engine:
            return {}
        return {**self.engine.debug_snapshot, **self.transport.delivery,
                "links": self.transport.fast_sender.link_stats,
                "mapping": {ip: self.controller.get_screen_sync_mapping_flags(ip) for ip in self.active_ips}}

    def export_report(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export diagnostics", "wizlight-diagnostics.json", "JSON (*.json)")
        if not path:
            return
        try:
            report = build_diagnostics_report(
                platform="macos-desktop" if sys.platform == "darwin" else "windows-desktop",
                app_version=__version__, bulbs=[vars(b) for b in self.config.bulbs],
                screen_sync_settings=vars(self.config.screen_sync), runtime_stats=self.runtime(),
                notes=["Qt desktop", "Socket writes do not establish optical response."])
            Path(path).write_text(json.dumps(report, indent=2), encoding="utf-8")
            self.status.setText(f"Saved {path}")
        except (OSError, ValueError, TypeError) as exc:
            self.status.setText(f"Could not export diagnostics. {exc}")

    def review_stale(self):
        def review(ips):
            if not ips:
                self.status.setText("All saved lights replied.")
                return
            names = "\n".join(f"{b.name} ({b.ip})" for b in self.config.bulbs if b.ip in ips)
            if QMessageBox.question(self, "Remove unavailable lights?",
                                    f"These lights may just be off. Remove them from setup?\n\n{names}",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                    QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Yes:
                count = self.config.remove_bulbs(ips)
                self.verified.difference_update(ips)
                self.render_bulbs()
                self.status.setText(f"Removed {count} saved lights.")
            else:
                self.status.setText("No lights removed.")

        self.run_job("Checking saved addresses…", self.controller.find_stale_bulbs([b.ip for b in self.config.bulbs]), review)

    def cancel_check(self):
        if self.check_future is not None:
            self.check_future.cancel()
            self.check_future = None

    def refresh_dashboard(self):
        if self.isVisible() and self.pages.currentWidget() is self.views["bulbs"] and not self.sync_active():
            self.begin_check(False)

    def check_session(self):
        if self.sync_active():
            self.begin_check(True)

    def begin_check(self, recover):
        if self.manual_future is not None or self.manual_latest is not None:
            return
        if self.pending or self.closing or self.check_future is not None or not self.config.bulbs:
            return
        bulbs = copy.deepcopy(self.config.bulbs)
        self.check_future = self.runner.submit(check_lights(self.controller, bulbs, recover=recover))
        self.check_live = self.sync_active()

    def finish_check(self):
        if self.check_future is None or not self.check_future.done():
            return
        future, self.check_future = self.check_future, None
        try:
            states, moves = future.result()
            self.apply_check(states, moves)
        except Exception as exc:
            self.status.setText(f"Light check failed. {exc}")

    def apply_check(self, states, moves):
        if self.pending or self.closing or self.sync_active() != self.check_live:
            return
        self.verified = set(states)
        moved = 0
        if moves:
            moved = self.config.reassign_bulb_addresses([(m.old_ip, m.new_ip, m.mac) for m in moves])
            if moved:
                self.verified.update(m.new_ip for m in moves)
                self.render_bulbs()
                self.status.setText(f"Recovered {moved} light addresses.")
        self.display_states(states)
        if self.check_live and (moved or set(self.targets()) != self.active_ips):
            self.restart_sync()
        else:
            self.update_actions()
