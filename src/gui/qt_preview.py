"""Optional Qt desktop preview. Run with python -m src.gui.qt_preview."""
from __future__ import annotations

import asyncio
import copy
import ipaddress
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QRectF, Signal
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QMessageBox, QPushButton, QScrollArea, QSlider, QStackedWidget,
    QVBoxLayout, QWidget,
)

from src.core.async_runtime import BackgroundAsyncLoop
from src.core.bulb_controller import PRESETS, BulbController
from src.gui.qt_desktop import DesktopActions, link_summary
from src.core.config import Config, SCREEN_SYNC_REGIONS
from src.features.bulb_recovery import fetch_fresh_identity, refresh_verified_targets
from src.features.fast_udp_sender import FastBulbSenderPool
from src.features.screen_sync import build_bulb_color_map, effective_screen_sync_mode, list_monitors, resolve_active_regions
from src.features.screen_sync_v2 import OptimizedScreenSync, build_optimized_capture_config, warm_gpu_backend
from src.features.sync_transport import ScreenSyncTransport, brightness_for_bulbs, prepare_screen_sync_mapping

STYLE = """
QWidget { color: #f4f4fc; font-size: 14px; background: transparent; }
QMainWindow, QMessageBox, QMenu, QStackedWidget, QComboBox QAbstractItemView { background: #10111b; }
QMenu::item { padding: 8px 24px; }
QMenu::item:selected { background: #39325f; }
QMenu::item:disabled { color: #8389a6; }
#rail { background: #171925; border-right: 1px solid #282b40; }
#card { background: #1b1e2d; border: 1px solid #2a2e42; border-radius: 18px; }
#hero { background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #332c60,stop:1 #1f2746);
        border: 1px solid #494572; border-radius: 18px; }
#brand { font-size: 23px; font-weight: 700; }
#title { font-size: 30px; font-weight: 700; }
#heading { font-size: 18px; font-weight: 600; }
#muted { color: #adb4cf; }
#tag { color: #b3a6ff; font-weight: 700; font-size: 12px; letter-spacing: 1px; }
#ok { color: #75e3c2; font-weight: 600; }
QPushButton, QLineEdit, QComboBox { background: #2b3047; border: 1px solid #40465e;
    border-radius: 10px; padding: 10px 15px; min-height: 20px; font-weight: 500; }
QLineEdit { background: #121521; }
QPushButton:hover, QComboBox:hover { background: #383e59; }
QPushButton#nav { background: transparent; border-color: transparent; color: #b9bfd6;
    text-align: left; padding: 12px; }
QPushButton#nav:hover { background: #21263b; }
QPushButton#nav:checked { background: #39325f; color: #eeeaff; }
QPushButton#primary { background: #b8aafa; border-color: #b8aafa; color: #191337; font-weight: 700; }
QPushButton#primary:hover { background: #d4cbff; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus { border-color: #e6e2ff; }
QPushButton#primary:disabled, QPushButton:disabled, QComboBox:disabled, QLineEdit:disabled { background: #26293b; color: #8389a6; border-color: #30354d; }
QComboBox { padding: 6px 13px; }
QComboBox::drop-down { border: 0; width: 24px; }
QComboBox::down-arrow { image: none; }
QCheckBox::indicator { width: 14px; height: 14px; border-radius: 4px; border: 1px solid #8086a3; }
QCheckBox::indicator:checked { background: #b9a8fc; border: 3px solid #6453b0; }
QSlider:disabled { color: #8389a6; }
QSlider::sub-page:horizontal:disabled, QSlider::handle:horizontal:disabled { background: #565876; }
QComboBox QAbstractItemView { selection-background-color: #534781; }
QSlider::groove:horizontal { background: #393d58; height: 6px; border-radius: 3px; }
QSlider::sub-page:horizontal { background: #a190f6; border-radius: 3px; }
QSlider::handle:horizontal { width: 16px; margin: -5px 0; background: #d7ceff; border-radius: 8px; }
QScrollArea { border: none; }
QScrollBar:vertical { background: transparent; width: 9px; }
QScrollBar::handle:vertical { background: #484d69; border-radius: 4px; min-height: 25px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
"""


def label(text, style=""):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName(style)
    return item


def button(text, action, style=""):
    item = QPushButton(text)
    item.setCursor(Qt.CursorShape.PointingHandCursor)
    item.setObjectName(style)
    item.clicked.connect(lambda: action())
    return item


def box(parent, style="card", horizontal=False, padding=20):
    frame = QFrame()
    frame.setObjectName(style)
    layout = (QHBoxLayout if horizontal else QVBoxLayout)(frame)
    layout.setContentsMargins(padding, padding, padding, padding)
    layout.setSpacing(12)
    parent.addWidget(frame)
    return layout


class MenuChoice(QComboBox):
    """Keep a visible disclosure arrow with the dark style on both desktops."""
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#c3b8ff" if self.isEnabled() else "#797e99"), 2))
        x, y = self.width() - 14, self.height() // 2
        painter.drawLine(x - 4, y - 2, x, y + 2)
        painter.drawLine(x, y + 2, x + 4, y - 2)
        painter.end()


class AmbientDisplay(QWidget):
    """Small vector preview. No screen pixels are stored."""
    def __init__(self):
        super().__init__()
        self.setFixedSize(226, 122)
        self.colors = ()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = self.colors or (QColor("#8260ff"), QColor("#f288bd"), QColor("#67e2da"))
        gradient = QLinearGradient(43, 30, 184, 87)
        for index, color in enumerate(colors):
            t = index / max(1, len(colors) - 1)
            gradient.setColorAt(t, color)
            glow = QRadialGradient(53 + t * 120, 58, 53)
            glow.setColorAt(0, color)
            glow.setColorAt(1, QColor(color.red(), color.green(), color.blue(), 0))
            p.fillRect(self.rect(), glow)
        p.setPen(QPen(QColor("#161627"), 5))
        p.drawLine(113, 92, 113, 108)
        p.drawLine(86, 108, 140, 108)
        p.setBrush(gradient)
        p.drawRoundedRect(QRectF(42, 15, 142, 82), 7, 7)
        p.end()


class NoLights(RuntimeError):
    """The capture session has no reachable targets."""


class Preview(QMainWindow, DesktopActions):
    clapped = Signal(object)

    def __init__(self, config: Config, *, offline=False):
        super().__init__()
        self.config = config
        self.offline = offline
        self.detector = self.check_future = None
        self.waiting = self.starting = self.cancel_start = self.stop_failed = False
        self.active_ips = set()
        self.silent_ips = set()
        self.rows = {}
        self.choices = {}
        self.controller = BulbController()
        self.runner = BackgroundAsyncLoop()
        self.pending = self.engine = self.transport = None
        self.verified = set()
        self.closing = False
        self.setWindowTitle("WizLight   /   Qt preview")
        root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
        self.setWindowIcon(QIcon(str(root / "packaging/assets/wizlight_icon.png")))
        self.setStyleSheet(STYLE)
        available = self.screen().availableGeometry()
        self.resize(min(1080, available.width() - 60), min(780, available.height() - 70))
        self.setMinimumSize(840, 580)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        rail = box(layout, "rail", padding=16)
        rail.parentWidget().setFixedWidth(210)
        logo = box(rail, "", True, 4)
        mark = label("")
        mark.setPixmap(self.windowIcon().pixmap(34, 34))
        logo.addWidget(mark)
        logo.addWidget(label("WizLight", "brand"), 1)
        rail.addSpacing(24)
        rail.addWidget(label("   WORKSPACE", "tag"))
        main = QVBoxLayout()
        main.setContentsMargins(24, 20, 24, 16)
        layout.addLayout(main)
        self.pages = QStackedWidget()
        main.addWidget(self.pages)
        self.status = label("Ready", "muted")
        self.status.setWordWrap(True)
        main.addWidget(self.status)
        self.nav = {}
        self.views = {}
        for key, name, build in (
            ("bulbs", "Light setup", self.setup_page), ("sync", "Screen sync", self.sync_page),
            ("lights", "Light controls", self.lights_page), ("clap", "Clap detection", self.clap_page),
            ("tools", "Diagnostics", self.tools_page),
        ):
            nav = button(name, lambda k=key: self.show_page(k), "nav")
            nav.setCheckable(True)
            nav.setShortcut(f"Ctrl+{len(self.nav) + 1}")
            self.nav[key] = nav
            rail.addWidget(nav)
            page = QWidget()
            column = QVBoxLayout(page)
            column.setContentsMargins(4, 4, 12, 12)
            column.setSpacing(16)
            column.addWidget(label(name, "title"))
            build(column)
            column.addStretch()
            view = QScrollArea()
            view.setWidgetResizable(True)
            view.setWidget(page)
            self.views[key] = view
            self.pages.addWidget(view)
        rail.addStretch()
        self.count = label("", "ok")
        rail.addWidget(self.count)
        self.stop = button("Stop sync", self.toggle)
        rail.addWidget(self.stop)
        self.hide_button = button("Minimize to tray", self.hide)
        rail.addWidget(self.hide_button)
        self.mic_status = label("Microphone off", "muted")
        rail.addWidget(self.mic_status)
        self.setup_desktop()
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.timeout.connect(self.save)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(50)
        self.live_timer = QTimer(self)
        self.live_timer.timeout.connect(self.live)
        self.live_timer.start(400)
        self.show_page("sync" if config.bulbs else "bulbs")
        self.render_bulbs()
        self.status.setText(config._load_warning or "Ready")
        if config.bulbs and not offline:
            warm_gpu_backend(config.screen_sync)
            self.verify_saved()

    def show_page(self, key):
        self.pages.setCurrentWidget(self.views[key])
        for name, nav in self.nav.items():
            nav.setChecked(key == name)

    def setup_page(self, column):
        hero = box(column, "hero", True)
        intro = box(hero, "", padding=0)
        intro.addWidget(label("01    /    CONNECT", "tag"))
        intro.addWidget(label("Find your WiZ lights", "brand"))
        tip = label("Pair your lights in the WiZ app. Enable local communication and join the same Wi-Fi network.")
        tip.setWordWrap(True)
        intro.addWidget(tip)
        self.discover = button("Find lights", self.search, "primary")
        intro.addWidget(self.discover, 0, Qt.AlignmentFlag.AlignLeft)
        hero.addWidget(AmbientDisplay())
        manual = box(column, horizontal=True)
        manual.addWidget(label("Add by IP", "heading"))
        self.ip = QLineEdit()
        self.ip.setPlaceholderText("192.168.1.10")
        self.ip.returnPressed.connect(self.add_ip)
        manual.addWidget(self.ip, 1)
        self.manual_add = button("Verify and add", self.add_ip)
        manual.addWidget(self.manual_add)
        group = box(column)
        row = box(group, "", True, 0)
        row.addWidget(label("02    /    VERIFY & ASSIGN", "tag"), 1)
        self.check = button("Check again", self.verify_saved)
        row.addWidget(self.check)
        self.lamps = QVBoxLayout()
        group.addLayout(self.lamps)
        self.stale = button("Review offline", self.review_stale)
        row.insertWidget(1, self.stale)
        self.go = button("Continue to screen sync   →", lambda: self.show_page("sync"), "primary")
        column.addWidget(self.go, 0, Qt.AlignmentFlag.AlignRight)

    def choice(self, parent, title, key, options):
        row = box(parent, "", True, 0)
        row.addWidget(label(title), 1)
        choice = MenuChoice()
        for value, name in options:
            choice.addItem(name, value)
        choice.setAccessibleName(title)
        choice.setCurrentIndex(max(0, choice.findData(getattr(self.config.screen_sync, key))))
        choice.currentIndexChanged.connect(lambda: self.setting(key, choice.currentData()))
        self.choices[key] = choice
        row.addWidget(choice)
        return choice

    def slider(self, parent, title, low, high, value, fmt, setter=None):
        row = box(parent, "", True, 0)
        row.addWidget(label(title), 1)
        number = label(fmt(value), "ok")
        row.addWidget(number)
        slider = QSlider(Qt.Orientation.Horizontal)
        # Fusion's default height can be smaller than our 16px styled thumb,
        # particularly at fractional device scales. Reserve a full hit area.
        slider.setFixedHeight(26)
        slider.setRange(low, high)
        slider.setValue(value)
        slider.setAccessibleName(title)
        slider.valueChanged.connect(lambda n: number.setText(fmt(n)))
        if setter:
            slider.valueChanged.connect(setter)
        parent.addWidget(slider)
        return slider

    def sync_page(self, column):
        hero = box(column, "hero", True)
        info = box(hero, "", padding=0)
        self.state = label("SYNC OFF", "tag")
        info.addWidget(self.state)
        self.summary = label("", "brand")
        info.addWidget(self.summary)
        self.start = button("Start sync", self.toggle, "primary")
        info.addWidget(self.start, 0, Qt.AlignmentFlag.AlignLeft)
        self.display = AmbientDisplay()
        hero.addWidget(self.display)
        panels = box(column, "", True, 0)
        self.settings_panel = panels.parentWidget()
        source = box(panels)
        source.addWidget(label("Picture", "heading"))
        try:
            monitors = [(m["index"], m["label"]) for m in list_monitors()]
        except Exception:
            monitors = []
        if not monitors:
            monitors = [(self.config.screen_sync.monitor, "Default")]
        if all(index != self.config.screen_sync.monitor for index, _ in monitors):
            self.config.screen_sync.monitor = monitors[0][0]
            self.config._load_warning = "Saved display unavailable. Check the display selection."
        self.monitor = self.choice(source, "Display", "monitor", monitors)
        self.choice(source, "Mode", "mode", [("single", "Whole screen"), ("zones", "Regions")])
        self.choice(source, "Motion", "sync_profile", [(p, p.title()) for p in ("auto", "cinema", "action")])
        self.choice(source, "Color model", "mixing_model", [("heuristic", "Heuristic"), ("physical", "Physical")])
        self.choice(source, "Brightness", "brightness_mode", [("follow", "Follow video"), ("constant", "Fixed")])
        self.black_menu = self.choice(source, "Black scenes", "black_scene_mode", [
            ("cinematic", "Cinematic"), ("ambient", "Ambient"), ("hold", "Hold last color")
        ])
        self.local_video = QCheckBox("Local video · this session only")
        self.local_video.setToolTip("Treat pure black as video. Start sync first. Leave off for protected apps.")
        self.local_video.toggled.connect(self.change_local_video)
        source.addWidget(self.local_video)
        self.refresh_black_controls()
        source.addStretch()
        tuning = box(panels)
        tuning.addWidget(label("Fine tuning", "heading"))
        settings = self.config.screen_sync
        self.fps = self.slider(tuning, "Target FPS", 4, 60,
                               settings.max_fps if settings.adaptive_fps else settings.fps,
                               str, lambda n: self.setting("max_fps", n))
        self.slider(tuning, "Smoothing", 5, 85, round(settings.smoothing * 100),
                    lambda n: f"{n}%", lambda n: self.setting("smoothing", n / 100))
        self.slider(tuning, "Color boost", 100, 200, round(settings.color_boost * 100),
                    lambda n: f"{n / 100:.2f}×", lambda n: self.setting("color_boost", n / 100))
        self.fixed = self.slider(tuning, "Fixed brightness", 30, 255, settings.sync_brightness,
                    lambda n: f"{n / 2.55:.0f}%", lambda n: self.setting("sync_brightness", n))
        self.fixed.setEnabled(settings.brightness_mode == "constant")
        for key, name in (("ignore_letterbox", "Ignore black bars"), ("adaptive_fps", "Adaptive frame rate")):
            check = QCheckBox(name)
            check.setChecked(getattr(settings, key))
            check.toggled.connect(lambda value, k=key: self.setting(k, value))
            tuning.addWidget(check)
        tuning.addStretch()
        panels.setStretch(0, 1)
        panels.setStretch(1, 1)
        self.more = button("More sync settings   ▾", self.show_advanced)
        column.addWidget(self.more)
        advanced = box(column)
        self.advanced = advanced.parentWidget()
        self.advanced.hide()
        self.choice(advanced, "Source gamut", "source_color_space", [
            ("auto", "Auto"), ("srgb", "sRGB"), ("display-p3", "Display P3"), ("rec2020", "Rec.2020 gamut")])
        # Use the full-width panel so long light names cannot widen the two-column controls.
        self.rose_menu = self.choice(advanced, "Rose correction", "rose_trim_mac", [])
        self.rose_menu.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.rose_menu.setMinimumContentsLength(20)
        self.rose_menu.setToolTip("For the selected single-white RGBW light in Physical mode (sRGB or Display P3)")
        self.rose_menu.setEnabled(settings.mixing_model == "physical")
        self.white_menu = self.choice(advanced, "Gray and white (6500 K)", "native_white_mac", [])
        self.white_menu.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.white_menu.setMinimumContentsLength(20)
        self.white_menu.setToolTip("Use this light's native daylight mode on neutral frames. Choose Off for calibrated RGBW.")
        self.floor = self.slider(advanced, "Dark scene floor", 0, 60, settings.min_brightness, str,
                                 lambda n: self.setting("min_brightness", n))
        self.floor.setEnabled(settings.brightness_mode == "follow")
        flags = [("predictive_smoothing", "Predictive smoothing"),
                 ("physical_color_trim", "Tune orange with the physical model"),
                 ("keep_awake", "Low-latency link (more Wi-Fi traffic)")]
        if sys.platform == "win32":
            flags.append(("use_gpu", "Fast GPU capture"))
        for key, name in flags:
            check = QCheckBox(name)
            check.setChecked(getattr(settings, key))
            check.toggled.connect(lambda value, k=key: self.setting(k, value))
            if key == "physical_color_trim":
                self.trim = check
                self.trim.setEnabled(settings.mixing_model == "physical")
            advanced.addWidget(check)
        column.addWidget(label("Brightness and color tuning apply live. Display and FPS changes restart capture.", "muted"))

    def show_advanced(self):
        opening = self.advanced.isHidden()
        self.advanced.setVisible(opening)
        self.more.setText("Hide extra settings   ▴" if opening else "More sync settings   ▾")
        if opening:
            QTimer.singleShot(0, lambda: self.views["sync"].ensureWidgetVisible(self.advanced))

    def lights_page(self, column):
        self.scope = MenuChoice()
        self.scope.setAccessibleName("Manual and clap targets")
        self.scope.addItems(["Selected lights", "All verified lights"])
        self.scope.currentIndexChanged.connect(self.cancel_manual)
        self.scope.currentIndexChanged.connect(self.update_actions)
        row = box(column, "", True, 0)
        row.addWidget(label("Manual, tray and clap controls", "muted"), 1)
        row.addWidget(self.scope)
        controls = box(column)
        self.controls = controls.parentWidget()
        power = box(controls, "", True, 0)
        power.addWidget(button("Turn on", lambda: self.command("turn_on_all", self.level.value()), "primary"))
        power.addWidget(button("Toggle", lambda: self.command("toggle_all")))
        power.addWidget(button("Turn off", lambda: self.command("turn_off_all")))
        self.level = self.slider(controls, "Brightness", 26, 255, max(26, self.config.default_brightness),
                                 lambda n: f"{n / 2.55:.0f}%")
        self.warmth = self.slider(controls, "White temperature", 2200, 6500, self.config.default_color_temp,
                                  lambda n: f"{n} K")
        self.manual_future = self.manual_latest = self.manual_sent = None
        self.manual_timer = QTimer(self, interval=50, singleShot=True)
        self.manual_timer.timeout.connect(self.flush_manual)
        self.level.valueChanged.connect(lambda value: self.command("turn_on_all", value))
        self.warmth.valueChanged.connect(lambda k: self.command("set_color_temp_all", k, self.level.value()))
        controls.addWidget(label("Drag for live changes. Stop sync for manual control.", "muted"))
        colors = box(controls, "", True, 0)
        for color in ("#fc784a", "#ffc56f", "#63dfba", "#60b8fa", "#9171ff", "#f47dbe"):
            item = button("", lambda c=color: self.apply_color(QColor(c)))
            item.setAccessibleName(color)
            item.setStyleSheet(f"background: {color}; border: 0;")
            colors.addWidget(item)
        row = box(controls, "", True, 0)
        self.color_sample = label("     ")
        self.color_sample.setFixedSize(36, 36)
        self.color_sample.setStyleSheet("background: #ffffff; border-radius: 10px;")
        row.addWidget(self.color_sample)
        row.addWidget(button("Choose color", lambda: self.apply_color(QColorDialog.getColor(parent=self))), 1)
        self.presets = MenuChoice()
        self.presets.setAccessibleName("Lighting preset")
        for preset in PRESETS:
            self.presets.addItem(preset.title(), preset)
        row.addWidget(self.presets)
        self.apply_scene = button("Apply preset", lambda: self.preset(self.presets.currentData()))
        row.addWidget(self.apply_scene)

    def cancel_manual(self):
        self.manual_timer.stop()
        self.manual_latest = self.manual_sent = None
        if self.manual_future is not None:
            self.manual_future.cancel()
            self.manual_future = None

    def flush_manual(self):
        """Send immediately when idle, then at most one fresh edit per 50 ms."""
        edit, self.manual_latest = self.manual_latest, None
        if edit is None:
            return
        ips, name, args, message = edit
        if self.pending or self.closing or self.sync_active() or ips != self.manual_targets():
            self.cancel_manual()
            return
        if self.manual_future is not None:
            # Stop retrying an obsolete colour while a lamp is slow or offline.
            self.manual_future.cancel()
        self.manual_sent = edit
        self.manual_future = self.runner.submit(self.send_manual(ips, name, args))
        self.manual_timer.start()

    async def send_manual(self, ips, name, args):
        await asyncio.wait_for(getattr(self.controller, name)(ips, *args), 2.0)

    def finish_manual(self):
        if self.manual_future is None or not self.manual_future.done():
            return
        future, self.manual_future = self.manual_future, None
        edit, self.manual_sent = self.manual_sent, None
        try:
            future.result()
        except Exception as exc:
            if self.manual_latest is None:
                self.status.setText(f"Light command failed. {str(exc) or 'No reply from the light.'}")
        else:
            if self.manual_latest is None:
                self.command_done(edit[3])

    def clap_page(self, column):
        panel = box(column, "hero")
        panel.addWidget(label("HANDS-FREE CONTROL", "tag"))
        self.mic_title = label("Microphone off", "brand")
        panel.addWidget(self.mic_title)
        tip = label("Claps toggle the group chosen in Light controls. During sync a clap stops capture first. "
                    "Detection runs locally and turns off when you quit.")
        tip.setWordWrap(True)
        panel.addWidget(tip)
        self.listen = button("Start listening", self.toggle_clap, "primary")
        panel.addWidget(self.listen, 0, Qt.AlignmentFlag.AlignLeft)
        options = box(column)
        self.clap_options = options.parentWidget()
        self.double = QCheckBox("Require two claps")
        self.double.setChecked(self.config.clap.double_clap)
        options.addWidget(self.double)

        def edit(key, value):
            setattr(self.config.clap, key, value)
            self.save_timer.start(300)

        self.clap_window = self.slider(options, "Time between claps", 25, 150,
                                       round(self.config.clap.double_clap_window * 100),
                                       lambda n: f"{n / 100:.2f} s", lambda n: edit("double_clap_window", n / 100))
        self.clap_window.setEnabled(self.double.isChecked())
        self.double.toggled.connect(self.clap_window.setEnabled)
        self.double.toggled.connect(lambda value: edit("double_clap", value))
        self.slider(options, "Trigger threshold", 10, 200, round(self.config.clap.threshold * 1000),
                    lambda n: f"{n / 1000:.3f}", lambda n: edit("threshold", n / 1000))
        self.slider(options, "Cooldown", 10, 200, round(self.config.clap.cooldown * 100),
                    lambda n: f"{n / 100:.2f} s", lambda n: edit("cooldown", n / 100))
        note = label("Raise the threshold if music triggers the lights. Stop listening to edit these settings.", "muted")
        note.setWordWrap(True)
        options.addWidget(note)

    def tools_page(self, column):
        actions = box(column, "", True, 0)
        actions.addWidget(button("Export diagnostics", self.export_report, "primary"))
        actions.addWidget(button("Manage displays", self.manage_displays))
        actions.addWidget(button("Sync guide", self.guide))
        privacy = label("Exports include saved names, IP and MAC addresses. Redact these before sharing.", "muted")
        privacy.setWordWrap(True)
        column.addWidget(privacy)
        panel = box(column)
        panel.addWidget(label("Live capture", "heading"))
        self.stats = label("", "muted")
        self.stats.setWordWrap(True)
        self.stats.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        panel.addWidget(self.stats)
        self.live()

    def guide(self):
        QMessageBox.information(self, "Screen sync guide",
            "1. Verify a light in Light setup and tick its name. For Regions, assign two lights to different areas.\n\n"
            "2. Select the display showing your video. Start with Auto and the heuristic color model. "
            "Cinema softens changes. Action follows faster movement. More smoothing slows fades. "
            "Boost increases saturation. The dark floor affects Follow video only.\n\n"
            "3. Start sync. Brightness, boost and smoothing apply during capture. Target FPS is a ceiling. "
            "The link monitor adds Wi-Fi traffic. See Diagnostics for actual sends and errors.\n\n"
            "Blank captures hold the previous color. Visible menus can still affect lights. "
            "Stop sync to end output. Rec.2020 selects a gamut only. Physical mixing depends on the bulb model.")

    def change_local_video(self, enabled):
        if self.engine:
            self.engine.local_video = enabled

    def refresh_black_controls(self):
        settings = self.config.screen_sync
        follow = settings.brightness_mode == "follow"
        self.black_menu.setEnabled(follow)
        enabled = bool(self.engine and follow and settings.black_scene_mode != "hold")
        self.local_video.setEnabled(enabled)
        if not enabled:
            self.local_video.setChecked(False)

    def setting(self, key, value):
        setattr(self.config.screen_sync, key, value)
        if key == "brightness_mode":
            self.config.screen_sync.brightness_follow = value == "follow"
            self.fixed.setEnabled(value == "constant")
            self.floor.setEnabled(value == "follow")
        if key in {"brightness_mode", "black_scene_mode"}:
            self.refresh_black_controls()
        if key == "mixing_model":
            self.trim.setEnabled(value == "physical")
            self.rose_menu.setEnabled(value == "physical")
        if key == "max_fps":
            self.config.screen_sync.fps = value
            self.config.screen_sync.min_fps = min(value, max(4, value // 2))
        if key == "adaptive_fps":
            self.config.screen_sync.fps = self.config.screen_sync.max_fps = self.fps.value()
        self.save_timer.start(300)
        if self.engine and key in {"brightness_mode", "black_scene_mode", "sync_brightness", "min_brightness", "color_boost",
                                   "smoothing", "predictive_smoothing", "sync_profile"}:
            self.engine.queue_tuning(self.config.screen_sync)
        else:
            self.queue_restart()

    def queue_restart(self):
        if self.sync_active() and not self.pending:
            self.status.setText("Applying changes shortly…")
            self.reconfigure.start()

    def refresh_monitors(self):
        if self.pending:
            return
        try:
            monitors = list_monitors()
            if not monitors:
                raise RuntimeError("No displays detected.")
        except Exception as exc:
            self.status.setText(f"Cannot read displays. {exc}")
            return
        previous = self.monitor.currentData()
        self.monitor.blockSignals(True)
        self.monitor.clear()
        for monitor in monitors:
            self.monitor.addItem(monitor["label"], monitor["index"])
        index = self.monitor.findData(previous)
        self.monitor.setCurrentIndex(max(0, index))
        self.monitor.blockSignals(False)
        if index < 0:
            self.setting("monitor", self.monitor.currentData())
            self.status.setText("Previous display unavailable. Check the new selection.")
        else:
            self.status.setText("Display list refreshed.")

    def save(self):
        self.save_timer.stop()
        try:
            self.config.save()
        except OSError as error:
            self.status.setText(str(error))

    def render_bulbs(self):
        settings = self.config.screen_sync
        for menu, selected in ((self.rose_menu, settings.rose_trim_mac), (self.white_menu, settings.native_white_mac)):
            menu.blockSignals(True)
            menu.clear()
            for name, identity in self.config.correction_choices(selected).items():
                menu.addItem(name, identity)
            menu.setCurrentIndex(menu.findData(selected))
            menu.blockSignals(False)
        self.rows = {}
        while self.lamps.count():
            widget = self.lamps.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        if not self.config.bulbs:
            self.lamps.addWidget(label("No lights yet. Search above or verify a local address.", "muted"))
        for bulb in self.config.bulbs:
            card = box(self.lamps, "", padding=0)
            row = box(card, "", True, 0)
            item = QCheckBox(bulb.name.replace("&", "&&"))
            item.setChecked(bulb.screen_sync_enabled)
            item.toggled.connect(lambda v, b=bulb: self.select(b, v))
            row.addWidget(item, 1)
            area = MenuChoice()
            area.setAccessibleName(f"{bulb.name} region")
            area.addItem("Whole", None)
            for name in SCREEN_SYNC_REGIONS:
                area.addItem(name.replace("-", " ").title(), name)
            area.setCurrentIndex(max(0, area.findData(self.config.screen_sync.bulb_layout.get(bulb.ip))))
            area.currentIndexChanged.connect(lambda _, ip=bulb.ip, a=area: self.region(ip, a.currentData()))
            row.addWidget(area)
            power = button("Toggle", lambda b=bulb: self.power_one(b))
            power.setAccessibleName(f"Power for {bulb.name}")
            row.addWidget(power)
            remove = button("×", lambda b=bulb: self.forget(b))
            remove.setAccessibleName(f"Forget {bulb.name}")
            remove.setToolTip("Forget this light")
            row.addWidget(remove)
            info = label("", "muted")
            info.setWordWrap(True)
            card.addWidget(info)
            self.rows[bulb.ip] = (info, power, remove)
        self.display_states({})
        self.update_actions()

    def display_states(self, states):
        for ip, (info, power, _) in self.rows.items():
            state = states.get(ip)
            parts = [ip, "Verified" if ip in self.verified else "Unverified"]
            if state and ip in self.verified:
                parts.append("On" if state.is_on else "Off")
                if state.is_on:
                    if state.brightness is not None:
                        parts.append(f"{state.brightness / 2.55:.0f}%")
                    if state.color_temp:
                        parts.append(f"{state.color_temp} K")
                    elif state.rgb:
                        parts.append(f"RGB {state.rgb}")
            if ip in self.active_ips:
                parts.append("Syncing")
            info.setText("   ·   ".join(parts))
            power.setText("Turn off" if ip in self.active_ips else "Toggle")

    def power_one(self, bulb):
        if self.pending or bulb.ip not in self.verified:
            return
        if bulb.ip in self.active_ips:
            self.config.set_bulb_screen_sync(bulb.ip, False)
            self.reconfigure.stop()
            self.render_bulbs()

            def turn_off():
                def resume(_):
                    if self.targets():
                        self.start_sync()
                    else:
                        self.status.setText("Light switched off. Sync stopped.")
                self.run_job("Turning off…", self.controller.turn_off(bulb.ip), resume, failed=resume_failed)

            def resume_failed(error):
                self.status.setText(f"Turn off failed. {error}")
                if self.targets():
                    self.start_sync()

            self.stop_sync(after=turn_off)
        else:
            self.run_job("Sending…", self.controller.toggle(bulb.ip),
                         lambda on: self.command_done(f"{bulb.name} switched {'on' if on else 'off'}."))

    def forget(self, bulb):
        confirm = QMessageBox.question(
            self, "Forget light", f"Remove {bulb.name} ({bulb.ip}) from WizLight?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel,
        )
        if confirm == QMessageBox.StandardButton.Yes:
            self.cancel_check()
            self.cancel_manual()
            self.config.remove_bulb(bulb.ip)
            self.verified.discard(bulb.ip)
            self.render_bulbs()
            self.status.setText("Light removed from WizLight.")

    def region(self, ip, value):
        layout = self.config.screen_sync.bulb_layout
        if value:
            layout[ip] = value
        else:
            layout.pop(ip, None)
        self.save()
        self.queue_restart()

    def select(self, bulb, enabled):
        self.cancel_manual()
        self.cancel_check()
        bulb.screen_sync_enabled = enabled
        self.save()
        self.update_actions()
        self.queue_restart()

    def targets(self):
        return [b.ip for b in self.config.screen_sync_bulbs() if b.ip in self.verified]

    def sync_active(self):
        return self.engine is not None or self.waiting

    def manual_targets(self):
        if self.scope.currentIndex() == 1:
            return [b.ip for b in self.config.bulbs if b.ip in self.verified]
        return self.targets()

    def update_actions(self):
        count = len(self.targets())
        busy = self.pending is not None or self.closing
        active = self.sync_active()
        manual = bool(self.manual_targets())
        self.count.setText(f"{count} selected · {len(self.verified)} verified")
        self.summary.setText(f"{count} light{'s' if count != 1 else ''} selected" if count else "Select verified lights")
        can_cancel = self.starting and not self.cancel_start and not self.closing
        self.start.setText("Cancel start" if self.starting else "Stop sync" if active else
                           "Start sync" if count else "Set up lights   →")
        self.start.setEnabled(not busy or can_cancel)
        self.stop.setVisible(active or self.starting)
        self.stop.setText("Cancel start" if self.starting else "Stop sync")
        self.stop.setEnabled(not busy or can_cancel)
        self.state.setText("WAITING FOR LIGHTS" if self.waiting else "SYNC ON" if active else "SYNC OFF")
        self.controls.setEnabled(not busy and not active and manual)
        self.scope.setEnabled(not busy)
        self.settings_panel.setEnabled(not busy)
        self.advanced.setEnabled(not busy)
        self.views["bulbs"].widget().setEnabled(not busy)
        for widget in (self.discover, self.manual_add, self.ip):
            widget.setEnabled(not active)
        self.check.setEnabled(bool(self.config.bulbs) and not active)
        self.stale.setVisible(bool(self.config.bulbs))
        self.stale.setEnabled(not active)
        self.go.setEnabled(count > 0)
        for ip, (_, power, remove) in self.rows.items():
            power.setEnabled(ip in self.verified)
            remove.setEnabled(not active)
        listening = self.detector is not None
        self.clap_options.setEnabled(not busy and not listening)
        self.listen.setEnabled(not busy and (manual or listening))
        self.listen.setText("Stop listening" if listening else "Start listening")
        self.mic_title.setText("Listening" if listening else "Microphone off")
        self.mic_status.setText("Listening for claps" if listening else "Microphone off")
        self.tray_clap.setEnabled(self.listen.isEnabled())
        self.tray_clap.setText("Stop clap detection" if listening else "Start clap detection")
        self.tray_sync.setEnabled(not busy)
        self.tray_sync.setText("Stop sync" if active else "Start sync")
        self.tray_monitors.setEnabled(not busy)
        for item in (self.tray_power, self.tray_levels, self.tray_white, self.tray_presets):
            item.setEnabled(self.controls.isEnabled())

    def run_job(self, message, coro, done, *, failed=None):
        if self.pending or self.closing:
            coro.close()
            return
        self.cancel_check()
        self.cancel_manual()
        self.status.setText(message)
        self.pending = self.runner.submit(coro), done, failed
        self.update_actions()

    def poll(self):
        self.finish_manual()
        if self.check_future is not None:
            self.finish_check()
        if not self.pending or not self.pending[0].done():
            return
        future, done, failed = self.pending
        self.pending = None
        try:
            result = future.result()
        except Exception as error:
            if failed:
                failed(error)
            else:
                self.status.setText(str(error) or type(error).__name__)
        else:
            try:
                done(result)
            except Exception as error:
                self.status.setText(str(error) or type(error).__name__)
        self.update_actions()
        if self.closing:
            self.close()

    def search(self):
        self.run_job("Searching the local network…", self.controller.discover(), self.found)

    def found(self, devices):
        if not devices:
            self.status.setText("No lights found. Check Wi-Fi and local communication.")
            return
        self.config.add_discovered_bulbs(devices)
        self.verified.clear()
        self.render_bulbs()
        self.verify_saved()

    def add_ip(self):
        try:
            address = ipaddress.IPv4Address(self.ip.text().strip())
            if address.is_multicast or address.is_loopback or address.is_unspecified or int(address) >= 0xf0000000:
                raise ValueError
        except ValueError:
            self.status.setText("Enter a valid local IPv4 address.")
            return
        ip = str(address)

        def added(mac):
            if not mac:
                self.status.setText("No WiZ reply. Check power, Wi-Fi and local communication.")
                return
            self.config.add_bulb(ip, f"Bulb {len(self.config.bulbs) + 1}", mac, preserve_name=True)
            self.ip.clear()
            self.verified.clear()
            self.render_bulbs()
            self.verify_saved()

        self.run_job("Checking the light…", fetch_fresh_identity(self.controller, ip), added)

    def verify_saved(self):
        bulbs = copy.deepcopy(self.config.bulbs)

        def verified(ips):
            self.verified = set(ips)
            self.render_bulbs()
            self.status.setText(f"Verified {len(ips)} of {len(bulbs)} lights.")
            if not self.offline:
                # A slow discovery must not block use of the lights that replied.
                if any(b.mac and b.ip not in self.verified for b in bulbs):
                    self.begin_check(True)
                else:
                    self.refresh_dashboard()

        self.run_job("Checking saved lights…", refresh_verified_targets(self.controller, bulbs), verified)

    def apply_color(self, color):
        if color.isValid():
            self.color_sample.setStyleSheet(f"background: {color.name()}; border-radius: 10px;")
            self.command("set_rgb_all", *color.getRgb()[:3], self.level.value())

    def preset(self, key):
        self.presets.setCurrentIndex(self.presets.findData(key))
        scene = PRESETS[key]
        message = f"{key.title()} applied."
        if "rgb" in scene:
            self.command("set_rgb_all", *scene["rgb"], scene.get("brightness"), message=message)
        else:
            self.command("set_color_temp_all", scene["color_temp"], scene.get("brightness"), message=message)

    def command_done(self, message):
        self.status.setText(message)
        if not self.offline:
            self.refresh_dashboard()

    def command(self, name, *args, message="Command sent."):
        ips = self.manual_targets()
        if not ips or self.pending or self.closing or self.sync_active():
            return
        if name in ("toggle_all", "turn_off_all"):
            # Relative power actions must never be replayed or merged into a drag.
            self.run_job("Sending…", self.send_manual(ips, name, args), lambda _: self.command_done(message))
            return
        self.cancel_check()
        previous = self.manual_latest or self.manual_sent
        if name == "turn_on_all" and previous and previous[0] == ips:
            # A brightness edit can land before a new hue has been delivered.
            if previous[1] in ("set_rgb_all", "set_color_temp_all"):
                name, args = previous[1], (*previous[2][:-1], args[0])
        self.manual_latest = (ips, name, args, message)
        if not self.manual_timer.isActive():
            self.flush_manual()

    async def launch(self, bulbs, settings):
        ips = await asyncio.wait_for(refresh_verified_targets(self.controller, bulbs), 6.0)
        if not ips:
            raise NoLights("No selected light replied. Check Light setup.")
        warning = None
        try:
            await asyncio.wait_for(prepare_screen_sync_mapping(self.controller, ips, settings), 8.0)
        except Exception as exc:
            # The same asynchronous per-light fallback used by the standard app.
            warning = str(exc) or type(exc).__name__
        if getattr(self, "cancel_start", False) or getattr(self, "closing", False):
            raise RuntimeError("Sync cancelled.")
        regions = resolve_active_regions(settings.bulb_layout, ips)
        mode = effective_screen_sync_mode(settings.mode, regions)
        layout = settings.bulb_layout if mode == "zones" else {}
        capture_config = build_optimized_capture_config(settings, regions)
        transport = ScreenSyncTransport(self.controller, self.runner.submit, FastBulbSenderPool(
            max_send_hz=min(28, max(12, capture_config.max_fps)), prewarm_ips=ips, keep_awake=settings.keep_awake))

        def send(targets):
            if getattr(self, "cancel_start", False) or getattr(self, "closing", False):
                return
            colors = build_bulb_color_map(ips, targets, mode, layout)
            transport.send(colors, brightness_for_bulbs(engine, ips, mode, layout))

        engine = None
        try:
            engine = OptimizedScreenSync(send, capture_config)
            engine.on_capture_hold = transport.invalidate
            await asyncio.to_thread(engine.start)
        except Exception:
            await self.release(engine, transport)
            raise
        return engine, transport, ips, mode, warning

    @staticmethod
    async def release(engine, transport):
        try:
            if engine is not None:
                await asyncio.to_thread(engine.stop)
        finally:
            await asyncio.to_thread(transport.close)

    def toggle(self, reason=None):
        if self.starting:
            self.cancel_start = True
            self.status.setText("Cancelling startup…")
            self.update_actions()
            return
        if self.pending or self.closing:
            return
        if self.sync_active():
            self.stop_sync(reason)
        elif not self.targets():
            self.show_page("bulbs")
        else:
            self.start_sync()

    def stop_sync(self, reason=None, after=None):
        self.reconfigure.stop()
        self.watchdog.stop()
        self.cancel_check()
        self.waiting = self.stop_failed = False
        self.silent_ips.clear()

        def stopped(_):
            self.engine = self.transport = None
            self.refresh_black_controls()
            self.active_ips.clear()
            self.display_states({})
            self.status.setText(reason or "Sync stopped.")
            self.live()
            if after and not self.closing:
                after()
            self.update_actions()

        if self.engine:
            def cleanup_failed(error):
                # Keep the engine reference for a retry. Never overlap capture workers.
                self.status.setText(f"Sync did not stop cleanly. Retry Stop sync. {error}")
                self.stop_failed = True
            self.run_job("Stopping…", self.release(self.engine, self.transport), stopped, failed=cleanup_failed)
        else:
            stopped(None)

    def restart_sync(self):
        if self.closing or not self.sync_active():
            return
        if self.pending:
            self.reconfigure.start()
            return
        if any(slider.isSliderDown() for slider in self.views["sync"].findChildren(QSlider)):
            self.reconfigure.start()
            return
        self.stop_sync(after=self.start_sync)

    def start_sync(self):
        if self.closing:
            return
        selected = copy.deepcopy(self.config.screen_sync_bulbs())
        if not selected:
            self.status.setText("Select a light to start sync.")
            return

        def waiting(message):
            self.waiting = True
            self.watchdog.start()
            self.status.setText(message)
            self.update_actions()

        if not self.targets():
            waiting("Waiting for selected lights. Check power or press Stop sync.")
            return

        def failed(error):
            self.starting = False
            if self.cancel_start or self.closing:
                self.status.setText("Sync cancelled.")
            elif isinstance(error, NoLights):
                self.verified.difference_update(b.ip for b in selected)
                self.render_bulbs()
                waiting("No selected lights replied. Retrying automatically.")
            else:
                self.status.setText(f"Sync failed. {str(error) or type(error).__name__}")

        def started(result):
            self.starting = False
            self.engine, self.transport, ips, mode, warning = result
            self.refresh_black_controls()
            if self.cancel_start and not self.closing:
                self.stop_sync("Sync cancelled.")
                return
            self.active_ips = set(ips)
            self.verified.difference_update(b.ip for b in selected)
            self.verified.update(ips)
            self.render_bulbs()
            detail = "Regions" if mode == "zones" else "Whole screen"
            if mode == "single" and self.config.screen_sync.mode == "zones":
                detail += " (Regions needs two different assigned areas)"
            if warning:
                detail += f" · Profile setup incomplete ({warning})"
            if len(ips) < len(selected):
                detail += f" · {len(selected) - len(ips)} lights unavailable"
            self.status.setText(f"Syncing {len(ips)} light{'s' if len(ips) != 1 else ''} · {detail}")
            self.watchdog.start()

        self.starting, self.cancel_start = True, False
        self.run_job("Starting sync…", self.launch(selected, copy.deepcopy(self.config.screen_sync)), started,
                     failed=failed)

    def live(self):
        if self.stop_failed:
            self.state.setText("STOP FAILED · RETRY")
            return
        if self.engine and not self.engine.is_running and not self.pending:
            problem = self.engine.debug_snapshot.get("last_error") or "Capture stopped unexpectedly."
            self.toggle(str(problem))
            return
        if not self.engine:
            self.stats.setText("Waiting for lights. Retrying every 30 seconds." if self.waiting else
                               "Start screen sync to see capture timing, output rate and picture status.")
            if self.display.colors:
                self.display.colors = ()
                self.display.update()
            return
        data = self.engine.debug_snapshot
        delivery = self.transport.delivery
        links = self.transport.fast_sender.link_stats
        silent = {link["ip"] for link in links if (link.get("silent_for_s") or 0) >= 5}
        if silent - self.silent_ips and not self.pending:
            self.check_session()
        self.silent_ips = silent
        if self.pages.currentWidget() is self.views["tools"] and self.isVisible():
            self.show_stats(data, delivery, links)
        self.display.colors = tuple(QColor(*rgb) for rgb in data["current_colors"].values())
        self.display.update()
        if delivery["send_errors"]:
            self.state.setText(f"{delivery['send_errors']} SEND ERRORS · SEE DIAGNOSTICS")
        elif data["capture_status"] == "Capture failed" or data["last_error"]:
            self.state.setText("CAPTURE OR PROCESSING ERROR")
        else:
            self.state.setText("LIGHTS HELD" if data["capture_looks_black"] else "SYNC ON")

    def show_stats(self, data, delivery, links):
        colors = []
        for key, target in data["target_colors"].items():
            output = data["current_colors"].get(key, "—")
            level = data["output_brightness_by_target"].get(key, data["output_brightness"])
            colors.append(f"{key.title()}   Target {target}   →   Output {output}   ·   Level {level}")
        mapping = self.controller.summarize_screen_sync_mapping(self.active_ips)
        fade = self.controller.max_fade_ms(self.active_ips)
        self.stats.setText(
            f"{data['capture_method']}    ·    {data['capture_status']}\n\n"
            f"Frame processing     {data['average_frame_time_ms']:.1f} ms\n\n"
            f"Queued updates       {data['send_rate_hz']:.1f} / s\n\n"
            f"Frames                      {data['frames_processed']:,}\n\n"
            f"Target FPS                {data['current_fps']} / {data['requested_fps']}\n\n"
            f"UDP writes               {delivery['datagrams_sent']}    ·    Errors    {delivery['send_errors']}\n\n"
            f"Effective boost        {data['effectiveColorBoost']:.2f}×    ·    Smoothing    {data['smoothingFactor']:.2f}\n"
            f"Motion {data['motion_score']:.3f}   ·   Cuts {data['cuts_detected']}   ·   Prediction {data['prediction_weight']:.2f}\n"
            f"Delta {data['delta_threshold']}   ·   Dropped {delivery['dropped']}   ·   Queued {data['updates_sent']}\n\n"
            f"{data['mode'].title()}   ·   {data['sync_profile'].title()}   ·   {data['brightness_mode'].title()}\n"
            f"{mapping or 'Standard mapping'}   ·   Bulb power fade {fade} ms\n"
            + "\n".join(colors) + "\n\n" + link_summary(links) + "\n" + (data['last_error'] or ""))

    def closeEvent(self, event):
        if self.pending:
            self.closing = self.cancel_start = True
            self.setEnabled(False)
            event.ignore()
            return
        self.closing = True
        self.cancel_manual()
        self.cancel_check()
        for timer in (self.timer, self.live_timer, self.watchdog, self.poll_lights, self.reconfigure, self.manual_timer):
            timer.stop()
        if self.tray:
            self.tray.hide()
        if self.detector:
            detector, self.detector = self.detector, None
            self.config.clap.enabled = False
            try:
                detector.stop()
            except Exception as error:
                self.status.setText(f"Microphone cleanup failed. {error}")
            self.save()
        if self.save_timer.isActive():
            self.save()
        try:
            if self.engine:
                self.runner.run(self.release(self.engine, self.transport), timeout=6)
        except Exception as exc:
            print(f"Capture shutdown failed: {exc}", file=sys.stderr)
        finally:
            try:
                self.runner.run(self.controller.close_async(), timeout=2)
            except Exception as exc:
                print(f"Light cleanup failed: {exc}", file=sys.stderr)
            finally:
                self.runner.shutdown()
        event.accept()
        if not self.offline:
            QTimer.singleShot(0, QApplication.instance().quit)


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    if "--smoke-test" in sys.argv:
        with tempfile.TemporaryDirectory() as directory:
            window = Preview(Config(_config_path=Path(directory) / "config.json"), offline=True)
            window.show()
            app.processEvents()
            for key in ("bulbs", "sync", "lights", "clap", "tools"):
                window.nav[key].click()
                app.processEvents()
                if window.pages.currentWidget() is not window.views[key]:
                    return 1
            window.hide()
            window.restore_window()
            app.processEvents()
            if not window.isVisible() or window.tray_presets.actions()[0].text() != "Warm":
                return 1
            window.close()
            return 0
    test_profile = "--test-profile" in sys.argv
    path = Path.home() / ".wizlight" / "qt-test.json" if test_profile else None
    window = Preview(Config.load(path))
    if test_profile:
        window.setWindowTitle("WizLight   /   Qt test profile")
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
