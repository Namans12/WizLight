"""Opt-in color correction and recording safety, without a lamp or camera."""

from dataclasses import replace
from io import StringIO
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from scripts import record_rose_comparison as comparison
from src.core.bulb_controller import BulbController
from src.core.color_mapping import BulbColorProfile, BulbGamutMapper
from src.core.config import BulbConfig, Config, ScreenSyncConfig
from src.features import sync_transport
from src.core.sync_payload import WhiteMode
from src.features.fast_udp_sender import encode_set_pilot_payload, expected_pilot_state, pilot_state_matches

MAC = "010203040506"
ROSE = (255, 100, 108)


def test_trim_is_local_and_cache_isolated():
    profile = BulbColorProfile(mixing_model="physical")
    plain = BulbGamutMapper(profile)
    tuned = BulbGamutMapper(replace(profile, rose_trim=True))
    assert plain._lookup is not tuned._lookup
    assert BulbGamutMapper(profile)._lookup is plain._lookup
    assert tuned.map_rgb(ROSE)[2] < plain.map_rgb(ROSE)[2]
    assert np.array_equal(tuned._gray_lookup, plain._gray_lookup)
    assert np.array_equal(tuned._lookup[:25], plain._lookup[:25])
    for color in [(255, 0, 0), (255, 0, 255), (255, 128, 0), (255, 200, 199),
                  (255, 211, 154), (0, 0, 0), (255, 255, 255)]:
        assert plain.map_rgb(color) == tuned.map_rgb(color)
    assert np.array_equal(BulbGamutMapper()._lookup,
                          BulbGamutMapper(BulbColorProfile(rose_trim=True))._lookup)


@pytest.mark.asyncio
async def test_mac_opt_in_and_rebuild(monkeypatch, tmp_path):
    controller = BulbController()
    settings = ScreenSyncConfig(mixing_model="physical", source_color_space="srgb")
    monkeypatch.setattr(sync_transport, "resolve_auto_display_profile", lambda _: {})
    monkeypatch.setattr(controller, "_load_calibration", lambda *_: None)
    monkeypatch.setattr(controller, "_load_tone_lut", lambda *_: None)

    def fake_bulb(ip):
        return SimpleNamespace(
            mac=ip,
            getBulbConfig=AsyncMock(return_value={"result": {"mac": ip, "moduleName": "test"}}),
            getModelConfig=AsyncMock(return_value={"result": {"nowc": 1}}),
            getUserConfig=AsyncMock(return_value={"result": {"fadeIn": 0}}),
        )

    monkeypatch.setattr(controller, "_get_bulb", fake_bulb)
    other = "020304050607"

    async def mapped(settings):
        await sync_transport.prepare_screen_sync_mapping(controller, [MAC, other], settings)
        return [controller.map_screen_sync_payload_cached(ip, *ROSE) for ip in (MAC, other)]

    plain = await mapped(settings)
    baseline = controller.map_screen_sync_payload_cached(MAC, 255, 255, 255)
    white = replace(settings, native_white_mac="01:02:03:04:05:06")
    assert await mapped(white) == plain
    payloads = controller.map_screen_sync_payloads_cached({MAC: (255, 254, 255), other: (255, 255, 255)})
    assert payloads == {MAC: WhiteMode.DAYLIGHT, other: baseline}
    for rgb in [(0, 0, 0), (40, 40, 40), (255, 235, 215), (0, 255, 0)]:
        assert controller.map_screen_sync_payload_cached(MAC, *rgb) == controller.map_screen_sync_payload_cached(other, *rgb)
    builder = await controller._build_screen_sync_builder(MAC, 255, 255, 255, brightness=200)
    assert builder.pilot_params == {"temp": 6500, "dimming": 78}
    assert await mapped(settings) == plain
    assert controller.map_screen_sync_payload_cached(MAC, 255, 255, 255) == baseline
    settings.rose_trim_mac = "01:02:03:04:05:06"
    file = tmp_path / "config.json"
    Config(screen_sync=settings, _config_path=file).save()
    tuned = await mapped(Config.load(file).screen_sync)
    assert tuned[0][2] < plain[0][2]
    assert tuned[1] == plain[1]
    p3 = await mapped(replace(settings, source_color_space="display-p3"))
    assert p3[0][2] < p3[1][2]
    for option in (dict(rose_trim_mac=""), dict(rose_trim_mac="invalid"),
                   dict(source_color_space="rec2020"), dict(mixing_model="heuristic")):
        actual = await mapped(replace(settings, **option))
        assert actual[0] == actual[1]
        assert not controller._gamut_mappers[MAC].profile.rose_trim
        if "rose_trim_mac" in option:
            assert actual == plain


@pytest.mark.parametrize("level, percent", [(200, 78), (102, 40), (255, 100), (26, 10)])
def test_gray_native_white_delivery(level, percent):
    packet = json.loads(encode_set_pilot_payload(WhiteMode.DAYLIGHT, level))
    assert packet == {"method": "setPilot", "params": {"state": True, "temp": 6500, "dimming": percent}}
    expected = expected_pilot_state(WhiteMode.DAYLIGHT, level)
    assert pilot_state_matches(packet["params"], expected)
    for wrong in ({"state": False}, {"temp": 2700}, {"temp": None}, {"dimming": 66}, {"dimming": None}):
        assert not pilot_state_matches({**packet["params"], **wrong}, expected)


@pytest.fixture(scope="module")
def steps():
    settings = ScreenSyncConfig(mixing_model="physical", min_brightness=43, color_boost=1.14)
    profile = BulbColorProfile(mixing_model="physical", rose_trim=True)
    return comparison.plan(settings, BulbGamutMapper(profile))


@pytest.mark.asyncio
async def test_prepare_uses_discovered_address_without_saving(monkeypatch, tmp_path, steps):
    monkeypatch.setattr(comparison.Path, "home", lambda: tmp_path)
    settings = ScreenSyncConfig(mixing_model="physical", min_brightness=43)
    config = Config(bulbs=[BulbConfig("192.0.2.1", "Test lamp", mac=MAC)], screen_sync=settings)
    config.save()
    saved_bytes = config._config_path.read_bytes()
    monkeypatch.setattr(sync_transport, "resolve_auto_display_profile", lambda _: {})
    controller = BulbController()
    monkeypatch.setattr(comparison, "BulbController", lambda: controller)
    monkeypatch.setattr(controller, "discover", AsyncMock(return_value=[
        {"mac": "111111111111", "ip": "192.0.2.1"}, {"mac": MAC, "ip": "192.0.2.2"},
    ]))
    bulb = SimpleNamespace(
        mac=MAC, getBulbConfig=AsyncMock(return_value={
            "result": {"mac": MAC, "moduleName": "ESP25_SHRGB_01"},
        }),
        getModelConfig=AsyncMock(return_value={"result": {"nowc": 1}}),
        getUserConfig=AsyncMock(return_value={"result": {"fadeIn": 0}}),
    )
    monkeypatch.setattr(controller, "_get_bulb", lambda ip: bulb)
    ip, mac, prepared, _ = await comparison.prepare()
    assert (ip, mac) == ("192.0.2.2", MAC)
    assert prepared == steps
    assert config._config_path.read_bytes() == saved_bytes


def test_sequence_matches_settled_screen_sync(steps):
    assert len(steps) == 19
    assert sum(step["mode"] == "control" for step in steps) == 9
    dark = next(step for step in steps if step["label"] == "dark warm")
    assert dark["lamp"]["dimming"] == 35
    rose = [step for step in steps if step["label"].startswith("rose")]
    assert [step["mode"] for step in rose] == ["baseline", "corrected", "corrected", "baseline"]
    assert all(step["drive"] == ROSE and step["lamp"]["dimming"] == 76 for step in rose)
    assert [step["lamp"] for step in rose[:2]] == [step["lamp"] for step in reversed(rose[2:])]
    for label in ("rose", "cool pink", "warm pink"):
        pair = {s["mode"]: s["lamp"] for s in steps if s["label"] == label}
        assert pair["corrected"]["b"] < pair["baseline"]["b"]
        assert pair["corrected"]["dimming"] == pair["baseline"]["dimming"]


class FakeLamp:
    def __init__(self):
        self.state = dict(comparison.WHITE, mac=MAC)
        self.commands = []

    def ask(self, method="getPilot", params=None, **kwargs):
        if method == "setPilot":
            self.commands.append(params)
            self.state = dict(params, mac=MAC)
        return self.state


@pytest.fixture
def lamp(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "")
    monkeypatch.setattr(comparison.time, "sleep", lambda _: None)
    return FakeLamp()


def test_record_log_and_restore(lamp, steps):
    log = StringIO()
    comparison.record(lamp, MAC, steps, {}, log)
    events = [json.loads(line)["event"] for line in log.getvalue().splitlines()]
    assert events == ["reference"] + ["command", "confirmed"] * len(steps) + ["restored", "end"]
    assert lamp.commands == [s["lamp"] for s in steps] + [comparison.WHITE]


def test_interruption_restores_white(lamp, steps, monkeypatch):
    def interrupt(seconds):
        if seconds == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(comparison.time, "sleep", interrupt)
    with pytest.raises(KeyboardInterrupt):
        comparison.record(lamp, MAC, steps, {}, StringIO())
    assert lamp.commands == [steps[0]["lamp"], comparison.WHITE]


@pytest.mark.parametrize("change", [{"mac": "123456789012"}, {"dimming": 71}, {"sceneId": 4}])
def test_unsafe_start_never_writes(lamp, steps, change):
    lamp.state.update(change)
    with pytest.raises(RuntimeError):
        comparison.record(lamp, MAC, steps, {}, StringIO())
    assert not lamp.commands


def test_cancel_and_changed_identity(lamp, steps, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "q")
    comparison.record(lamp, MAC, steps, {}, StringIO())
    assert not lamp.commands

    def switch_lamp(seconds):
        if seconds == 5:
            lamp.state["mac"] = "abcdef012345"

    monkeypatch.setattr("builtins.input", lambda _: "")
    monkeypatch.setattr(comparison.time, "sleep", switch_lamp)
    with pytest.raises(RuntimeError, match="identity"):
        comparison.record(lamp, MAC, steps, {}, StringIO())
    assert not lamp.commands
