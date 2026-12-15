"""Replay identical frames through both desktop launch paths, up to UDP I/O."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest

from src.core.bulb_controller import BulbController
from src.core.config import ScreenSyncConfig
from src.features import screen_sync_v2 as sync, sync_transport
from src.features.fast_udp_sender import encode_set_pilot_payload

pytest.importorskip("PySide6")
pytest.importorskip("customtkinter")
from src.gui import modern_app as tk, qt_preview as qt  # noqa: E402

IPS = ["192.0.2.1", "192.0.2.2"]


class Recorder:
    def __init__(self, **options):
        self.options = options
        self.events = []

    def send_payload_map(self, payloads, brightness):
        self.events.append(tuple(encode_set_pilot_payload(
            payloads[ip], brightness[ip] if isinstance(brightness, dict) else brightness
        ) for ip in IPS))

    def invalidate(self):
        self.events.append("hold")

    def close(self):
        pass


def replay(engine):
    def fill(rgb):
        return np.full((96, 160, 3), rgb, dtype=np.uint8)

    split = fill((30, 50, 245))
    split[:, 80:] = (96, 12, 6)
    overlay = fill(0)
    overlay[-6:, 30:90] = (80, 170, 255)
    frames = [fill((193, 24, 8)), split, split[:, ::-1], fill((26, 21, 13)), fill(160),
              fill(0), overlay, fill((80, 170, 255)), fill(0), fill((12, 213, 31)), fill((12, 213, 31))]
    clock = sync.time
    clock.now = 0
    engine._running = True
    engine._capture_frame = lambda: frames.pop(0)

    def advance(*_):
        clock.now += 1 / 24
        engine._running = bool(frames)

    engine._wait_for_next_frame = advance
    engine._sync_loop_inner()
    assert not frames


def controller(monkeypatch):
    device = BulbController()
    metadata = AsyncMock(return_value={"result": {"moduleName": "Test", "mac": "aabbccddeeff"}})
    bulb = SimpleNamespace(getBulbConfig=metadata, getModelConfig=metadata, getUserConfig=metadata)
    monkeypatch.setattr(device, "_get_bulb", lambda ip: bulb)
    monkeypatch.setattr(device, "_load_calibration", lambda *args: None)
    monkeypatch.setattr(device, "_load_tone_lut", lambda *args: None)
    return device


@pytest.mark.parametrize("mode", ["single", "zones"])
@pytest.mark.parametrize("brightness", ["follow", "constant"])
@pytest.mark.parametrize("model", ["heuristic", "physical"])
def test_desktop_packet_parity(monkeypatch, mode, brightness, model):
    settings = ScreenSyncConfig(mode=mode, brightness_mode=brightness, mixing_model=model,
                                bulb_layout=dict(zip(IPS, ["left", "right"])), use_gpu=False,
                                smoothing=.47, color_boost=1.6, max_fps=12)
    clock = SimpleNamespace()
    clock.monotonic = clock.perf_counter = lambda: clock.now
    monkeypatch.setattr(sync, "time", clock)
    monkeypatch.setattr(sync.OptimizedScreenSync, "start", replay)
    monkeypatch.setattr(sync_transport, "resolve_auto_display_profile", lambda settings: {})
    monkeypatch.setattr(qt, "refresh_verified_targets", AsyncMock(return_value=IPS))
    for module in (tk, qt):
        monkeypatch.setattr(module, "FastBulbSenderPool", Recorder)

    runner = SimpleNamespace(submit=Mock())
    gui = SimpleNamespace(controller=controller(monkeypatch), _closing=False, _async_runner=runner,
                          root=Mock(), _poll_sync_launch=Mock())
    asyncio.run(tk.prepare_screen_sync_mapping(gui.controller, IPS, settings))
    tk.WizLightModernGUI._finish_sync_start(gui, IPS, IPS, settings)
    gui._sync_launch_future.result(timeout=5)
    preview = SimpleNamespace(controller=controller(monkeypatch), runner=runner)
    engine, transport, _, actual_mode, warning = asyncio.run(qt.Preview.launch(preview, [], settings))
    expected = gui._screen_sync_transport.fast_sender
    actual = transport.fast_sender
    assert warning is None
    assert mode == actual_mode
    assert engine.config == gui.screen_sync.config
    assert engine.config.max_fps == 12
    assert expected.options == actual.options
    assert expected.events == actual.events
    assert actual.events[-2] == "hold" and actual.events.count("hold") == 1
    packets = [p for p in actual.events if p != "hold"]
    assert len(set(packets)) >= 4
    assert any(left != right for left, right in packets) == (mode == "zones")
    runner.submit.assert_not_called()
    transport.close()
    gui._screen_sync_transport.close()
