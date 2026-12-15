# WizLight pre-release audit · 13 December 2026

**Continue device testing and keep Qt optional.** The remaining standard desktop controls have been ported to the Qt preview. No physical color, latency, Wi-Fi reliability, Mac bundle or TV remote result was obtained during this audit. The [device checklist](device-preflight.md) covers those checks.

The final Windows run passed 481 Python tests. One optical hardware test was skipped. Flutter analysis and 62 tests passed, plus 89 native Android unit tests. The preview APK verified with both launcher types. Both portable Windows builds passed startup and navigation checks. Local checks used the working tree on top of `47c899b`. No builds were published.

## How much confidence to put in Qt

The two launch paths produced identical encoded WiZ commands in eight replay cases. The test covers all combinations of single / two zones, follow / fixed brightness and heuristic / physical mixing. Each run uses two simulated bulbs and 11 input frames, including unequal zone brightness, a dark scene, an overlay, a brief blue frame during a hold and recovery. It also compares sender options, capture settings and queue invalidation.

[The replay](../tests/test_desktop_sync_parity.py) exercises both launcher callbacks, the actual optimized sync loop, profile queries with synthetic replies, color mapping, brightness routing and packet encoding. It substitutes known pixels and timing for OS capture and records commands before socket I/O. Separate loopback tests exercise the sender. Qt and Tk also have separate tests for editing and saving settings. Android uses a Kotlin engine shared by phone and TV. Desktop packet equality does not establish Android equivalence.

[Earlier Windows measurements](gui-review.md) gave medians of 6.23–7.08 ms for Qt page switches and 46.41–56.36 ms for the standard interface. Those runs excluded capture, Wi-Fi, lamp response and the physical display. They used earlier layouts. They do not establish lower light latency.

## What actually works

“Implemented” means there is an active path from the control to the operation. Device-dependent behavior still requires the checks below. The USB column refers to WizLight's own player. Sony's player uses Android screen capture.

| Feature | Windows and macOS | Android phone and TV screen capture | WizLight USB playback |
| --- | --- | --- | --- |
| Discovery, add by IP, select lights | Both UIs check replies. A stored identity is checked when available. Qt monitors active sessions and checks a changed address against the saved identity. | Manual entry requires a valid WiZ identity reply. Check which physical lamp responds by syncing one selected lamp at a time. | Uses the saved selection. |
| Manual power, brightness, color, white | Implemented. Qt provides Selected lights and All verified lights for manual actions. Both have ten presets and individual power. Qt excludes a light before turning it off during sync. | Per-lamp Turn off and inclusion controls are present. The Android app lacks the desktop manual RGB, white and brightness panel. | Stop playback to check manual control. |
| Monitor and capture backend | Windows can request DXCam, with MSS fallback. macOS uses MSS. A GPU preference on a Mac cannot enable DXCam. Monitor Manager edits the same selection. | System screen sharing requires consent. Hidden, unavailable and blank frames can hold output. | Uses a 64 × 64 video sample. PixelCopy runs on a worker. After repeated failures the compatibility path reads a TextureView on the UI thread. |
| Whole picture and Regions | Implemented. Two distinct assigned areas on reachable lights are necessary for zones. Otherwise sync uses the whole picture. | Single and regions are implemented. Check effective mode after a missing light or assignment change. | Single only. Regions, letterbox removal, the capture grid setting and HDR-aware capture have no effect here. |
| Target FPS and adaptive FPS | Fixed and adaptive targets reach the capture loop. Adaptive reduces the target with low motion. The local sender is separately paced up to 28 Hz. | The slider caps a motion-dependent target up to 30 FPS. Separate adaptive and prediction flags exist in settings. | Playback sampling follows engine cadence. Paused seeks sample at a lower rate. These controls do not change the movie's frame rate. |
| Smoothing, prediction, motion presets | Implemented. Higher smoothing slows gradual changes. Action shortens the transition, Cinema lengthens it. Abrupt cuts can bypass smoothing. Prediction adjusts the color trajectory. | Same behaviors in Kotlin, with separate implementation and settings. | Uses the same Kotlin processing. |
| Color boost, brightness and floor | Boost is scene-dependent. Follow varies dimming. Fixed uses the chosen level. Floor 10–60 influences dim scenes in Follow. It is an internal scale, not a percentage. | Boost is attenuated for neutral or saturated content. With Follow disabled the requested level is full. | Same processing. The player can treat sustained black as real video black. |
| Ignore black bars | Crops detected bars before ordinary analysis. May have little effect if bars already contribute few samples. | Screen sampling supports cropping. | Unsupported. |
| Source gamut | Auto uses sRGB for Windows capture. Mac queries the selected display, with main-display fallback for combined capture or an unavailable index. Manual sRGB, P3 and Rec.2020 affect color conversion. | Auto assumes sRGB for ordinary samples. Display detection also informs device tuning. Manual gamut conversion is available. | Applies to sampled 8-bit pixels. The file's original gamut may already have been converted by the player. |
| HDR tone mapping | **Inactive legacy config field.** Neither desktop capture path decodes PQ. Rec.2020 selects a gamut only. | The manual curve runs with an explicitly selected source. Auto bypasses it. Converted FP16 samples bypass a second curve. | Manual curve on sampled color only. |
| HDR-aware capture | **Unavailable.** An HDR desktop can still supply ordinary 8-bit pixels. | Conditional. Android 14+, capability check with a Bravia exception, usable FP16 data and BT.2020 PQ metadata are required. Restart after changing the request. Check the active buffer or fallback reason. | **Unavailable.** Playing an HDR file alone cannot activate this capture path. |
| Mapping, orange trim and calibration | Heuristic and experimental physical models are implemented. Orange trim only acts with Physical. Local calibration and tone tables can be loaded for the lamp. Calibration requires separate tools. | Hardware probing and fallback mapping are implemented independently. No desktop calibration import or matching model selector. | Same Kotlin mapper. |
| Low-latency link | Optional read-only polling and reported-state checks increase network traffic. Turning it off retains normal sends. Replies are evidence of device state, never an optical measurement. | Native UDP path with its own counters. No desktop keep-awake toggle. | Same native sender. |
| Diagnostics and recovery | Both show runtime information. Both have JSON export, lamp recovery, tray, clap detection, display selection and presets. Qt applies brightness, boost, smoothing, motion and prediction on a usable frame. Structural changes use a delayed restart. A recognized clap stops sync before toggling the selected manual group. | Diagnostics distinguish target FPS, queued updates, datagrams, errors, fallback and hold history. Stop controls and reconnection require device checks. | Look for PixelCopy or TextureView and sampling time. |
| Saved advanced options | Algorithm selection, sample size, edge weighting and minimum color change are engine inputs. Some depend on algorithm or content. No dedicated editor for every stored key. | Native settings include sampling, algorithms, threshold and prediction. The visible form exposes a subset. | Sampling uses the fixed grid. Processing controls still apply. |

## Defects addressed in this pass

- Single-color Auto previously raised a low FPS cap and limited smoothing and boost silently. Unmarked older settings adopt the former effective Auto tuning on load. The next save records the migration. Future edits are honored. Keep a backup if you need the old requested values. A new maximum also lowers an incompatible minimum. Fixed capture uses the fixed target for GPU and CPU.
- Both desktop interfaces now use the same mapping preparation. A change of display profile or mixing model clears stale mappings for unselected lamps too. Standard saves preserve algorithm and letterbox choices. Settings saved during startup trigger a restart. The floor range matches the effective limits.
- Setup errors and local send failures are more visible. Queue counts can exceed socket writes because the sender drops obsolete updates. A successful write cannot prove a bulb changed. Missing profile metadata can still result in generic mapping.
- Android now distinguishes manual tone mapping from FP16 conversion. Inapplicable USB, converted HDR and brightness controls are disabled. Rejected live edits are reported. A static screen can be refreshed after a setting change.
- Mac Auto previously inspected only the main display, including while capturing a secondary display. The selected index is now matched to the Core Graphics list in MSS order. Simulated display tests cover this selection. Real external displays and OS permissions remain unverified.

## Measured control effects

The [control script](../scripts/measure_control_effects.py) now builds the runtime configuration from desktop settings. These are deterministic synthetic engine values before physical calibration. Larger RGB numbers do not establish better accuracy.

| Input change | Observed effect |
| --- | --- |
| 12 → 28 FPS at high simulated motion | Target changed from 12 to 28 |
| Smoothing 0.08 → 0.55 | First interpolated RGB step from black changed from (219,112,35) to (40,15,2) |
| Boost 1.0 → 1.7 on a muted warm patch | RGB changed from (255,150,75) to (255,131,43) |
| Dark floor 10 → 60 | Dimming changed from 65 to 95 on the same dim patch |

## Remaining publication risks

1. **Protected playback and menus.** The guard detects blank or sparse pictures, including small overlays. It cannot identify a visible app menu, a full-screen blue placeholder or every protected surface. Genuine dark scenes can hold. The last hue can remain visible and status polling can continue. Use Stop if you need silence from all sync activity. A blanket promise of zero commands in every protected app would be inaccurate.
2. **Sony USB.** Capture can lose video while the UI remains visible. Check the same file in both players and record frame age, holds and errors before deciding where the failure occurs. The old behavior on this specific TV has not been reproduced.
3. **Operational failures.** A lost permission, different monitor order, generic lamp profile, Wi-Fi drop, delayed USB readback or a firmware fade can change behavior despite passing replays. Repeat on-device tests under load.
4. **Distribution.** Keep Qt as a separate preview until device behavior, accessibility and packaging are reviewed. The test APK has a separate package and test signature. Test the production-signed upgrade independently. The Apple Silicon preview still needs a physical test with screen capture and real lights. Tk teardown occasionally prints delayed callback warnings in the automated suite.
