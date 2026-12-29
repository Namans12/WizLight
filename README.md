<p align="center">
  <img src="packaging/assets/wizlight_icon.png" width="88" alt="">
</p>

<h1 align="center">WizLight</h1>

<p align="center">Match WiZ lights to your screen, set a room colour or switch the lights with a clap.</p>

<p align="center">
  <a href="https://github.com/Namans12/WizLight/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Namans12/WizLight/actions/workflows/ci.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-7258ce"></a>
</p>

<p align="center">
  <a href="#downloads">Downloads</a> · <a href="#connect-your-lights">Setup</a> · <a href="docs/commands.md">Commands</a> · <a href="docs/device-preflight.md">Device tests</a>
</p>

WizLight samples the colours on your display and sends them directly to WiZ bulbs over local Wi-Fi. Use one colour for the room or assign the left and right sides of the picture to different lights. The Android app runs independently of the desktop app.

![WizLight desktop picture controls for frame rate, smoothing, colour and dark scenes](docs/images/screen-sync.png)

## Downloads

Find public builds and checksums on [GitHub Releases](https://github.com/Namans12/WizLight/releases). For a test build, sign in to GitHub, open a successful [Release workflow run](https://github.com/Namans12/WizLight/actions/workflows/release.yml) and extract the relevant artifact ZIP. The test artifacts expire after 14 days.

| Device | Package | Getting started |
| --- | --- | --- |
| Windows | `WizLight-<version>-Setup.exe` or `WizLight-<version>-portable.zip` | Run the installer or extract the entire portable ZIP and open `WizLight.exe`. |
| Mac with Apple Silicon | `WizLight-<version>-macOS-arm64.dmg` | Drag WizLight into Applications. Allow Screen Recording and restart the app. |
| Android phone or tablet | `WizLight-<version>.apk` | Open WizLight Sync, select your lights and approve screen sharing. |
| Android TV | Same Android APK | Open WizLight Sync from the TV launcher and navigate with the remote. |

Before installing a public release, compare its SHA-256 hash with `SHA256SUMS.txt`. Windows may show a publisher warning. The Mac app is ad hoc signed and has no Apple notarization. Check **Apple menu → About This Mac** for an Apple M-series chip.

## Connect your lights

1. Pair your bulbs in the WiZ app and enable **Local communication**. Connect the device running WizLight to the same network.
2. On desktop, open **Bulb setup → Discover bulbs**. On Android, choose **Find lights**. You can also enter an IP address. Wait for a reply and toggle the light to confirm which one you selected.
3. Pick a display or share your screen. Start with one light and full-screen colour, then select **Start sync**. Run one sender per light at a time.
4. For two lights, assign left and right regions. Play a scene with different colours on each side to check the assignments.

If discovery fails, check guest Wi-Fi isolation and local UDP traffic on ports `38899` and `38900`. Keep those ports private to your local network.

## Tune the experience

| Goal | What to try |
| --- | --- |
| Faster changes | Start at 24–28 FPS and 0.18 smoothing. Lower smoothing for quicker transitions. |
| Steadier movie lighting | Try Cinema and raise smoothing. Choose constant brightness if dark scenes dim the room too much. |
| More vivid colours | Start near 1.1× colour boost. Compare on a muted scene. The optional physical colour model depends on bulb calibration. |
| Manual control | Stop sync, then adjust brightness, white temperature, colours or presets. Desktop clap detection needs microphone access. |
| TV playback | Use the D-pad to adjust settings. For local files, try **USB video**. Select pauses or resumes, Left and Right seek, and Back exits. |

**Brightness** follows the picture by default. On desktop, choose **Screen Sync → Overview → Brightness Mode → Constant** to set a fixed level. On Android and TV, turn off **Follow scene brightness** and set **Fixed brightness (%)**. A fixed level keeps the dimming command steady. Different hues can still look brighter or darker.

**For darker shadows**, use Follow video and move **Dark Scene Floor** to 0 on desktop, or set **Minimum brightness** to 0 on Android and TV. Try 5 for a gentler change. At zero, gray scenes use dimmer white while colors keep their existing brightness curve. Fully bright colors and pure white still reach full brightness. The bulb still has a minimum dimming level. Settings from 10 to 60 keep their previous behavior.

**Balanced gray** uses your light's daylight setting. Choose **Gray and white (6500 K)** under **Color & capture** on desktop, or on the verified light in Android or TV. Use a light that supports 6500 K. With Follow video and the dark scene slider at 0, dark, medium and light gray (RGB values of 80, 166 and 220 per channel) request 14%, 39% and 71% dimming. Turn daylight off to use the regular color mapping without losing calibration or rose correction.

**Low-latency link** on desktop checks the bulb's state during sync. After a slow reply it can briefly keep two status requests in flight. This uses additional local Wi-Fi traffic. The bulb's reply confirms its reported state. Its visible transition can finish later.

**Black scenes** appears beside the brightness controls on desktop, Android and Android TV. In Follow mode, brief cuts under 0.4 seconds leave the light alone. Cinematic (default) fades the previous color and switches off at about 0.7 seconds of sustained black. Ambient fades to 10% and stays on. Hold last color preserves both color and brightness. Fixed brightness always holds. Normal dark colors still use the scene brightness curve.

**Local video** is optional during a running screen sync session. By default a completely black screen capture holds the lights because protected video can look identical to a black frame. For an unprotected local movie, start sync with a visible picture, then enable Local video for this session to apply the selected mode to pure black. Turn it off before opening a protected app. It resets when sync stops. The built-in Android and TV USB player uses the decoded picture directly and needs no switch. Missing frames and overlay-only captures remain guarded. Visible menus can still affect the lights.

## Run from source

From the repository root, create a Python 3.10 environment and activate it for your platform.

| Platform | Create | Activate |
| --- | --- | --- |
| Windows PowerShell | `py -3.10 -m venv .venv` | `.\.venv\Scripts\Activate.ps1` |
| macOS Terminal | `brew install uv` then `uv venv --managed-python --python 3.10 --seed .venv` | `source .venv/bin/activate` |

```sh
python -m pip install -r requirements.txt
python -m pip install -e . --no-deps
python -m src.gui
```

The desktop app stores settings in `~/.wizlight/config.json`. Back up this file before testing an upgrade. For command-line control, try `wizlight discover`, `wizlight brightness 80` or `wizlight preset warm`.

<details>
<summary>Try the separate Qt interface</summary>

The Windows installer, portable ZIP and Apple Silicon DMG use the original interface. To test the redesigned controls with a separate settings file, close the desktop app and run the following in the same environment.

```sh
python -m pip install PySide6==6.9.1
python -m src.gui.qt_preview --test-profile
```

![Qt interface with lighting zones and picture settings](docs/images/qt-screen-sync.png)

</details>

## Guides and development

- [Desktop and CLI reference](docs/commands.md) · [Android and TV](wizlight-android/README.md) · [Mac packaging](packaging/macos_README.md)
- [Control audit](docs/control-audit.md) · [Latency and accuracy](docs/latency-and-accuracy-testing.md) · [Bulb calibration](docs/hardware-color-accuracy.md)
- [Device checklist](docs/device-preflight.md) · [Production validation](docs/production-validation.md) · [Release process](docs/releasing.md)

For development, install `requirements-dev.txt`, then run `python -m ruff check src tests scripts packaging` and `python -m pytest`. From `wizlight-android`, run `flutter pub get`, `flutter analyze` and `flutter test`.

## License

[MIT](LICENSE) © 2026 Naman Shrimal. Font licenses are included in [site/fonts](site/fonts). WizLight is an independent project and is unaffiliated with Signify or Philips WiZ.
