"""Exercise the optical verifier without connecting to a bulb or webcam."""

import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest

from scripts import verify_video_color_mapping as verify
from src.core.config import ScreenSyncConfig
from src.features import sync_transport


@pytest.fixture
def rig(tmp_path, monkeypatch):
    video = tmp_path / "sample.mp4"
    video.touch()
    monkeypatch.setattr(sys, "argv", [
        "verify", str(video), "--ip", "192.0.2.1", "--camera", "0", "--roi", "1,1,8,8",
        "--settle", "0", "--output-dir", str(tmp_path),
    ])
    settings = ScreenSyncConfig(mixing_model="physical", physical_color_trim=True)
    monkeypatch.setattr(verify.Config, "load", lambda: SimpleNamespace(screen_sync=settings))
    monkeypatch.setattr(sync_transport, "resolve_auto_display_profile", lambda _: {})
    controller = verify.BulbController()
    controller.get_state = AsyncMock(return_value=SimpleNamespace(is_on=True))
    controller.set_screen_sync_rgb = AsyncMock()
    controller._get_bulb = Mock(side_effect=AssertionError("Unexpected network access"))

    async def prepare(ips, **options):
        profile = SimpleNamespace(mac=None, model_name="test", **options)
        controller._gamut_mappers[ips[0]] = SimpleNamespace(profile=profile, map_rgb=lambda rgb: (*rgb, 0))

    controller.prepare_screen_sync_mappers = prepare
    monkeypatch.setattr(verify, "BulbController", lambda: controller)
    monkeypatch.setattr(verify, "load_saved_camera_settings", lambda *_: (None, None))
    monkeypatch.setattr(verify, "detect_scene_times", lambda *_: ([0], 1))
    monkeypatch.setattr(verify, "open_camera", Mock())
    monkeypatch.setattr(verify, "assert_camera_feed_live", Mock())
    monkeypatch.setattr(verify, "stabilize_camera_feed", Mock())
    monkeypatch.setattr(verify.cv2, "destroyAllWindows", Mock())
    video_stream = Mock()
    video_stream.read.return_value = (True, np.full((96, 160, 3), 128, np.uint8))
    monkeypatch.setattr(verify.cv2, "VideoCapture", Mock(return_value=video_stream))
    monkeypatch.setattr(verify, "enhance_color", lambda *args, **kwargs: (200, 100, 0))
    monkeypatch.setattr(verify, "capture_measurement", Mock(return_value=(200, 100, 0)))
    monkeypatch.setattr(verify, "restore_state", Mock())
    return settings, controller


@pytest.mark.parametrize("model, trim, green", [
    ("physical", True, 116), ("physical", False, 100), ("heuristic", True, 100),
])
def test_verifier_uses_saved_mapping_and_scores_original_target(rig, tmp_path, model, trim, green):
    settings, controller = rig
    settings.mixing_model, settings.physical_color_trim = model, trim
    assert verify.main() == 0
    controller.set_screen_sync_rgb.assert_awaited_once_with("192.0.2.1", 200, green, 0)
    verify.restore_state.assert_called_once()
    report = json.loads((tmp_path / "sample/verification_report.json").read_text())
    assert report["mixing_model"] == model
    assert report["scenes"][0]["target_rgb"] == [200, 100, 0]
    assert report["scenes"][0]["payload"] == [200, green, 0, 0]
    assert report["summary"]["mean_error"] == 0


def test_verifier_aborts_if_initial_state_is_unknown(rig):
    _, controller = rig
    controller.get_state.return_value = None
    with pytest.raises(RuntimeError, match="initial bulb state"):
        verify.main()
    verify.open_camera.assert_not_called()
    controller.set_screen_sync_rgb.assert_not_awaited()
    verify.restore_state.assert_not_called()


def test_restore_failure_is_reported_and_camera_released(rig):
    verify.restore_state.side_effect = RuntimeError("restore failed")
    with pytest.raises(RuntimeError, match="restore failed"):
        verify.main()
    verify.open_camera.return_value.release.assert_called_once()
