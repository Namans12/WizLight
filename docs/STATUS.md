# WizLight: status and to-do (2026-11-19)

## 1. Done and verified
- **Lower latency.** The low-latency link to the lamp is camera-tested: screen to light went from 450 ms to 300 ms (median).
- **Zone mode.** Left and right colours no longer mix. Tested live on both lamps.
- **Yellow border.** No longer appears during screen sync.
- **Faster app start.** The packaged app opens in 2.1 s instead of 5.5 s (measured).
- **Clean window.** The window appears fully drawn instead of filling in piece by piece (measured).
- **Lower CPU.** On a static screen, capture uses 2.3% of a core. With changing content it went from 64% to 39%.
- **Error handling.** A capture error no longer stops sync.
- **README.** Fixed, and the big v4 update is merged into `master` (PR #2).
- **Tests.** 380 automated tests pass.

## 2. Done but only partly checked
- **Long delays (1-2 s pauses).** Fixes are in, but they have only been tested against a fake lamp. A camera recording is needed.
- **Colour accuracy.** Checked with a tablet camera on auto settings. It is not calibrated.
- **Android.** "Unticked lamp turns off" and the other changes have unit tests only. Nothing has been tried on a real phone or TV.
- **New Windows installer.** The install script was tested in a temporary folder. The real `WizLight-Setup.exe` has not been run over an existing install.
- **Sync after the speed fixes.** The live check covered only 8 colour changes. It passed, but it was short.
- **Mac app.** The production workflow targets a single Apple Silicon DMG. The separate Qt preview passed startup checks on an Apple Silicon runner. Physical screen sync still needs Mac testing.

## 3. Can be improved (I can do these)
- **Settings switch stall.** Switching to the physical colour model freezes sync start for about 2.2 s.
- **Small speed-ups.** Motion check: 0.8 ms down to 0.1 ms. Letterbox check: cache it instead of running it every frame.
- **Sync page start-up.** Its dropdowns cost about 0.1 s each.
- **Docs.** `docs/commands.md` lists two commands that don't exist.
- **Versions.** One version number for desktop and Android; today it's 0.1.0 vs 1.0.0.
- **Reliable builds.** Pin exact dependency versions so builds are repeatable, and separate the dev-only packages.
- **CI.** Run tests automatically on GitHub for every PR.
- **Releases.** One tag builds the Windows zip and installer, the Mac DMG, the Android APK and the checksums.
- **Repo cleanup.** Lamp IPs and MACs are in committed test files. The `.claude/skills` agent files are tracked. There are 10 old branches.
- **Later, optional.** Move the UI to PySide6/Qt if CustomTkinter still feels dated.

## 4. Testing I need your help with
- **Camera recording.** Point the camera so the monitor and the lamp are in one frame while I run the pattern script. This checks the long-delay fixes.
- **Calibrated colour test.** The same setup, with the camera locked to fixed exposure and white balance.
- **Android.** Install the APK on your phone and on the Bravia TV, then try sync.
- **Mac.** Test the DMG on an Apple Silicon Mac, allow screen recording, restart the app and try sync.
- **Windows installer.** Run the new installer over your current install, then open the app.
- **Long session.** Watch a 1-2 hour film with sync on and note any glitches.

## 5. Only you can do
- **Merge PR #3.** It holds the speed fixes.
- **Lamp settings.** Optionally set Fade to 0 in the WiZ app (faster return from black), and tick Bulb 1 for screen sync if you want both lamps.
- **GitHub settings.**
  - Fix the description ("Copy of wizlight...") and add topics.
  - Turn on Dependabot and protect `master`.
  - Delete the old branches.
  - Decide whether to rename the repo from `wiz2`.
- **Privacy.** Decide whether to scrub lamp IPs and MACs from past commits. This rewrites history.
- **Android signing key.** It is free, and I can create it with your OK. You must keep a backup: if it's lost, users can't update the app.
- **First public release.** Approve publishing it.

## 6. Packaging plan (no paid certificates)
- **Windows.** Ship the portable zip and `WizLight-Setup.exe`, unsigned. People see "Windows protected your PC", then click More info, then Run anyway. Publish SHA-256 checksums.
- **Mac.**
  - Ship an unsigned DMG, built on GitHub's free Mac build machines, so no Mac is needed to build it.
  - The first open is blocked. Users go to System Settings, then Privacy & Security, then "Open Anyway". Then they allow Screen Recording, plus Microphone for clap control.
  - Screen Recording may need re-allowing after each update.
  - The Mac package targets Apple Silicon (arm64) only.
- **Android.** An APK signed with your own free key. Users allow "Install unknown apps".
- **Where it lives.** All files on one GitHub Release page, with checksums and a README "Download" section explaining each warning.

## 7. Suggested order
1. Merge PR #3.
2. Code tidy-up from section 3.
3. CI and the release pipeline, including the Mac DMG.
4. Create the Android key.
5. Your tests from section 4.
6. Pre-release `v1.0.0-rc1`, test the downloads, then `v1.0.0`.
