# WizLight interface review

Reviewed 12 December 2026 against master at `47c899b`, including the macOS tray, dashboard and timing changes in PRs #8 and #9.

## Current verification, 13 December 2026

481 desktop tests, 62 Flutter tests and 89 Android native tests passed. See the [control audit](control-audit.md) and [device checklist](device-preflight.md). Ruff, Flutter analysis and Git whitespace checks passed. The real-bulb camera test was skipped. The Tk test suite still printed delayed callback warnings during window teardown. Both frozen Windows apps completed an isolated first-run navigation check. The standard app also restored from its tray callback. The new Qt ZIP includes a separate test-profile launcher. The standard ZIP is unchanged. The Android preview passed APK signature verification and had phone and TV launcher entries. The latest APK has not been exercised on a physical device. No release was published.

## Most important findings

| Priority | Finding | Change and remaining work |
| --- | --- | --- |
| High | On TV, two adjacent lamp checkboxes could occupy exactly the same screen position on successive presses. The page and individual controls both tried to center focus. | The page now handles scrolling once, keeps visible controls still, labels multiple lamps by name and skips the animation during held arrows. Verify rapid reversals on the physical remote. |
| High | A command that temporarily disabled a focused button could leave the remote without a useful focus target. | Start and lamp controls keep focus during asynchronous operations. The action handlers reject duplicate requests. The TV now starts with discovery and manual IP entry when empty. |
| High | Live status updates rebuilt the whole Flutter form about every 350 ms, including controls that were not changing. | The status summary and open diagnostics listen for updates separately. A widget test confirms slider widgets stay intact during ten successive updates and Down presses. |
| High | Desktop opened on screen sync with no bulbs, and a saved bulb could look powered off before it had replied. | Setup opens first on an empty configuration. Checks run concurrently. Each bulb becomes usable after it replies, with an identity check for saved MAC addresses. Continue requires a connected, selected light. A mismatch and a timeout still share the same failure message. |
| High | Desktop page switches spend most of their time painting already-built widgets. The previous long settings page also buried common actions. | Five sections reuse their controls. Start/Stop and tabs stay in place. Idle preparation lays out inactive pages behind the visible one, including the first transition out of setup. See measurements below. |
| Medium | The dashboard suggested an individual light was selected but opened controls that operated on every light. | Removed the misleading shortcut. Individual power stays on the bulb card. The Light controls page says it affects all lights. |
| Medium | A scheduled desktop sync restart could fire during a second slider drag. Closing during the save delay could lose the last change. | New edits cancel the old restart. Pending changes are saved on exit. Most desktop edits still restart the engine. |
| Medium | USB playback read pixels on the input thread, copied a 64 × 64 integer array per sample, sampled while hidden, and resumed a manually paused movie. | The worker reads pixels into a reusable grid. Hidden playback stops sampling. Paused playback samples at 4 Hz for seeks. Held seeks are limited to four per second. The player reports measured sample time and count. The primary path now uses worker-thread PixelCopy. Only the compatibility path still reads a TextureView on the input thread. |

## Windows Qt preview

On 13 December the same four-page sequence was run with a temporary empty configuration. Each run included 60 page changes, button callbacks and GUI event processing. The Qt preview constructs its pages once. The Tk run uses its idle preparation step. These are different interfaces with different numbers of controls. The benchmark excludes network activity, capture, lamp response, initial page construction, and the delay until the monitor presents a frame.

| Run order | Median | 95th percentile | Maximum |
| --- | ---: | ---: | ---: |
| Qt 1 | 7.08 ms | 9.86 ms | 10.31 ms |
| Tk 1 | 56.36 ms | 85.03 ms | 90.84 ms |
| Tk 2 | 46.41 ms | 71.81 ms | 88.80 ms |
| Qt 2 | 6.23 ms | 8.45 ms | 10.71 ms |

Install PySide6 6.9.1 alongside the existing dependencies and run `python -m src.gui.qt_preview`. Reproduce the comparison with `python scripts/benchmark_desktop_navigation.py --prebuild` and add `--qt` for the preview. For the Windows preview build, set `WIZ_QT_PREVIEW=1` in the build process and run PyInstaller on `packaging/WizLight.spec`. Leave the variable unset for normal builds.

Qt now includes live settings, native tray actions, single and double clap, all ten presets, per-lamp controls, offline review, background recovery, display management, a sync guide and JSON export. The normal launch shares settings with the standard app. Use `python -m src.gui.qt_preview --test-profile` or the Windows test launcher for separate test settings. Run one copy at a time. The timing table above predates this migration. See the [four-device checklist](device-checklist.html) for the remaining physical checks.

## Capture and color stability

The old projection loop could replay a cached frame indefinitely. A mostly black capture with a small colored logo could enter extraction, where faint color gets amplified. Both paths can affect the light without useful video. Neither establishes which pixels Netflix, Hotstar or Sony supplied.

Screen capture now holds the previous lamp state on blanks and sparse overlays, cancels queued color retries and resets smoothing history. Android also checks shared-window visibility and stops replaying after 900 ms. Two usable samples are required after a blank. A static pause alone can resume on the next image. The USB decoder has a separate path.

The guard treats a pixel as lit if any channel exceeds 6 out of 255. It rejects a sample with at most 8% lit pixels, or at most 35% lit pixels with a nearly empty middle. This intentionally holds on some real dark scenes, including a fade to complete black. A visible menu, a large graphic or solid blue can still look like legitimate content. Stop sync to guarantee no color changes while using those apps. Optional desktop keep-awake status queries are separate from color commands.

A test sends the Android engine a red picture, 120 alternating empty frames, overlay frames and isolated blue pulses, then two green pictures. Only the red and green batches are accepted. Desktop tests cover the same sequence, pending UDP bursts, and confirmation retries. Real blue and letterboxed pictures are tested separately. No changes were made to the main color coefficients or default model. A previous local camera comparison favored the physical model on that particular setup. A repeat on the intended screen and lamps is needed for a color or optical latency claim.

## Sony USB playback

1. Start a fresh Screen Sync session. Play a short, unprotected SDR file with strong color changes for 30 seconds in Sony's player. Hide the transport controls. Return to WizLight while sync is running and record Diagnostics. Repeat with the same file using **USB video** in WizLight.
2. A long gap between frames suggests Android stopped delivering new images or the captured image stayed static. A refresh-rate change can happen without a size change. After a physical display mode change, WizLight now requests one update if the stream stalls.
3. Many skipped blank frames or a long hold with short gaps suggest that Android supplied empty images or player controls. Compare with a second ordinary SDR file. A black capture alone cannot identify a hardware overlay or DRM.
4. If new images and lamp updates continue, compare output color and send errors. If SDR works and an HDR file fails, check the capture buffer and HDR fallback reason. A growing packet count alone cannot confirm delivery.
5. If only the built-in player fails, use **USB video** or open the file with WizLight. Its normal path copies the decoded image on a worker with one outstanding request. Six consecutive errors switch to the previous TextureView path, which can cost UI time. This change cannot expose video omitted from another app's screen capture.

## Release status

The Qt and Android packages are local previews. The Android package uses a separate identifier and debug key. The regular desktop remains the release default. The build workflows now check desktop startup, page switching, tray restore and shutdown, plus the Android package ID and launcher entries. Windows checks were run locally. GitHub Actions verified packaged startup on Apple Silicon. Test macOS permissions, AppKit tray interaction, shutdown, multiple displays and frame pacing on hardware. A physical TV, lamps and an optical measurement are still outstanding.

## Device acceptance checks

- From a fresh TV install, reach Find lights and Add by IP. After saving, focus should land on Start. Press Up twice to reach the header when screen capture and USB options are enabled.
- With two bulbs, hold Down, reverse direction, move horizontally to the power icon and return. Open a region menu, close it with Back and keep moving. Change a slider at each limit. Back from the main form should return to Start.
- During screen capture, open and close diagnostics and change settings. Check for lost focus, extra permission prompts or missed button presses. Compare protected content with an ordinary local file.
- In USB playback, test pause, resume, repeated seek, background and return, then Back. Check for skipped video or stale lamp color. Confirm a manual pause survives backgrounding.
- On both desktops, start with no bulbs, a reachable bulb, an unreachable bulb and a changed address. Try a small window, high display scaling, tray restore and stopping sync during startup. Check that editing and immediately closing preserves the last value.

## Earlier Tk-only baseline

The first review passed 434 Python tests. One bulb and camera test was skipped because no hardware session was enabled. Flutter passed 58 tests, Android native passed 83, and Ruff and Flutter analysis passed. Tk printed callbacks left over from test window destruction. The packaged Windows app opened, responded and exited with code zero using an isolated profile. Every file in the portable ZIP matched the tested directory.

The local Android preview uses a separate application ID, `com.wizlight.app.preview`, and the Android debug signing key with release-mode Flutter code. Its signature and phone and TV launcher entries were checked. It installed and launched on an Android 15 Pixel emulator. A landscape navigation run was interrupted by a Pixel Launcher error, and the emulator disconnected on retry. The remote results in this review come from Flutter widget tests. No physical TV, tablet, WiZ bulb, camera or Mac was used.

### Earlier Windows navigation

Each row shows 60 synthetic page changes including Tk event processing. The runs alternated the final interface and master in the order shown, with the emulator shut down. Both copies used the same benchmark script and an empty temporary configuration. The test excludes capture, network traffic, lamps and the time spent preparing pages.

| Build | Median | 95th percentile | Maximum |
| --- | ---: | ---: | ---: |
| Preview, run 1 | 63.28 ms | 101.97 ms | 143.92 ms |
| Master, run 1 | 61.68 ms | 93.00 ms | 146.02 ms |
| Master, run 2 | 62.09 ms | 93.11 ms | 148.86 ms |
| Preview, run 2 | 56.00 ms | 77.55 ms | 93.89 ms |

Run `py -3.10 scripts/benchmark_desktop_navigation.py --prebuild` to repeat. Omit `--prebuild` to include the first visit to unprepared pages. Before the last setup layout change, one test reached 903 ms, and two repeat runs peaked at 302 and 287 ms. The first visit to Screen sync still had to lay out the page. That work now happens during idle preparation. The final comparison does not establish a consistent improvement in typical switching speed. The next useful measurement is the time from a real click to a fully painted window during active sync.

### Local previews

- The normal Windows executables share the installed desktop configuration. The Qt test launcher has a separate settings file. Close other copies before starting it. An existing configuration opens Screen sync. Bulb setup remains available in the sidebar.
- The Android preview installs alongside the existing app and starts with its own empty settings. Avoid running both sync sessions together. The TV launcher may show the same banner art for both copies.
- No builds were published. The macOS bundle still needs a Mac build and device check.
