# Hardware Color Accuracy Testing

This repo has normal unit tests for color mapping and an opt-in hardware test for the real WiZ bulb plus camera loop.

## Setup

1. Stop screen sync on all devices, pause lighting automations, and turn on the test lamp at a steady white. Close other apps using the camera.
2. Aim a stationary webcam at a matte white surface lit by the bulb. Keep the bulb itself and the monitor out of frame. Dim other lights and avoid overexposing the surface.
3. Copy `hardware_targets.example.json` to `hardware_targets.json`. Set `video` to a local SDR clip with bright scene changes. The script reads the file directly.
4. Confirm each lamp's current IP and OpenCV camera index. Both can change after a reconnect.
5. Set `roi` to `[x, y, width, height]` around an evenly lit patch of the surface in the camera frame. Leave `save_tone_lut` false for a measurement-only run.

`hardware_targets.json` is intentionally ignored by git because it contains local IPs, camera layout, and room-specific ROI values.

## Dry Run

```powershell
python scripts/run_hardware_color_accuracy.py --manifest hardware_targets.json
```

This prints the exact verifier commands without touching the bulb.

## Real Run

```powershell
python scripts/run_hardware_color_accuracy.py --manifest hardware_targets.json --execute
```

The runner calls `scripts/verify_video_color_mapping.py` for each configured bulb, saves annotated scene images plus JSON reports under `output/hardware-runs/<timestamp>/`, then fails if the measured perceptual errors exceed the configured thresholds.

The report records the desktop mixing model and display profile. For physical mixing with orange correction enabled, `target_rgb` is the reference color and `drive_rgb` includes the correction sent to the mapper. The verifier compares settled webcam readings with the reference color. Use consistent camera settings for comparisons. This test does not measure live capture latency or frame smoothing.

The verifier reads the initial lamp state before sending colors and attempts to restore it afterward. A failed restore command fails the run. Check the lamp when the run finishes.

## Pytest Gate

```powershell
$env:RUN_HARDWARE_TESTS = "1"
python -m pytest -m hardware
```

Without `RUN_HARDWARE_TESTS=1`, the real bulb test is skipped, so normal CI and local unit tests stay fast and hardware-free.
