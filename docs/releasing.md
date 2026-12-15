# Releasing WizLight

A `vX.Y.Z` tag push triggers `.github/workflows/release.yml`. A release contains four packages and a checksum file.

- `WizLight-<version>-Setup.exe` and `WizLight-<version>-portable.zip` (Windows)
- `WizLight-<version>-macOS-arm64.dmg` (macOS, Apple Silicon only)
- `WizLight-<version>.apk` (Android)
- `SHA256SUMS.txt`

## Preview checks

The normal release uses the existing desktop interface. CI exercises first-run setup, all four desktop pages, tray restore and clean shutdown with a temporary empty profile. The Windows and macOS release jobs repeat this with the frozen app. The Qt preview stays separate. Verify screen-recording permission, display selection and the physical lights on a Mac before treating that platform as validated.

For a side-by-side Android preview, run a normal Flutter build once to generate the Gradle wrapper. From `wizlight-android/android`, run `./gradlew -PwizPreview=true :app:assembleRelease` (on Windows use `./gradlew.bat`). Take `../build/app/outputs/apk/release/app-release.apk`. Check the application ID with `aapt dump badging`. Only `com.wizlight.app.preview` is the separate debug-signed preview. The release job requires the standard ID and both phone and TV launcher entries.

## Cut a release

1. Bump the version everywhere:

   ```sh
   python scripts/bump_version.py 1.1.0            # add --build N to also set the Android build number
   ```

2. Open a PR, let CI go green, merge it into `master`.
3. Tag the merge commit and push the tag:

   ```sh
   git checkout master && git pull
   git tag v1.1.0
   git push origin v1.1.0
   ```

4. Watch the **Release** run in the Actions tab. When all build jobs pass, the `publish` job creates the GitHub Release with generated notes, install notes and checksums.

The workflow fails if the tag does not match `src/__init__.py` (and `wizlight-android/pubspec.yaml`). Tags containing `-rc`, `-beta` or `-alpha` (for example `v1.1.0-rc1`, which releases version `1.1.0`) are marked as pre-releases.

## Testing the pipeline without publishing

The same workflow runs, build jobs only, on:

- any pull request that touches `.github/workflows/release.yml`, `packaging/**`, `wizlight-android/android/**`, `wizlight-android/pubspec.yaml` or `requirements*.txt`;
- **Actions > Release > Run workflow** (`workflow_dispatch`) on any branch.

Artifacts are attached to the run for 14 days. The `publish` job only runs for tag pushes.

## Android signing secrets

Tagged releases require all four repository secrets (Settings → Secrets and variables → Actions). Manual runs use the release key when configured and warn before falling back to debug signing. Pull request builds always use a debug key. Android refuses to update an app signed with a different key, so create the real key before the first public release and keep it forever.

| Secret | Value |
| --- | --- |
| `ANDROID_KEYSTORE_BASE64` | the keystore file, base64 encoded |
| `ANDROID_KEYSTORE_PASSWORD` | keystore password |
| `ANDROID_KEY_ALIAS` | key alias |
| `ANDROID_KEY_PASSWORD` | key password |

Create the keystore once (keep a backup somewhere safe; never commit it):

```sh
keytool -genkey -v -keystore wizlight-release.jks -keyalg RSA -keysize 2048 -validity 10000 -alias wizlight
base64 -w0 wizlight-release.jks        # macOS: base64 -i wizlight-release.jks
```

For local release builds, create `wizlight-android/android/key.properties` (git-ignored, as are `*.jks` and `*.keystore`):

```properties
storeFile=/absolute/path/to/wizlight-release.jks
storePassword=...
keyAlias=wizlight
keyPassword=...
```

`build.gradle.kts` also reads the environment variables `ANDROID_KEYSTORE_PATH`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS` and `ANDROID_KEY_PASSWORD`, which is how CI passes the secrets. With neither source present, release builds fall back to the debug key.

## macOS notes

The Mac job builds on `macos-26`, checks the executable with `lipo "$app/Contents/MacOS/WizLight" -verify_arch arm64` and runs the packaged startup test. It uploads one disk image as the `macos-arm64` artifact. PyInstaller signs the app ad hoc. The DMG is not notarized. See the [Mac build guide](../packaging/macos_README.md) for Developer ID signing and notarization.

The website expects the four packages above and `SHA256SUMS.txt`. Keep `site/release.json` unchanged until a complete stable release is public. Then run `python scripts/update_site_release.py` and verify every asset before deploying the site.

## Optional Qt desktop preview

Keep the preview separate from the standard release. Install the pinned PySide6 dependency and build from the repository root. Use a fresh output directory if you already have a preview in use.

```powershell
py -3.10 -m pip install PySide6==6.9.1
$env:WIZ_QT_PREVIEW = '1'
try {
    py -3.10 -m PyInstaller --distpath output/qt-preview/windows --workpath build/qt-preview packaging/WizLight.spec
} finally {
    Remove-Item Env:WIZ_QT_PREVIEW
}
```

The Windows folder includes `Start test profile.cmd` for isolated settings. Check `WizLight-Qt.exe --smoke-test` and the [device checklist](device-checklist.html) before distributing. See [Mac preview commands](device-preflight.md#mac-preview-from-github-actions) for the distinct bundle identifier and local build. The smoke test uses temporary settings and does not test capture, microphones, real tray activation or bulb delivery.
