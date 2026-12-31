"""Scene-change responsiveness: early wake, brightness snap, jump snap, zone dimming."""

import numpy as np
import pytest

from src.features import screen_sync_v2 as sync_module
from src.features.screen_sync_v2 import GPUCaptureManager, OptimizedCaptureConfig, OptimizedScreenSync
from src.features.sync_transport import brightness_for_bulbs


def _engine(**overrides):
    config = OptimizedCaptureConfig(use_gpu=False, adaptive_fps=False, **overrides)
    return OptimizedScreenSync(lambda colors: None, config)


def test_fixed_capture_honors_60_fps_without_changing_legacy_capture_limit():
    engine = _engine(fps=60, max_fps=60)
    assert engine.config.fps == engine._current_fps == 60
    assert OptimizedCaptureConfig(fps=500).fps == 60
    assert sync_module.CaptureConfig(fps=60).fps == 30


def test_gpu_warmup_only_loads_backend_on_a_worker(monkeypatch):
    import threading
    from types import SimpleNamespace

    calls = []
    monkeypatch.setattr(sync_module, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(sync_module, "HAS_DXCAM", True)
    monkeypatch.setattr(sync_module, "dxcam", None)
    monkeypatch.setattr(sync_module, "_load_dxcam", lambda: calls.append(threading.current_thread()))
    for enabled, monitor in [(False, 2), (True, 0)]:
        assert sync_module.warm_gpu_backend(SimpleNamespace(use_gpu=enabled, monitor=monitor)) is None
    worker = sync_module.warm_gpu_backend(SimpleNamespace(use_gpu=True, monitor=2))
    worker.join(timeout=1)
    assert calls == [worker]
    assert worker is not threading.current_thread()


def test_shadow_cut_does_not_accumulate_on_a_gradual_fade():
    engine = _engine(brightness_mode="follow")
    engine._frame_dt = 1 / 30
    for raw in range(25, 70, 5):
        engine._finalize_output_brightness(raw, True, 255)
    assert 35 < engine.output_brightness_for("all") < 65


def test_follow_brightness_snaps_on_a_scene_cut_and_smooths_otherwise():
    engine = _engine(brightness_mode="follow")
    engine._frame_dt = 1 / 30
    engine._finalize_output_brightness(60.0, True, 255)
    assert engine.output_brightness_for("all") == 60

    # Small step without a cut: smoothed, so it has not reached the target.
    engine._finalize_output_brightness(100.0, True, 255)
    assert 60 < engine.output_brightness_for("all") < 100

    # Same step size on a detected cut: applied at once.
    engine._frame_scene_cut = True
    engine._finalize_output_brightness(140.0, True, 255)
    assert engine.output_brightness_for("all") == 140

    # A large step is a scene change even without the cut flag.
    engine._frame_scene_cut = False
    engine._finalize_output_brightness(250.0, True, 255)
    assert engine.output_brightness_for("all") == 250


def test_brightness_smoothing_depends_on_elapsed_time_not_frame_count():
    slow, fast = _engine(brightness_mode="follow"), _engine(brightness_mode="follow")
    for engine, dt in ((slow, 1 / 15), (fast, 1 / 30)):
        engine._frame_dt = dt
        engine._finalize_output_brightness(60.0, True, 255)
    # Two fast frames cover the same time as one slow frame.
    slow._finalize_output_brightness(120.0, True, 255)
    fast._finalize_output_brightness(120.0, True, 255)
    fast._finalize_output_brightness(120.0, True, 255)
    assert abs(slow._smoothed_brightness["all"] - fast._smoothed_brightness["all"]) < 0.5


def _run_two_frames(monkeypatch, frame_diff):
    updates = []
    engine = OptimizedScreenSync(
        lambda colors: record(colors),
        OptimizedCaptureConfig(use_gpu=False, adaptive_fps=False, smoothing=0.6, predictive_smoothing=False),
    )
    frames = iter([{"all": (255, 20, 0)}, {"all": (0, 40, 255)}])
    captures = []

    def record(colors):
        updates.append(dict(colors))
        if len(updates) == 2:
            engine._running = False

    def capture():
        captures.append(1)
        if len(captures) > 2:
            # Out of frames: stop instead of looping on StopIteration forever.
            engine._running = False
        return np.full((8, 8, 3), 128, dtype=np.uint8)

    def update(_frame):
        engine._motion_detector.last_diff = frame_diff
        engine._motion_detector.last_scene_cut = False
        return 0.0

    class NoWaitPacer:
        def sleep(self, seconds):
            pass

        def close(self):
            pass

    # Smooth as one 30 FPS frame regardless of how fast the un-paced loop runs,
    # so the result does not depend on the host's timer resolution.
    target_smoothing = engine._target_smoothing
    monkeypatch.setattr(engine, "_target_smoothing", lambda motion, _dt: target_smoothing(motion, 1.0 / 30.0))
    monkeypatch.setattr(engine, "_capture_frame", capture)
    monkeypatch.setattr(engine, "_extract_colors", lambda _frame: next(frames))
    monkeypatch.setattr(engine._motion_detector, "update", update)
    monkeypatch.setattr(sync_module, "FramePacer", NoWaitPacer)
    monkeypatch.setattr(sync_module.time, "sleep", lambda duration: None)
    engine._running = True
    engine._sync_loop()
    assert len(updates) == 2, updates
    return updates, engine.debug_snapshot


def _play_frames(monkeypatch, frames, mode="follow", **settings):
    engine = _engine(brightness_mode=mode, sync_brightness=102, min_brightness=0, **settings)
    outputs = []
    engine.on_color_change = lambda colors: outputs.append(
        (colors["all"], engine.output_brightness_for("all"), engine.output_brightness)
    )
    frames = iter(frames)
    clock = [1.0]

    def grab():
        clock[0] += 1 / 30
        frame = next(frames, None)
        if frame is None:
            engine._running = False
        return frame

    monkeypatch.setattr(engine, "_capture_frame", grab)
    monkeypatch.setattr(engine, "_wait_for_next_frame", lambda *_: None)
    monkeypatch.setattr(sync_module.time, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(sync_module.time, "sleep", lambda _: None)
    engine._running = True
    engine._sync_loop_inner()
    return engine, outputs


@pytest.mark.parametrize("mode,expected", [("follow", 65), ("constant", 102)])
def test_dark_hue_jump_sends_its_own_brightness_on_the_first_frame(monkeypatch, mode, expected):
    red = np.full((90, 160, 3), [25, 0, 0], dtype=np.uint8)
    blue = np.full_like(red, [0, 0, 63])
    engine, outputs = _play_frames(monkeypatch, [red, blue, blue], mode)
    assert engine._cuts_detected + engine._jump_snaps == 1
    assert outputs[1:] == [((0, 0, 255), expected, expected)]


def test_final_shade_and_floor_are_not_left_waiting_for_refresh(monkeypatch):
    pink = np.full((90, 160, 3), [65, 25, 25], dtype=np.uint8)
    red = np.full_like(pink, [65, 0, 0])
    dim = np.full_like(pink, [25, 0, 0])
    _, outputs = _play_frames(monkeypatch, [pink] + [red] * 24 + [dim] * 18,
                              smoothing=0.18, min_color_delta=6, predictive_smoothing=False)
    assert outputs.count(((255, 0, 0), 65, 65)) == 1
    assert outputs[-1] == ((255, 0, 0), 26, 26)


@pytest.mark.parametrize("mode", ["follow", "constant"])
def test_dark_same_hue_cut_arrives_without_intermediate_dimming(monkeypatch, mode):
    dim = np.full((90, 160, 3), [25, 0, 0], dtype=np.uint8)
    shade = np.full_like(dim, [65, 0, 0])
    _, outputs = _play_frames(monkeypatch, [dim] + [shade] * 8 + [dim] * 8, mode)
    expected = [26, 65, 26] if mode == "follow" else [102]
    assert outputs == [((255, 0, 0), level, level) for level in expected]


def test_tiny_color_change_does_not_bypass_delta_filter(monkeypatch):
    red = np.full((90, 160, 3), [200, 50, 50], dtype=np.uint8)
    nearby = np.full_like(red, [200, 52, 52])
    _, outputs = _play_frames(monkeypatch, [red] + [nearby] * 24, "constant", min_color_delta=10)
    assert len(outputs) == 1


def test_large_colour_jump_is_followed_at_once_without_a_detected_cut(monkeypatch):
    updates, snapshot = _run_two_frames(monkeypatch, frame_diff=0.05)
    assert updates[1]["all"] == (0, 40, 255)
    assert snapshot["jump_snaps"] == 1


def test_colour_jump_on_an_unchanged_frame_stays_smoothed(monkeypatch):
    # No real frame change: an unstable extraction must not make the lamp jump.
    updates, snapshot = _run_two_frames(monkeypatch, frame_diff=0.0)
    assert updates[1]["all"] != (0, 40, 255)
    assert snapshot["jump_snaps"] == 0


def test_poll_change_reports_new_frames_and_grab_serves_them_without_recapturing():
    red = np.zeros((64, 64, 4), dtype=np.uint8)
    red[:, :, 2] = 255  # BGRA
    blue = np.zeros((64, 64, 4), dtype=np.uint8)
    blue[:, :, 0] = 255

    class Camera:
        def __init__(self):
            self.frames = [red, None, blue]
            self.calls = 0

        def grab(self, *, new_frame_only=True, copy=True):
            self.calls += 1
            return self.frames.pop(0) if self.frames else None

    capture = GPUCaptureManager()
    capture._camera = Camera()
    assert tuple(capture.grab()[0, 0]) == (255, 0, 0)
    assert capture.poll_change() is None  # screen unchanged
    change = capture.poll_change()
    assert change is not None and change > sync_module._EARLY_WAKE_CHANGE
    calls = capture._camera.calls
    assert tuple(capture.grab()[0, 0]) == (0, 0, 255)
    assert capture._camera.calls == calls  # served the polled frame


@pytest.mark.parametrize("backend", ["dxgi", "winrt"])
@pytest.mark.parametrize("next_frame", ["blue", "static", "blocked", "error"])
def test_small_poll_does_not_hide_the_next_rose_to_blue_cut(backend, next_frame):
    rose = np.full((64, 64, 3), [162, 67, 72], dtype=np.uint8)
    cursor = rose.copy()
    cursor[:2, :2] = 255
    blue = np.full_like(rose, [17, 48, 228])
    blocked = np.zeros_like(rose)

    class Camera:
        frames = [rose, cursor, {"blue": blue, "blocked": blocked}.get(next_frame)]

        def grab(self, **kwargs):
            frame = self.frames.pop(0)
            if frame is None and next_frame == "error":
                raise OSError("capture lost")
            return frame

    capture = GPUCaptureManager(backend=backend)
    capture._camera = Camera()
    capture.grab()
    assert capture.poll_change() < sync_module._EARLY_WAKE_CHANGE
    latest = capture.grab()
    if next_frame == "error":
        assert latest is None
    elif next_frame == "blocked":
        assert sync_module._blank_projection(latest)
    else:
        assert np.array_equal(latest, blue if next_frame == "blue" else cursor)


def test_windows_graphics_capture_session_is_created_without_the_yellow_border(monkeypatch):
    seen = {}

    class Camera:
        def grab(self, **kwargs):
            return None

        def release(self):
            pass

    def create(**kwargs):
        seen["border"] = sync_module.os.environ.get("DXCAM_WINRT_BORDER_REQUIRED")
        return Camera()

    monkeypatch.delenv("DXCAM_WINRT_BORDER_REQUIRED", raising=False)
    monkeypatch.setattr(sync_module, "HAS_DXCAM", True)
    monkeypatch.setattr(sync_module, "dxcam", type("Backend", (), {"create": staticmethod(create)}))
    capture = GPUCaptureManager(backend="winrt")
    assert capture.start()
    capture.stop()
    assert seen["border"] == "0"


def test_winrt_polled_frame_cannot_revert_to_an_older_backend_cache():
    red = np.zeros((64, 64, 4), dtype=np.uint8)
    red[:, :, 2] = 255
    blue = np.zeros_like(red)
    blue[:, :, 0] = 255

    class Camera:
        # DXCam only updates its fallback cache on new_frame_only=False.
        # A True poll can consume a newer frame while leaving that cache old.
        def __init__(self):
            self.frames = [red, blue]
            self.cached = None

        def grab(self, *, new_frame_only=True, copy=True):
            if self.frames:
                frame = self.frames.pop(0)
                if not new_frame_only:
                    self.cached = frame
                return frame
            return None if new_frame_only else self.cached

    capture = GPUCaptureManager(backend="winrt")
    capture._camera = Camera()
    assert tuple(capture.grab()[0, 0]) == (255, 0, 0)
    assert capture.poll_change() > sync_module._EARLY_WAKE_CHANGE
    assert tuple(capture.grab()[0, 0]) == (0, 0, 255)
    for _ in range(3):
        assert tuple(capture.grab()[0, 0]) == (0, 0, 255)
    assert capture.poll_change() in (None, 0.0)


def test_winrt_static_poll_skips_the_frame_conversion():
    red = np.zeros((64, 64, 4), dtype=np.uint8)
    red[:, :, 2] = 255
    blue = np.zeros_like(red)
    blue[:, :, 0] = 255

    class Duplicator:
        updated = False

    class Camera:
        def __init__(self):
            self._duplicator = Duplicator()
            self.cached = red
            self.copies = []

        def grab(self, *, new_frame_only=True, copy=True):
            assert new_frame_only is False  # keeps dxcam's fallback cache coherent
            self.copies.append(copy)
            return self.cached

    capture = GPUCaptureManager(backend="winrt")
    capture._camera = Camera()
    assert tuple(capture.grab()[0, 0]) == (255, 0, 0)

    def explode(frame):
        raise AssertionError("a static poll must not convert the frame")

    capture._to_rgb = explode
    for _ in range(5):
        assert capture.poll_change() is None
    assert capture._camera.copies[1:] == [False] * 5  # polls never copy

    del capture._to_rgb
    capture._camera.cached = blue
    capture._camera._duplicator.updated = True
    assert capture.poll_change() > sync_module._EARLY_WAKE_CHANGE
    assert tuple(capture.grab()[0, 0]) == (0, 0, 255)


def test_poll_conversion_error_is_contained_and_recorded():
    frame = np.zeros((64, 64, 4), dtype=np.uint8)

    class Camera:
        def grab(self, *, new_frame_only=True, copy=True):
            return frame

    capture = GPUCaptureManager()
    capture._camera = Camera()

    def explode(_frame):
        raise ValueError("bad frame")

    capture._to_rgb = explode
    assert capture.poll_change() is None
    assert "bad frame" in capture._last_error


def test_dxgi_grab_and_poll_keep_owned_pixels_when_driver_reuses_bgra_buffer():
    raw = np.empty((60, 80, 4), dtype=np.uint8)

    class Camera:
        def grab(self, *, new_frame_only=True, copy=True):
            assert new_frame_only and not copy
            return raw

    capture = GPUCaptureManager()
    capture._camera = Camera()
    raw[:] = (72, 65, 162, 255)
    rose = capture.grab()
    raw[:] = (227, 47, 16, 255)
    assert capture.poll_change() >= sync_module._EARLY_WAKE_CHANGE
    raw.fill(0)
    blue = capture.grab()
    assert tuple(rose[0, 0]) == (162, 65, 72)
    assert tuple(blue[0, 0]) == (16, 47, 227)
    assert sync_module._blank_projection(capture.grab())


def test_wait_survives_a_raising_poll_and_sleeps_the_remaining_time():
    engine = _engine()
    engine.config.adaptive_fps = True
    engine.config.max_fps = 30

    class Gpu:
        is_active = True
        poll_waits_for_frame = False

        def poll_change(self):
            raise RuntimeError("capture exploded")

    class Pacer:
        slept = 0.0

        def sleep(self, seconds):
            self.slept += seconds

    engine._gpu_capture, engine._frame_pacer, engine._running = Gpu(), Pacer(), True
    engine._wait_for_next_frame(0.001, 0.25)  # must not raise
    assert "capture exploded" in engine._last_error
    # The fake pacer takes no wall time, so the fallback sleeps the whole
    # remainder; a real one has already consumed the head by then.
    assert engine._frame_pacer.slept > 0.2


@pytest.mark.parametrize("idle,adaptive", [(False, True), (True, True), (True, False)])
def test_idle_gpu_replay_does_not_delay_first_cut_or_override_fixed_fps(monkeypatch, idle, adaptive):
    from types import SimpleNamespace

    engine = _engine(fps=30, max_fps=30)
    engine.config.adaptive_fps = adaptive
    engine._idle_frame = idle
    engine._running = True
    clock = [1.0]
    monkeypatch.setattr(sync_module.time, "perf_counter", lambda: clock[0])
    engine._frame_pacer = SimpleNamespace(sleep=lambda dt: clock.__setitem__(0, clock[0] + dt))
    engine._gpu_capture = SimpleNamespace(is_active=True, poll_change=lambda: 0.5)
    engine._wait_for_next_frame(0.0, 1 / 15 if adaptive else 1 / 30)
    if idle and adaptive:
        assert 0.004 <= clock[0] - 1.0 <= 0.012
    else:
        assert clock[0] - 1.0 == pytest.approx(1 / 30)


def test_wait_returns_early_when_the_polled_frame_changed():
    engine = OptimizedScreenSync(
        lambda colors: None,
        OptimizedCaptureConfig(use_gpu=False, adaptive_fps=True, min_fps=4, max_fps=30),
    )

    class Gpu:
        is_active = True
        poll_waits_for_frame = False
        polls = 0

        def poll_change(self):
            self.polls += 1
            return 0.5 if self.polls == 2 else None

    class Pacer:
        slept = 0.0

        def sleep(self, seconds):
            self.slept += seconds

    engine._gpu_capture, engine._frame_pacer, engine._running = Gpu(), Pacer(), True
    engine._wait_for_next_frame(0.001, 0.25)
    assert engine._gpu_capture.polls == 2
    assert engine._frame_pacer.slept < 0.1  # nowhere near the 250 ms interval
    assert engine.debug_snapshot["early_wakes"] == 1


@pytest.mark.parametrize("poll_delay", [0.0, 0.01])
def test_winrt_empty_polls_are_paced_without_double_wait(monkeypatch, poll_delay):
    engine = _engine()
    engine.config.adaptive_fps = True
    engine.config.max_fps = 30
    clock = [10.0]
    sleeps = []

    class Gpu:
        is_active = True
        poll_waits_for_frame = True
        polls = 0

        def poll_change(self):
            self.polls += 1
            assert self.polls < 70, "No-frame capture must not busy-spin"
            clock[0] += poll_delay
            return None

    class Pacer:
        def sleep(self, seconds):
            assert seconds > 0
            sleeps.append(seconds)
            clock[0] += seconds

    monkeypatch.setattr(sync_module.time, "perf_counter", lambda: clock[0])
    engine._gpu_capture, engine._frame_pacer, engine._running = Gpu(), Pacer(), True
    engine._wait_for_next_frame(0.001, 0.25)
    assert 10.249 <= clock[0] <= 10.26
    if poll_delay:
        assert len(sleeps) == 1  # only the initial frame-rate cap; polls waited already
    else:
        assert len(sleeps) > 1


def test_each_zone_dims_with_its_own_part_of_the_picture():
    engine = OptimizedScreenSync(
        lambda colors: None,
        OptimizedCaptureConfig(
            mode="zones", active_regions=("left", "right"), use_gpu=False, parallel_regions=False,
            brightness_mode="follow", ignore_letterbox=False,
        ),
    )
    image = np.zeros((90, 160, 3), dtype=np.uint8)
    image[:, :80] = (0, 0, 60)     # dim blue left
    image[:, 80:] = (255, 40, 0)   # bright red right
    colors = engine._extract_colors(image)
    assert set(colors) == {"left", "right"}
    left, right = engine.output_brightness_for("left"), engine.output_brightness_for("right")
    assert left < right - 60
    assert engine.output_brightness == right

    levels = brightness_for_bulbs(engine, ["a", "b"], "zones", {"a": "left", "b": "right"})
    assert levels == {"a": left, "b": right}
    assert brightness_for_bulbs(engine, ["a", "b"], "single", {}) == engine.output_brightness


def test_changing_opposite_zone_does_not_shift_tint():
    engine = _engine(mode="zones", active_regions=("left", "right"),
                     parallel_regions=False, ignore_letterbox=False)
    frame = np.full((90, 160, 3), (160, 157, 155), dtype=np.uint8)
    original = engine._extract_colors(frame)
    frame[:, 80:] = (0, 0, 255)
    changed = engine._extract_colors(frame)
    assert original["left"] == changed["left"]
    assert original["right"] != changed["right"]


def test_physical_orange_trim_preserves_the_other_recorded_patches_and_dimming():
    from src.core.config import ScreenSyncConfig

    patches = (
        (255, 0, 0), (0, 255, 0), (0, 0, 255), (0, 255, 255),
        (255, 0, 255), (255, 255, 0), (255, 128, 0), (255, 176, 144),
        (128, 128, 128), (160, 157, 155), (155, 160, 160), (255, 255, 255),
        (32, 32, 32), (0, 0, 0),
    )
    for patch in patches:
        frame = np.full((90, 160, 3), patch, dtype=np.uint8)
        outputs = []
        for model, trim in (("physical", False), ("physical", True), ("heuristic", True)):
            settings = ScreenSyncConfig(mixing_model=model, physical_color_trim=trim, use_gpu=False)
            config = sync_module.build_optimized_capture_config(settings, ())
            engine = OptimizedScreenSync(lambda _: None, config)
            if patch == (0, 0, 0):
                engine._black_since = sync_module.time.perf_counter() - 1
            outputs.append((engine._extract_colors(frame)["all"], engine.output_brightness))
        (original, level), (tuned, tuned_level), (heuristic, heuristic_level) = outputs
        assert level == tuned_level == heuristic_level
        assert original == heuristic
        if patch == (255, 128, 0):
            assert tuned == (255, 148, 0)
        else:
            assert tuned == original


def test_physical_orange_trim_preserves_dark_gray_in_other_zone():
    frame = np.full((90, 160, 3), 32, dtype=np.uint8)
    frame[:, :80] = (255, 128, 0)
    for mode in ("follow", "constant"):
        engine = _engine(
            mode="zones", active_regions=("left", "right"), ignore_letterbox=False,
            parallel_regions=False, physical_color_trim=False, brightness_mode=mode,
        )
        original = engine._extract_colors(frame)
        engine.config.physical_color_trim = True
        tuned = engine._extract_colors(frame)
        assert tuned["right"] == original["right"] == (255, 255, 255)
        assert tuned["left"][1] > original["left"][1]


def test_legacy_fixed_capture_uses_same_fps_for_gpu_and_cpu():
    from src.core.config import ScreenSyncConfig
    from src.features.screen_sync_v2 import build_optimized_capture_config

    settings = ScreenSyncConfig(adaptive_fps=False, fps=48, max_fps=12)
    capture = build_optimized_capture_config(settings, ())
    assert capture.fps == capture.max_fps == 48


def test_faint_tint_cannot_swing_scene_brightness(monkeypatch):
    levels = []
    for tint in range(0, 61, 4):
        frame = np.full((90, 160, 3), (160, 160 - tint // 2, 160 - tint), dtype=np.uint8)
        levels.append(_play_frames(monkeypatch, [frame] * 3)[1][-1][1])
    # Pure gray and clearly tinted scenes keep their tuned levels.
    assert (levels[0], levels[-1]) == (95, 185)
    assert levels == sorted(levels)
    assert max(b - a for a, b in zip(levels, levels[1:])) <= 20


def test_dark_gray_fade_does_not_trigger_cut_on_each_step():
    detector = sync_module.MotionDetector()
    for value in (12, 20, 28, 36, 44, 36, 28, 20, 12):
        detector.update(np.full((90, 160, 3), value, dtype=np.uint8))
        assert not detector.last_scene_cut


def test_dark_cut_is_detected_but_a_dark_fade_or_pan_is_not():
    rng = np.random.default_rng(4)
    shot = rng.integers(0, 40, (90, 160, 3)).astype(np.uint8)
    other = np.zeros_like(shot)
    other[:, 40:] = (6, 14, 30)
    detector = sync_module.MotionDetector()
    detector.update(shot)
    detector.update(other)
    assert detector.last_scene_cut
    for frames in (
        [(shot * (1 - i / 30)).astype(np.uint8) for i in range(25)],
        [np.roll(shot, i, axis=1) for i in range(25)],
    ):
        detector.reset()
        for frame in frames:
            detector.update(frame)
            assert not detector.last_scene_cut


def test_edge_shortcut_agrees_with_full_float_crop_on_bars_and_thresholds():
    from src.features.screen_sync import detect_content_bounds

    rng = np.random.default_rng(47)
    for extent in (0, 1, 2, 3, 30, 45):
        for peak in (16, 17, 25, 255):
            image = rng.integers(0, peak + 1, (80, 100, 3), dtype=np.uint8)
            image[:extent] = 0
            image[:, :extent] = 0
            image[0, :extent] = 255
            for pixels in (image, image[::-1], image[:, ::-1], image.transpose(1, 0, 2)):
                assert detect_content_bounds(pixels) == detect_content_bounds(pixels.astype(np.float32))
