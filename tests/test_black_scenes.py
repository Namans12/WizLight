from types import SimpleNamespace

import numpy as np
import pytest

from src.core.config import ScreenSyncConfig
from src.features import screen_sync_v2 as sync


def simulate(monkeypatch, mode="cinematic", local=True, fixed=False, overlay=False, zones=False):
    settings = ScreenSyncConfig(black_scene_mode=mode, brightness_mode="constant" if fixed else "follow",
                                mode="zones" if zones else "single", ignore_letterbox=False)
    config = sync.build_optimized_capture_config(settings, ("left", "right") if zones else ())
    config.parallel_regions = False
    events = []
    holds = []
    now = 1.0
    monkeypatch.setattr(sync, "time", SimpleNamespace(perf_counter=lambda: now))
    engine = sync.OptimizedScreenSync(
        lambda colors: events.append((now, dict(colors), {k: engine.output_brightness_for(k) for k in colors})),
        config,
    )
    engine.local_video = local
    engine.on_capture_hold = lambda: holds.append(now)
    green = np.full((96, 160, 3), (0, 255, 0), dtype=np.uint8)
    if zones:
        green[:, :80] = (255, 0, 0)
    black = np.zeros_like(green)
    if overlay:
        black[-10:] = (120, 175, 240)
    frames = iter([(1.0, green), (1.1, black), (1.42, black), (1.65, black),
                   (1.85, black), (2.05, black), (2.1, green), (2.15, green)])

    def capture():
        nonlocal now
        now, frame = next(frames)
        if now == 2.15:
            engine._running = False
        return frame

    engine._running = True
    monkeypatch.setattr(engine, "_capture_frame", capture)
    monkeypatch.setattr(engine, "_wait_for_next_frame", lambda *_: None)
    engine._sync_loop_inner()
    assert not engine._last_error
    return events, holds


@pytest.mark.parametrize("mode", ["cinematic", "ambient"])
@pytest.mark.parametrize("zones", [False, True])
def test_local_fade_keeps_hue_then_recovers(monkeypatch, mode, zones):
    events, holds = simulate(monkeypatch, mode, zones=zones)
    assert not holds
    first, mid, final, restored = events[:4]
    assert [x[0] for x in events[:4]] == [1, 1.65, 1.85, 2.1]
    assert first[1] == mid[1] == restored[1]
    assert len(mid[1]) == (2 if zones else 1)
    assert all(26 < mid[2][k] < first[2][k] for k in mid[2])
    assert restored[2] == first[2]
    if mode == "cinematic":
        assert all(rgb == (0, 0, 0) for rgb in final[1].values())
    else:
        assert final[1] == first[1] and set(final[2].values()) == {26}


@pytest.mark.parametrize("args", [{"mode": "hold"}, {"fixed": True}, {"local": False}, {"overlay": True}])
def test_no_black_commands_when_held(monkeypatch, args):
    events, holds = simulate(monkeypatch, **args)
    assert not any(1.1 <= ts < 2.1 for ts, _, _ in events)
    assert bool(holds) == ("local" in args or "overlay" in args)


def test_black_preference_default_and_validation():
    assert ScreenSyncConfig().black_scene_mode == "cinematic"
    assert ScreenSyncConfig(black_scene_mode="other").black_scene_mode == "cinematic"
    assert not sync.OptimizedScreenSync(lambda _: None).local_video
