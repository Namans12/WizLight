"""Exercise the optional Qt front end with an isolated configuration."""
import time
import os
from pathlib import Path

import pytest

from src.core.config import Config

pytest.importorskip("PySide6")
from src.gui import qt_preview as qt  # noqa: E402


@pytest.fixture
def window(tmp_path, monkeypatch):
    # Avoid sharing the Windows native message pump with earlier Tk tests.
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = qt.QApplication.instance() or qt.QApplication([])
    # The Windows offscreen platform ships with only a square fallback font.
    if os.name == "nt":
        from PySide6.QtGui import QFontDatabase, QFont
        QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts/segoeui.ttf"))
        app.setFont(QFont("Segoe UI"))
    win = qt.Preview(Config(_config_path=tmp_path / "settings.json"), offline=True)
    win.show()
    app.processEvents()
    yield win
    win.close()
    app.processEvents()


def test_rose_selection_follows_the_identified_lamp(window):
    config = window.config
    window.resize(840, 580)
    window.show_page("sync")
    window.more.click()
    config.add_bulb("192.0.2.1", "Entertainment room reading light", "01:02:03:04:05:06")
    window.render_bulbs()
    qt.QApplication.processEvents()
    assert window.rose_menu.isVisible()
    assert window.views["sync"].horizontalScrollBar().maximum() == 0
    assert not window.rose_menu.isEnabled()
    window.white_menu.setCurrentIndex(1)
    assert config.screen_sync.native_white_mac == "010203040506"
    assert config.screen_sync.rose_trim_mac == ""
    window.setting("mixing_model", "physical")
    assert window.rose_menu.isEnabled()
    window.rose_menu.setCurrentIndex(1)
    assert config.screen_sync.rose_trim_mac == "010203040506"
    config.add_bulb("192.0.2.2", "Lamp", "010203040506")
    window.render_bulbs()
    assert "192.0.2.2" in window.rose_menu.currentText()
    window.rose_menu.setCurrentIndex(0)
    assert config.screen_sync.rose_trim_mac == ""


def settle(window):
    deadline = time.monotonic() + 3
    while window.pending or window.manual_future is not None or window.manual_latest is not None:
        assert time.monotonic() < deadline
        qt.QApplication.processEvents()
        window.poll()
        time.sleep(0.01)


def test_setup_verification_and_navigation(window, monkeypatch):
    assert window.pages.currentWidget() is window.views["bulbs"]
    assert not window.go.isEnabled()

    async def identity(controller, ip):
        return "001122334455" if ip.endswith(".7") else None

    async def verified(controller, bulbs):
        return [b.ip for b in bulbs]

    monkeypatch.setattr(qt, "fetch_fresh_identity", identity)
    monkeypatch.setattr(qt, "refresh_verified_targets", verified)
    window.ip.setText("192.0.2.6")
    window.add_ip()
    settle(window)
    assert not window.config.bulbs
    window.ip.setText("192.0.2.7")
    window.add_ip()
    settle(window)
    assert window.go.isEnabled()
    assert window.targets() == ["192.0.2.7"]
    window.go.click()
    assert window.pages.currentWidget() is window.views["sync"]
    assert not window.fixed.isEnabled()
    window.setting("brightness_mode", "constant")
    assert window.fixed.isEnabled()
    window.select(window.config.bulbs[0], False)
    assert not window.targets()
    assert not window.controls.isEnabled()
    assert not Config.load(window.config._config_path).screen_sync_bulbs()


def test_pages_fit_and_are_reused(window):
    window.resize(840, 580)
    pages = dict(window.views)
    for key in list(pages) * 2:
        window.nav[key].click()
        qt.QApplication.processEvents()
        assert window.pages.currentWidget() is pages[key]
        assert pages[key].horizontalScrollBar().maximum() == 0


def test_verified_zone_sync_start_mapping_hold_and_shutdown(window, monkeypatch):
    from src.core.config import BulbConfig

    ips = ["192.0.2.4", "192.0.2.7"]
    window.config.bulbs = [BulbConfig(ip, ip) for ip in ips]
    window.verified.update(ips)
    window.config.screen_sync.mode = "zones"
    window.config.screen_sync.bulb_layout = dict(zip(ips, ["left", "right"]))
    window.render_bulbs()
    events = []

    async def reachable(controller, bulbs):
        return [bulb.ip for bulb in bulbs]

    async def prepare(controller, targets, settings):
        events.append(("prepare", targets))

    class Engine:
        def __init__(self, send, config):
            self.send = send
            self.config = config

        def start(self):
            self.send({"left": (255, 0, 0), "right": (0, 0, 255)})
            self.on_capture_hold()

        def output_brightness_for(self, region):
            return 100 if region == "left" else 200

        def stop(self):
            events.append("stopped")

    class Sender:
        def __init__(self, **kwargs):
            pass

        def send_payload_map(self, colors, brightness):
            events.append((colors, brightness))

        def invalidate(self):
            events.append("held")

        def close(self):
            events.append("closed")

    monkeypatch.setattr(qt, "refresh_verified_targets", reachable)
    monkeypatch.setattr(qt, "prepare_screen_sync_mapping", prepare)
    monkeypatch.setattr(qt, "OptimizedScreenSync", Engine)
    monkeypatch.setattr(qt, "FastBulbSenderPool", Sender)
    monkeypatch.setattr(window.controller, "map_screen_sync_payloads_cached", lambda colors: colors)
    window.live_timer.stop()
    window.start.click()
    settle(window)
    assert window.engine and not window.controls.isEnabled()
    window.stop.click()
    settle(window)
    assert window.engine is None
    assert events == [
        ("prepare", ips),
        ({ips[0]: (255, 0, 0), ips[1]: (0, 0, 255)}, {ips[0]: 100, ips[1]: 200}),
        "held", "stopped", "closed",
    ]


@pytest.mark.parametrize("floor", [0, 55])
def test_preview_tuning_survives_reload_and_reaches_capture(window, floor):
    window.fps.setValue(12)
    window.black_menu.setCurrentIndex(window.black_menu.findData("ambient"))
    window.floor.setValue(floor)
    window.setting("smoothing", .47)
    window.setting("color_boost", 1.6)
    window.setting("ignore_letterbox", False)
    window.save()
    settings = Config.load(window.config._config_path).screen_sync
    capture = qt.build_optimized_capture_config(settings, ())
    assert (capture.fps, capture.min_fps, capture.max_fps) == (12, 6, 12)
    assert (capture.smoothing, capture.color_boost) == (.47, 1.6)
    assert not capture.ignore_letterbox
    assert capture.min_brightness == floor
    assert capture.black_scene_mode == "ambient"
    assert not window.local_video.isEnabled()
    assert (window.floor.minimum(), window.floor.maximum()) == (0, 60)


def two_lights(window):
    from src.core.config import BulbConfig
    lamps = [BulbConfig("192.0.2.7", "Desk", "001122334455"),
             BulbConfig("192.0.2.8", "Wall", "001122334466")]
    window.config.bulbs = lamps
    window.verified = {b.ip for b in lamps}
    window.render_bulbs()
    return lamps


def test_presets_scope_and_tray_controls(window, monkeypatch):
    from unittest.mock import AsyncMock
    first, second = two_lights(window)
    window.select(second, False)
    ctl = window.controller
    for action in ("set_color_temp_all", "set_rgb_all", "turn_on_all", "toggle_all"):
        monkeypatch.setattr(ctl, action, AsyncMock())
    assert [item.text() for item in window.tray_presets.actions()] == [k.title() for k in qt.PRESETS]
    for key, spec in qt.PRESETS.items():
        window.presets.setCurrentIndex(window.presets.findData(key))
        window.apply_scene.click()
        settle(window)
        if "rgb" in spec:
            ctl.set_rgb_all.assert_awaited_with([first.ip], *spec["rgb"], spec.get("brightness"))
        else:
            ctl.set_color_temp_all.assert_awaited_with([first.ip], spec["color_temp"], spec.get("brightness"))
    window.scope.setCurrentIndex(1)
    group = [first.ip, second.ip]
    window.tray_power.trigger()
    settle(window)
    ctl.toggle_all.assert_awaited_once_with(group)
    window.tray_levels.actions()[0].trigger()
    settle(window)
    ctl.turn_on_all.assert_awaited_once_with(group, 77)
    window.tray_white.actions()[1].trigger()
    settle(window)
    ctl.set_color_temp_all.assert_awaited_with(group, 4000, 77)
    window.hide()
    window.tray_menu.actions()[0].trigger()
    assert window.isVisible()


def test_clap_permission_failure_and_late_callback(window, monkeypatch):
    from unittest.mock import AsyncMock
    from src.gui import qt_desktop
    lamps = two_lights(window)
    toggles = AsyncMock()
    monkeypatch.setattr(window.controller, "toggle_all", toggles)
    detectors = []

    class Detector:
        def __init__(self, callback, options):
            self.callback, self.options = callback, options
            detectors.append(self)

        def start(self):
            if len(detectors) == 1:
                raise OSError("denied")

        def stop(self):
            self.stopped = True

    monkeypatch.setattr(qt_desktop, "ClapDetector", Detector)
    window.double.setChecked(False)
    window.listen.click()
    settle(window)
    assert "denied" in window.status.text()
    assert window.detector is None
    window.tray_clap.trigger()
    settle(window)
    assert window.config.clap.enabled and not detectors[1].options.double_clap
    window.select(lamps[1], False)
    detectors[1].callback()
    qt.QApplication.processEvents()
    settle(window)
    toggles.assert_awaited_once_with([lamps[0].ip])
    window.listen.click()
    settle(window)
    assert detectors[1].stopped and not window.config.clap.enabled
    detectors[1].callback()
    qt.QApplication.processEvents()
    assert not window.pending


def test_display_refresh_and_settings_while_running(window, monkeypatch):
    from unittest.mock import AsyncMock
    first, second = two_lights(window)
    monkeypatch.setattr(qt, "list_monitors", lambda: [{"label": "A", "index": 1}, {"label": "B", "index": 2}])
    window.refresh_monitors()
    events = fake_session(window, monkeypatch)
    window.start.click()
    settle(window)
    window.fill_monitors()
    window.tray_monitors.actions()[1].trigger()
    window.fps.setValue(14)
    window.fps.setValue(12)
    assert window.reconfigure.isActive()
    window.restart_sync()
    settle(window)
    assert events == [("start", 1, 26), "stop", "close", ("start", 2, 12)]
    monkeypatch.setattr(window.controller, "turn_off", AsyncMock())
    window.rows[first.ip][1].click()
    settle(window)
    window.controller.turn_off.assert_awaited_once_with(first.ip)
    assert window.active_ips == {second.ip}
    assert not first.screen_sync_enabled
    window.fps.setValue(28)
    window.stop.click()
    settle(window)
    assert not window.reconfigure.isActive() and not window.engine


def fake_session(window, monkeypatch):
    from types import SimpleNamespace
    events = []

    async def launch(bulbs, settings):
        events.append(("start", settings.monitor, settings.max_fps))
        engine = SimpleNamespace(is_running=True, stop=lambda: events.append("stop"))
        transport = SimpleNamespace(close=lambda: events.append("close"))
        return engine, transport, [b.ip for b in bulbs if b.ip in window.verified], "single", None

    window.live_timer.stop()
    monkeypatch.setattr(window, "launch", launch)
    return events


def test_recovery_wait_return_address_swap_and_cancel(window, monkeypatch):
    from src.features.bulb_recovery import RecoveredBulb
    from concurrent.futures import Future
    first, second = two_lights(window)
    window.config.screen_sync.bulb_layout = {first.ip: "left", second.ip: "right"}
    events = fake_session(window, monkeypatch)
    window.toggle()
    settle(window)
    window.check_live = True
    moves = [RecoveredBulb(a.ip, b.ip, a.name, a.mac) for a, b in [(first, second), (second, first)]]
    window.apply_check({}, moves)
    settle(window)
    assert events.count("stop") == 1
    assert window.config.screen_sync.bulb_layout == {first.ip: "right", second.ip: "left"}
    window.apply_check({}, [])
    settle(window)
    assert window.waiting and window.watchdog.isActive() and not window.engine
    window.apply_check({second.ip: None}, [])
    settle(window)
    assert window.active_ips == {second.ip}
    check = window.check_future = Future()
    window.stop.click()
    settle(window)
    assert check.cancelled()
    assert not window.sync_active() and not window.watchdog.isActive()
    window.apply_check({first.ip: None}, [])
    assert not window.pending


def test_export_includes_real_runtime_and_no_screen_data(window, monkeypatch, tmp_path):
    import json
    from types import SimpleNamespace
    from src.gui import qt_desktop
    from src.core.config import ScreenSyncConfig
    two_lights(window)
    path = tmp_path / "report.json"
    monkeypatch.setattr(qt_desktop.QFileDialog, "getSaveFileName", lambda *_: (str(path), "JSON"))
    engine = qt.OptimizedScreenSync(lambda _: None, qt.build_optimized_capture_config(ScreenSyncConfig(), ()))
    links = [dict(ip="192.0.2.7", confirmed=3, updates=4, reachable=True, rtt_ms=12)]
    transport = SimpleNamespace(delivery=dict(datagrams_sent=4, send_errors=0, dropped=0),
                                fast_sender=SimpleNamespace(link_stats=links))
    window.engine, window.transport = engine, transport
    try:
        window.show_stats(engine.debug_snapshot, transport.delivery, links)
        assert "3/4 confirmed" in window.stats.text()
        window.export_report()
        data = json.loads(path.read_text())
        assert data["runtimeStats"]["links"] == links
        assert data["runtimeStats"]["datagrams_sent"] == 4
        assert data["screenSyncSettings"]["smoothing"] == .18
    finally:
        window.engine = window.transport = None


def test_stale_removal_requires_confirmation(window, monkeypatch):
    from unittest.mock import AsyncMock
    first, second = two_lights(window)
    monkeypatch.setattr(window.controller, "find_stale_bulbs", AsyncMock(return_value=[second.ip]))
    for answer, count in [(qt.QMessageBox.StandardButton.Cancel, 2), (qt.QMessageBox.StandardButton.Yes, 1)]:
        monkeypatch.setattr(qt.QMessageBox, "question", lambda *_: answer)
        window.stale.click()
        settle(window)
        assert len(window.config.bulbs) == count
    assert window.targets() == [first.ip]


@pytest.mark.asyncio
async def test_background_probe_rejects_reused_address_without_clearing_mappers(monkeypatch):
    from unittest.mock import AsyncMock, Mock
    from src.gui import qt_desktop
    from src.core.config import BulbConfig
    lamp = BulbConfig("192.0.2.7", "Desk", "001122334455")
    controller = Mock(get_state=AsyncMock(return_value=object()))
    monkeypatch.setattr(qt_desktop, "fetch_fresh_identity", AsyncMock(return_value="111122334455"))
    recover = AsyncMock(return_value=[])
    monkeypatch.setattr(qt_desktop, "recover_saved_bulbs", recover)
    assert await qt_desktop.check_lights(controller, [lamp], recover=True) == ({}, [])
    recover.assert_awaited_once_with(controller, [lamp], target_ips={lamp.ip})
    controller.invalidate_screen_sync_mapping.assert_not_called()


def test_cancel_during_preflight_never_starts_capture(window, monkeypatch):
    import asyncio
    from threading import Event
    from unittest.mock import Mock, AsyncMock

    lamps = two_lights(window)
    gate = Event()

    async def slow_verify(controller, bulbs):
        await asyncio.to_thread(gate.wait, 2)
        return [b.ip for b in lamps]

    create = Mock()
    monkeypatch.setattr(qt, "refresh_verified_targets", slow_verify)
    monkeypatch.setattr(qt, "prepare_screen_sync_mapping", AsyncMock())
    monkeypatch.setattr(qt, "FastBulbSenderPool", create)
    window.start.click()
    assert window.starting and window.stop.isEnabled()
    window.stop.click()
    gate.set()
    settle(window)
    create.assert_not_called()
    assert not window.sync_active() and not window.watchdog.isActive()


def test_clap_during_sync_stops_output_before_toggling(window, monkeypatch):
    from unittest.mock import Mock
    two_lights(window)
    events = fake_session(window, monkeypatch)
    window.start.click()
    settle(window)

    async def toggle(ips):
        events.append("toggle")

    monkeypatch.setattr(window.controller, "toggle_all", toggle)
    window.detector = Mock()
    window.clap_token = object()
    window.on_clap(window.clap_token)
    settle(window)
    assert events[-3:] == ["stop", "close", "toggle"]
    assert not window.sync_active()


def test_all_slider_handles_fit_including_extremes(window):
    from PySide6.QtWidgets import QStyle, QStyleOptionSlider

    for slider in window.findChildren(qt.QSlider):
        option = QStyleOptionSlider()
        slider.initStyleOption(option)
        for value in (slider.minimum(), slider.maximum(), slider.value()):
            option.sliderPosition = value
            rect = slider.style().subControlRect(
                QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, slider)
            assert slider.rect().contains(rect), (slider.accessibleName(), rect, slider.rect())
            assert rect.top() >= 2 and rect.bottom() < slider.height() - 2


def test_live_manual_edits_replace_slow_command_without_locking_ui(window, monkeypatch):
    import asyncio
    from threading import Event
    two_lights(window)
    window.show_page("lights")
    first = Event()
    cancelled = Event()
    sent = []

    async def send(ips, *rgb_level):
        sent.append(rgb_level)
        if len(sent) == 1:
            first.set()
            try:
                await asyncio.sleep(5)
            finally:
                cancelled.set()

    monkeypatch.setattr(window.controller, "set_rgb_all", send)
    window.apply_color(qt.QColor("#112233"))
    assert first.wait(1)
    assert window.pending is None
    assert window.controls.isEnabled() and window.start.isEnabled()
    window.level.setSliderDown(True)
    for n in range(150, 200):
        window.level.setValue(n)
    settle(window)
    assert cancelled.is_set()
    assert sent == [(17, 34, 51, 128), (17, 34, 51, 199)]
    window.level.setSliderDown(False)


def test_stop_manual_retries_on_sync_start(window, monkeypatch):
    import asyncio
    from threading import Event
    two_lights(window)
    fake_session(window, monkeypatch)
    first = Event()
    cancelled = Event()

    async def send(ips, level):
        first.set()
        try:
            await asyncio.sleep(5)
        finally:
            cancelled.set()

    monkeypatch.setattr(window.controller, "turn_on_all", send)
    window.level.setValue(140)
    assert first.wait(1)
    window.level.setValue(141)
    window.start.click()
    settle(window)
    assert cancelled.is_set() and not window.manual_timer.isActive()
    assert window.engine and not window.manual_latest and not window.manual_future
    window.stop.click()
    settle(window)


def test_tuning_does_not_schedule_capture_restart(window):
    from unittest.mock import Mock
    window.engine = Mock()
    try:
        for key, value in (("smoothing", .55), ("brightness_mode", "constant"), ("sync_brightness", 91),
                           ("color_boost", 1.5), ("min_brightness", 33)):
            window.setting(key, value)
            window.engine.queue_tuning.assert_called_with(window.config.screen_sync)
            assert not window.reconfigure.isActive()
        window.setting("monitor", 2)
        assert window.reconfigure.isActive()
    finally:
        window.engine = None
