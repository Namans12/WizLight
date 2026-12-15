# Test WizLight on your four devices

Open [device-checklist.html](device-checklist.html) in a browser. Use one copy to record all four devices, with a model and OS on each tab. Export results before changing browsers or moving the file.

Start with the **48-second SDR clip on Windows**, using one bulb and only one sender. Repeat with the other desktop app. Then do phone, TV, Mac and finally release checks. Keep your usual working build available.

## Setup

- Quit WizLight on every other device, including tray copies and Android background sync. Put the light and the test device on the same LAN. Enable local communication in the WiZ app.
- For an isolated Qt first run on Windows open `windows/WizLight-Qt/Start test profile.cmd` from the handoff folder or `WizLight-Qt/Start test profile.cmd` after extracting the Qt ZIP. This launches the executable with `--test-profile`, which reads and writes `~/.wizlight/qt-test.json`. Use that same launcher each time to keep the test settings. On a Mac use the command below.
- Opening the Qt executable directly and opening the standard desktop app share the normal settings. Before opening either, close both and copy the existing `.wizlight/config.json` from your home folder to a safe location. If there is no file, skip the backup. The next save can migrate old single-color Auto tuning. To revert, close both copies and restore the backup.
- Extract each Windows ZIP completely. Run `WizLight/WizLight.exe` for the standard interface or `WizLight-Qt/WizLight-Qt.exe` for Qt. Close one before starting the other. Android uses the separately installed **WizLight Preview** APK on phone and TV. It starts with its own settings. Keep the regular Android app stopped.
- First run should lead to light setup. Try an unused address on your own LAN. It must fail without saving a new verified light. Add the real bulb by IP and also check discovery. Verify there is no duplicate. Confirm the intended physical lamp responds. Choose one display, Whole screen / Single, Auto source and motion, Follow brightness, default boost and smoothing. Use the heuristic model on desktop. Disable HDR-aware capture for this first check.

## Clip reference

Play `WizLight-SDR.mp4` full-screen with player controls hidden. The second file, `WizLight-PQ.mp4`, uses the same scenes converted to 10-bit HEVC BT.2020 PQ. Both are 1280 × 720 at 24 FPS. The PQ clip tests format handling and fallback. It has no mastering metadata and cannot certify HDR accuracy.

| Time | Screen | Check |
| --- | --- | --- |
| 0–9 s | Red, green, blue for 3 s each | Correct order, no wrong hue between cuts. Record delay at 3 and 6 s. |
| 9–12 s | Muted warm patch | Compare boost 1.0 and 1.7 here. Fully saturated scenes may barely change. |
| 12–20 s | Red left, blue right, then swap at 16 s | With two lamps assigned Left and Right in Regions, each must follow its own side. Single mode may blend or prefer one side. |
| 20–28 s | Fade down to dim amber at 24 s and back up | Compare Follow and fixed brightness, then floor 10 versus 60 with Follow on. |
| 28–32 s | Green picture with black bars | Look for stable hue. Compare Ignore black bars on and off. A large change is optional. |
| 32–37 s | Black, then a tiny blue bar from 34 s | During screen capture, expect hold and no new blue command. Last color can remain on. WizLight USB has different black-frame handling. |
| 37–40 s | Genuine full-screen sky blue | Sync should resume after usable frames. Blue itself must remain valid. |
| 40–48 s | Moving color boundary | Compare smoothing 0.10 with 0.55 and Cinema with Action. Check for oscillation and lag. |

## Device passes

1. **Windows.** Use the same lamp, screen and settings in both apps. Play the SDR clip twice per app, reverse the order on the second run. Test 12 and 28 FPS, first with adaptive off and then on. Change only one setting per replay. In Qt, adjust brightness, boost and smoothing during capture. The frame count should keep advancing. Change FPS and allow a short restart. Verify Stop cancels a pending restart. Confirm changes survive reopening. Check Diagnostics for the actual backend, target, updates and errors. Try GPU on and off. Test a second monitor and unplug/reselect after stopping. Try white, color and power with sync stopped. In both apps test presets, tray restore, JSON export, microphone refusal, clap and double clap if used.
2. **Phone.** Decline sharing once. The app must leave Start usable. Allow sharing and play SDR in an ordinary local player. Change a live setting, check the applied value or restart prompt, rotate, leave and return, then stop via notification. Verify no further changes. Repeat with HDR-aware capture enabled after restarting and play PQ. Record capture buffer, HDR active, fallback reason, source and manual tone mapping. A documented SDR fallback is valid. A checked switch alone proves nothing. Compare manual Rec.2020 with the curve off/on only as a control check, then restore Auto.
3. **Android TV remote.** Start from cold launch. With two lamps, navigate setup, inclusion checkboxes, areas, profiles, sliders, diagnostics and Start/Stop using only the remote. Hold Down for two seconds, reverse immediately and repeat five times. Use Left/Right on a slider, then Up/Down to leave. Open/cancel a menu, switch away, return and stop. Fail if focus vanishes, gets trapped, activates the wrong lamp or a second press is needed after a busy action.
4. **Sony USB.** Copy both files to USB. First run WizLight Screen Sync and play SDR through Sony's built-in player. Hide controls for the full clip. Return to WizLight before stopping and photograph Diagnostics. Repeat in a fresh session for PQ. Then stop screen sync and use WizLight's own USB player with the same files. Test pause, seek, held seek and Back. Repeat with a known affected original file. Record TV model, firmware, app and player version, file type, buffer/backend, rejected frames, longest hold, longest gap and send errors. Continued frames with many blanks suggest a picture unavailable to projection. A long gap suggests the frame stream stopped. Good changing target colors with a stuck lamp point toward mapping or delivery. These are clues. They do not establish a Sony firmware change.
5. **Protected apps.** On each platform test menus and playback separately in Netflix or Hotstar. Start with a non-blue lamp. Record whether the lamp changes, whether the app reports a hold and whether queued updates advance. On TV record the result even if unaffected. Do not share protected footage. Return to SDR to verify recovery. If a visible menu still drives blue, record that as an unresolved case. Stop sync to guarantee no further activity from that session.
6. **macOS.** Install the Mac preview below. Deny then allow Screen Recording for the launching app and relaunch. Repeat the desktop comparison on built-in and external displays, including Auto versus manual sRGB. Try sleep and wake, manual controls, tray restore and optional microphone access. Record the Mac model, Apple chip, macOS version and display.

## Mac preview from GitHub Actions

1. Sign in to GitHub and open the latest successful [Qt Mac preview run](https://github.com/Namans12/WizLight/actions?query=branch%3Acodex%2Fqt-mac-preview). Download `WizLight-Qt-macOS-arm64` for Apple Silicon.
2. Extract the ZIP. In Terminal type `cd `, drag the extracted folder into Terminal and press Return. Run `shasum -a 256 -c WizLight-Qt-*.dmg.sha256`. Expect OK. Stop if the checksum fails.
3. Open the DMG, drag WizLight-Qt into Applications and eject the image. This is an ad hoc signed preview without Apple notarization. If blocked, review the app-specific prompt in Privacy & Security. Keep system-wide protections enabled.
4. Quit other copies. For separate settings, run `open /Applications/WizLight-Qt.app --args --test-profile` from Terminal. Check the title says Qt test profile. Allow local network access and screen recording for sync. Quit and repeat the command after permission changes. The microphone is only needed for clap tests.
5. Bring another window forward, switch back to WizLight and restore it from the menu bar. Confirm clicks still respond. Record any hang on first launch or refocus and note the chip and OS version.

## Optional build from a Mac source checkout

For source testing, use the repository at the same commit as the Action and open Terminal in that folder. Use Python 3.10 with Tk available. These commands create an isolated environment and open the Qt test profile.

```sh
python3.10 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt PySide6==6.9.1
.venv/bin/python -m src.gui.qt_preview --test-profile
```

Quit Qt before running `.venv/bin/python -m src.gui` for the standard interface. For the packaged Mac test run the following commands on that Mac. They produce a local, unsigned preview and run an offline startup check. Open the resulting app to test real permissions. The packaged app normally uses the standard settings file.

```sh
.venv/bin/python -m pip install pyinstaller==6.13.0
WIZ_QT_PREVIEW=1 .venv/bin/python -m PyInstaller packaging/WizLight.macos.spec
dist/WizLight-Qt.app/Contents/MacOS/WizLight-Qt --smoke-test
open dist/WizLight-Qt.app --args --test-profile
```

## Qt-specific checks

- Use Light controls to choose Selected lights or All verified lights. This group also controls clap and tray actions. Drag brightness and white temperature continuously. Check that lights follow during the drag, the last value wins and the UI stays usable. Try the custom picker and every preset. Review offline asks before removal. Cancel and verify no light disappears.
- Start listening only when ready to grant microphone access. Try single and double clap, threshold, cooldown and the double-clap window. If a clap is recognized during sync, capture should stop before the group toggles. Check the mic indicator and stop listening.
- During active sync try changing regions, monitor and FPS. These structural changes restart after about 800 ms of inactivity plus connection time. Brightness, boost, smoothing, motion profile and dark floor apply on the next usable frame. Try Cancel start while it is checking bulbs. Switch one lamp off in Light setup while both sync. The other should continue, and the excluded lamp should stay off. Re-enable it explicitly.
- Use Minimize to tray and restore through the native menu. Test tray power, presets, brightness, white temperature, display, clap, sync and Quit. The menu depends on the system tray being available. Closing the main window exits the app.
- Unplug a selected lamp and allow a minute for loss detection. Restore power. The app checks active sessions every 30 seconds and also checks early after link silence. Test Stop during recovery. A stopped session must stay stopped. To test a changed address, use a known lamp after a normal router reassignment. Verify its name and region move with it.
- From Diagnostics export JSON during active sync. Check runtimeStats for target and output colors, counters, link health and mapping flags. Remove IP addresses, MACs, names and personal paths before sharing.

## Release decision and what to send back

- Record a clip of **the local SDR test and the reflected lamp together** at 60 or 120 FPS if possible. Lock exposure and white balance. Count camera frames from the on-screen change to first lamp change. Multiply by 1000 and divide by recording FPS for milliseconds. Compare the same ten transitions on each app. This is a relative latency check. For calibrated measurements see [hardware testing](hardware-color-accuracy.md).
- Run 20 minutes of ordinary playback, interrupt Wi-Fi briefly, restore it, then stop and start ten times. Check a missing bulb and two lamps. No crash, persistent wrong light, unexplained flicker, continuing changes after Stop or silent send failures should pass. Record whether automatic recovery worked or required Check again. Compare against the current working build before promoting it.
- For each failure send device/OS, app and player version, clip and second, settings, expected versus actual, reproducibility and a diagnostics screenshot or desktop export. Redact names, IPs, MACs and personal paths. Click Export results in the checklist to save `WizLight-results.json`.
- Hold publication until the device passes, installed upgrade and rollback, platform signing, the Apple Silicon app and the production APK are verified. The preview APK cannot test an in-place production upgrade. No publishing is part of these steps.
