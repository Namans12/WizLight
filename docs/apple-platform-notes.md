# macOS And iOS Platform Notes

The macOS desktop app is built for Apple Silicon (arm64) only. See the [Mac build guide](../packaging/macos_README.md). Screen sync on a physical Mac still needs testing.

## Current State

- The desktop GUI is Python/CustomTkinter and optimized for Windows capture through DXCam with MSS fallback.
- The Android app is Flutter with native Android MediaProjection capture.
- The macOS build packages the same Python desktop app and captures the screen with MSS. CI builds the DMG and starts the app from source on Apple Silicon. There is no iOS target.

## Possible macOS Improvements

- Keep the same Flutter UI model used by Android if a cross-platform desktop app becomes the long-term direction.
- Use macOS ScreenCaptureKit or CGDisplayStream for low-latency capture.
- Use the same runtime stats shape as desktop/Android: `requestedFps`, `currentFps`, `frameTimeMs`, `sendRateHz`, `motionScore`, `smoothingFactor`, `effectiveColorBoost`, `minBrightness`, `deltaThreshold`, `captureBackend`, `targetColors`, `outputColors`, `lastError`.
- Keep WiZ control local over UDP on the trusted LAN.

## iOS Direction

- Treat iOS as constrained until ReplayKit feasibility is validated for the exact screen-sync workflow.
- If full-device screen capture is not acceptable for App Store distribution, scope iOS to bulb control, discovery, diagnostics, and possibly media/app-specific sync.
- Reuse the Android Flutter data model and diagnostics JSON format where possible.

## Validation Goals For macOS And Future iOS Work

- Windows and Android pass automated gates.
- Visible controls have a completed truth audit.
- Diagnostics export exists on both active platforms.
- Hardware color validation thresholds are documented and repeatable.
