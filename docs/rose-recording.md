# Final rose comparison on Windows

Use the same RGBW lamp and wall as the first Tab S9 Ultra recording. The test compares current Physical mapping with a small reduction in blue around muted rose. It temporarily changes the selected lamp, requires a steady white starting state, and leaves saved settings and calibration files alone.

## Set up the room and tablet

1. Stop all screen sync sessions and automated lighting, including on the TV and phone. Keep the PC and light on the same local network.
2. In WiZ, choose steady white at **6500 K and 70%**. Turn off other lights and keep daylight out. Aim the rear 1× camera at the white wall. Exclude the bulb, reflections and screens. Support the tablet so it cannot move.
3. Choose **Pro Video, FHD 30, SDR**, with fixed white balance at **5000 K**, shutter **1/60 s**, ISO **400** to start and manual or locked focus. Disable automatic frame rate, HDR and filters if present. Leave EV alone when ISO and shutter are manual.
4. Before recording, adjust ISO only if needed. Aim for the main wall peak roughly halfway to two-thirds across the histogram under the starting white. If the wall is too dark try ISO 800. If highlights crowd the right edge try ISO 200 or 100. Keep every setting fixed throughout. The goal is a bright, unclipped reference with usable shadows.

## Record one continuous clip

1. Double-click `scripts\Record-WizLight-Rose.cmd` in the repository. The launcher uses Python 3.10. It checks that exactly one saved light is selected, that the profile matches the test model, and that the lamp reports the expected identity and white setting. Use Single, Follow brightness, Physical and sRGB or Windows Auto.
2. Wait for **Ready**. Start recording on the tablet, wait two seconds and press **Enter** on the PC once. Before starting, Q then Enter cancels.
3. Leave everything alone for roughly 75 seconds. A white dip marks the start. Rose appears twice in opposite orders. Close shades may look almost identical. Stop recording only after **DONE**. The last five seconds of white are a reference.
4. Copy the original MP4 to the PC without editing, compression or messaging-app conversion. Keep the matching `output/tab-pro-video/rose-*.jsonl` timing log. Report the MP4 path and final ISO, shutter speed and white balance.
5. If interrupted, wait for the tool to restore white. If it reports a failure or loses contact, check the lamp in WiZ and restore **6500 K at 70%** manually. Keep incomplete logs separate from a successful recording.

## What the comparison checks

The script feeds steady RGB frames through desktop extraction, adaptive color boost, the saved orange trim, full-drive normalization, brightness following, bulb mapping and packet encoding. It reads device status for each step and holds for three seconds after confirmation. The log contains the target, normalized drive, commanded lamp values and timestamps. This tests settled color, excluding screen capture, motion and latency. Camera results are relative to this setup.

The nine control colors must generate identical commands with either mapping. Repeated rose and two neighboring pinks test whether reducing blue improves hue consistently without overshooting toward orange. Check the opening and closing whites for drift and examine clipped channels before interpreting the video.

The recording tool uses an in-memory copy of the settings. It constructs both versions regardless of the live selection. Run `py -3.10 scripts/record_rose_comparison.py` without arguments for a simulated preview with a representative profile.

## Live sync

On Windows and macOS, choose **Physical** in Screen Sync and select the light under **Rose correction**. Select **Off** to restore normal mapping. sRGB and Display P3 are supported. P3 samples are adjusted after conversion to sRGB. The recording tool above uses sRGB. On Android and Android TV, use **Lights → Rose correction** on a discovered or verified lamp. Screen capture and the built-in player share that selection. Each installation stores its own preference. The Android table uses the representative single-white profile without desktop camera or tone files.

The correction requires a matching hardware address and a confirmed single white channel. It defaults off. Other lights, manual commands, timing, brightness, capture and smoothing keep their normal behavior.
