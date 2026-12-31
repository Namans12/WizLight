"""No screen-derived commands during an unavailable projection."""
import numpy as np

from src.features.screen_sync_v2 import OptimizedScreenSync, _blank_projection


def test_guard_accepts_real_blue_and_dark_letterboxed_video():
    frame = np.zeros((90, 160, 3), dtype=np.uint8)
    frame[20:70] = (0, 0, 16)
    assert not _blank_projection(frame)
    frame[:] = (20, 160, 254)
    assert not _blank_projection(frame)
    frame[12:80] = (2, 4, 6)
    assert _blank_projection(frame)


def test_loop_holds_across_overlays_and_single_flashes(monkeypatch):
    updates = []
    engine = OptimizedScreenSync(updates.append)
    black = np.zeros((90, 160, 3), dtype=np.uint8)
    overlay = black.copy()
    overlay[-12:] = (35, 170, 250)
    flash = np.full_like(black, (90, 190, 240))
    red = np.full_like(black, (220, 0, 0))
    green = np.full_like(black, (0, 220, 0))
    frames = iter([red] + [black, overlay, flash] * 30 + [black, green, green])
    engine._running = True

    def capture():
        image = next(frames, None)
        if image is None:
            engine._running = False
        return image

    monkeypatch.setattr(engine, "_capture_frame", capture)
    monkeypatch.setattr(engine, "_wait_for_next_frame", lambda *_: None)
    engine._sync_loop_inner()
    assert len(updates) == 2
    assert updates[0]["all"][0] > 200
    assert updates[-1]["all"][1] > 200


def test_live_tuning_on_static_frames_respects_blank_hold(monkeypatch):
    from src.core.config import ScreenSyncConfig
    from src.features.screen_sync_v2 import build_optimized_capture_config

    settings = ScreenSyncConfig(brightness_mode="constant", sync_brightness=180, color_boost=1.0)
    updates = []
    engine = OptimizedScreenSync(lambda colors: updates.append((colors["all"], engine.output_brightness)),
                                 build_optimized_capture_config(settings, ()))
    amber = np.full((96, 96, 3), (170, 100, 50), dtype=np.uint8)
    black = np.zeros_like(amber)
    frames = [amber, amber, black, amber, amber]

    def capture():
        if len(frames) in (4, 3):
            settings.sync_brightness = 95 if len(frames) == 4 else 135
            settings.color_boost = 1.75
            settings.smoothing = .05
            settings.monitor = 9
            engine.queue_tuning(settings)
        if len(frames) == 1:
            engine._running = False
        return frames.pop(0)

    engine._running = True
    monkeypatch.setattr(engine, "_capture_frame", capture)
    monkeypatch.setattr(engine, "_wait_for_next_frame", lambda *_: None)
    engine._sync_loop_inner()
    assert [brightness for _, brightness in updates] == [180, 95, 135]
    assert updates[0][0] != updates[1][0]
    assert engine.config.monitor == 1
    assert engine.config.smoothing == .05


def test_hold_polls_early_but_confirmation_keeps_full_guard(monkeypatch):
    updates = []
    engine = OptimizedScreenSync(updates.append)
    blank = np.zeros((90, 160, 3), dtype=np.uint8)
    green = np.full_like(blank, (10, 200, 20))
    frames = [blank, green, blank, green, green]
    waits = []

    def capture():
        if len(frames) == 1:
            engine._running = False
        return frames.pop(0)

    monkeypatch.setattr(engine, "_capture_frame", capture)
    monkeypatch.setattr(engine, "_wait_for_next_frame",
                        lambda *_: waits.append((engine._idle_frame, len(updates))))
    engine._running = True
    engine._sync_loop_inner()
    assert waits[:4] == [(True, 0), (False, 0), (True, 0), (False, 0)]
    assert len(updates) == 1
    assert updates[0]["all"][1] > 200
