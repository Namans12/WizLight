"""Software timing statistics are distinct from light response latency."""

import pytest

from src.features.screen_sync_v2 import OptimizedCaptureConfig, OptimizedScreenSync


def test_frame_wait_overrun_excludes_intentional_sleep_and_retains_peak(monkeypatch):
    engine = OptimizedScreenSync(lambda colors: None)
    clock = [1.0]
    monkeypatch.setattr("src.features.screen_sync_v2.time.perf_counter", lambda: clock[0])

    def slow_wait(frame_time, target_time):
        clock[0] += target_time - frame_time + 0.15

    monkeypatch.setattr(engine, "_wait_for_next_frame_inner", slow_wait)
    engine._wait_for_next_frame(.01, .05)
    monkeypatch.setattr(engine, "_wait_for_next_frame_inner", lambda *_: None)
    engine._wait_for_next_frame(.01, .05)
    assert engine.debug_snapshot["max_wait_overrun_ms"] == pytest.approx(150)


def test_timing_snapshot_reports_sampled_averages_and_tail():
    engine = OptimizedScreenSync(lambda colors: None, OptimizedCaptureConfig())
    assert engine.debug_snapshot["capture_time_ms"] is None
    assert engine.debug_snapshot["timing_samples"] == 0
    with engine._stats_lock:
        engine._capture_times.extend([0.001, 0.003])
        engine._processing_times.extend([0.004, 0.006])
    snapshot = engine.debug_snapshot
    assert snapshot["timing_samples"] == 2
    assert snapshot["capture_time_ms"] == pytest.approx(2.0)
    assert snapshot["capture_time_p95_ms"] == pytest.approx(2.9)
    assert snapshot["processing_time_ms"] == pytest.approx(5.0)
    assert snapshot["processing_time_p95_ms"] == pytest.approx(5.9)


def test_slow_guarded_captures_are_logged_and_history_is_bounded(monkeypatch):
    import numpy as np

    engine = OptimizedScreenSync(lambda _: pytest.fail("blank leaked"))
    blank = np.zeros((90, 160, 3), dtype=np.uint8)
    clock = [1.0]

    def capture():
        clock[0] += .125
        engine._running = clock[0] < 9
        return blank

    monkeypatch.setattr("src.features.screen_sync_v2.time.perf_counter", lambda: clock[0])
    monkeypatch.setattr(engine, "_capture_frame", capture)
    monkeypatch.setattr(engine, "_wait_for_next_frame", lambda *_: None)
    engine._running = True
    engine._sync_loop_inner()
    snapshot = engine.debug_snapshot
    assert snapshot["max_capture_time_ms"] == 125
    assert len(snapshot["stall_events"]) == 50
    assert snapshot["stall_events"][-1] == {
        "at_s": 9, "stage": "capture", "duration_ms": 125, "backend": "mss",
    }
