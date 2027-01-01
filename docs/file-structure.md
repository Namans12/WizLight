# File Structure

## Root

```text
.
├── src/                         # Desktop Python app package
├── scripts/                     # Diagnostics, calibration, and standalone tools
├── tests/                       # Python tests and hardware-gated tests
├── docs/                        # Project documentation
├── packaging/                   # Windows and macOS build scripts
├── site/                        # Website, deployed by Vercel
├── wizlight-android/            # Flutter + native Android sync app
├── hardware_targets.example.json
├── pyproject.toml
├── requirements.txt             # Pinned runtime dependencies
├── requirements-dev.txt         # + pytest, ruff, OpenCV, PyInstaller
├── requirements-lock.txt        # Full transitive freeze (Windows, Python 3.10)
├── README.md
└── LICENSE
```

## Desktop Package

```text
src/
├── cli/
│   └── commands.py              # `wizlight` CLI
├── core/
│   ├── async_runtime.py         # Background asyncio runner
│   ├── bulb_controller.py       # pywizlight wrapper and bulb operations
│   ├── bulb_physical_model.py   # Experimental physical color model
│   ├── calibration.py           # Calibration data and LUT persistence
│   ├── color_mapping.py         # WiZ gamut, white-channel, and RGB mapping
│   ├── color_science.py         # Oklab/CCT helpers, gamut-compression math
│   ├── config.py                # Desktop config schema and persistence
│   ├── device_identity.py       # Normalizes bulb MAC formats
│   ├── diagnostics.py           # Diagnostics report export
│   ├── display_detection.py     # Auto gamut/HDR display detection
│   ├── frame_pacer.py           # Precise frame timing
│   ├── network.py               # Local network helpers
│   └── wiz_profile_metadata.py  # WiZ bulb model details
├── features/
│   ├── bulb_recovery.py         # Finds bulbs again after an address change
│   ├── clap_detector.py         # Adaptive microphone clap detection
│   ├── fast_udp_sender.py       # Low-latency latest-wins UDP sender
│   ├── screen_sync.py           # Base screen-sync helpers
│   ├── screen_sync_v2.py        # Optimized DXCam/MSS screen sync
│   ├── sync_dispatcher.py       # Coalesced async fallback dispatcher
│   ├── sync_preflight.py        # Prepares color profiles before sync
│   └── sync_transport.py        # Connects sync output to the senders
└── gui/
    ├── __main__.py              # `python -m src.gui`
    ├── ctk_compat.py            # CustomTkinter compatibility patch
    ├── macos_icon.py            # macOS Dock and title bar icon
    ├── modern_app.py            # Main desktop GUI
    └── components/
        ├── animations.py
        ├── color_wheel.py
        ├── dashboard.py
        ├── smooth_scrollable_frame.py
        └── tray.py
```

## Android App

```text
wizlight-android/
├── lib/
│   ├── main.dart
│   ├── models/
│   │   └── wiz_bulb.dart
│   ├── screens/
│   │   └── home_screen.dart
│   ├── services/
│   │   ├── screen_capture_service.dart
│   │   ├── settings_service.dart
│   │   ├── sync_service.dart
│   │   └── wiz_bulb_service.dart
│   └── widgets/                 # Shared phone and TV controls
├── android/
│   └── app/src/main/
│       ├── AndroidManifest.xml
│       └── kotlin/com/wizlight/app/   # Capture, player, color engine, UDP output
├── test/
├── pubspec.yaml
└── README.md
```

## Packaging

```text
packaging/
├── WizLight.spec                # Windows app
├── WizLight.macos.spec          # Apple Silicon Mac app
├── build_windows.ps1
├── build_macos.sh
├── macos_README.md
├── version_tools.py             # Reads the version from src/__init__.py
├── wizlight_gui_entry.py
├── assets/
└── installer/
```

## Website

```text
site/
├── index.html                   # The whole page: markup, styles and scripts
├── release.json                 # Download list, empty until a stable release exists
├── wizlight.webp
└── fonts/                       # Local fonts with their licenses
```

## Safe Generated Files

These can be deleted and regenerated:

```text
.pytest_cache/
.ruff_cache/
build/
dist/
wizlight.egg-info/
**/__pycache__/
wizlight-android/.dart_tool/
wizlight-android/build/
wizlight-android/android/.gradle/
```
