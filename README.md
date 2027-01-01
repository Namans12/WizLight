# WizLight

[![CI](https://github.com/Namans12/WizLight/actions/workflows/ci.yml/badge.svg)](https://github.com/Namans12/WizLight/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/github/license/Namans12/WizLight)](LICENSE)

WizLight matches Philips WiZ bulbs to your screen. It also sets colors and brightness, and can switch the lights with a clap. It runs on Windows, Apple Silicon Macs, Android phones and tablets, and Android TV, and talks to the bulbs directly over your local network.

Website: [wizlight.vercel.app](https://wizlight.vercel.app)

## Download

**There is no stable public release yet.** For now, [run WizLight from source](#run-from-source). Stable builds and their `SHA256SUMS.txt` will appear on the [Releases page](https://github.com/Namans12/WizLight/releases).

| Platform | Release file | Status |
| --- | --- | --- |
| Windows | `WizLight-<version>-Setup.exe` or `WizLight-<version>-portable.zip` | Main desktop platform. |
| macOS, Apple Silicon only | `WizLight-<version>-macOS-arm64.dmg` | CI builds the DMG and starts the app from source on Apple Silicon. Screen sync on a physical Mac still needs testing. |
| Android phone, tablet and TV | `WizLight-<version>.apk` | One APK for all three. Android 7.0 or later. Sign-off on a physical TV is pending. |

### Test builds

Successful [Release workflow runs](https://github.com/Namans12/WizLight/actions/workflows/release.yml) attach **test builds**, not releases. You need to be signed in to GitHub to download them, and they expire after 14 days.

### First launch

The builds have no paid certificate, so each system shows a warning:

- **Windows:** SmartScreen says "Windows protected your PC". Click **More info**, then **Run anyway**.
- **macOS:** the first launch is blocked. Open **System Settings > Privacy & Security** and click **Open Anyway**. Allow **Screen Recording** for screen sync and **Microphone** only for clap detection, then restart the app.
- **Android:** allow **Install unknown apps** for your browser or file manager when prompted.

## Connect your lights

1. Set up the bulbs in the WiZ app and turn on **Local communication**.
2. Put the device running WizLight on the same network as the bulbs.
3. Find the bulbs. On desktop, open **Your bulbs** and click **Discover Bulbs**. On Android, use **Find lights** or **Add by IP**.
4. Start with one light and the whole screen, then start screen sync.

If discovery fails, check for guest Wi-Fi or access point isolation, and allow UDP ports `38899` and `38900` on your local network. Never expose those ports to the internet.

## What it does

- **Screen sync:** follows films, YouTube and games. Use one color for the room, or give the left and right of the picture to different lights.
- **Everyday control:** power, brightness, color, white temperature and presets, plus a desktop tray menu and dashboard.
- **Clap detection (desktop):** adapts to room noise and listens for a single or double clap.
- **Android and TV:** works without a computer. It captures the screen, or plays a USB video and follows that.
- **Command line:** the `wizlight` command controls bulbs from scripts.

Good starting points for desktop screen sync:

| Setting | Try |
| --- | --- |
| Responsiveness | 24–28 FPS |
| Smoothness | 0.12–0.25. Lower reacts faster. |
| Color Punch | 1.10–1.25x |
| Dark Scene Floor | 10–25 |

### Good to know

- Protected video usually appears black to screen capture, and external HDMI inputs can't be captured on a TV.
- **Low-latency link** keeps each bulb's Wi-Fi awake during sync. On one measured bulb, updates were confirmed in about 18 ms instead of about 117 ms. It sends roughly 110 small packets per second per bulb. You can turn it off.
- The **Physical (experimental)** color model is optional. Its assumptions haven't been checked with a colorimeter.

## Run from source

You need Python 3.10 to 3.13. Release builds use 3.10.

```sh
git clone https://github.com/Namans12/WizLight.git
cd WizLight
```

Windows PowerShell:

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

macOS Terminal, using [uv](https://docs.astral.sh/uv/) because Homebrew's `python3` lacks the Tk support the app needs:

```sh
brew install uv
uv venv --managed-python --python 3.10 --seed .venv
source .venv/bin/activate
```

Then, on either system:

```sh
python -m pip install -r requirements.txt
python -m pip install -e . --no-deps
python -m src.gui
```

To build the Android app, see the [Android guide](wizlight-android/README.md). Desktop settings are saved in `~/.wizlight/config.json`.

## Documentation

- **Using it:** [commands](docs/commands.md), [Android and TV](wizlight-android/README.md), [control audit](docs/control-audit.md)
- **Color and latency:** [testing](docs/latency-and-accuracy-testing.md), [hardware color accuracy](docs/hardware-color-accuracy.md), [display matrix](docs/device-display-matrix.md)
- **Building and releasing:** [file structure](docs/file-structure.md), [Mac build](packaging/macos_README.md), [Apple platform notes](docs/apple-platform-notes.md), [validation checklist](docs/production-validation.md), [releasing](docs/releasing.md)

Before opening a pull request, install `requirements-dev.txt`, then run:

```sh
python -m ruff check src tests scripts packaging
python -m pytest
```

For Android changes, also run `flutter analyze` and `flutter test` in `wizlight-android`.

## License

[MIT](LICENSE). The website's fonts have their own licenses in [site/fonts](site/fonts). WizLight is not affiliated with Signify or Philips WiZ.
