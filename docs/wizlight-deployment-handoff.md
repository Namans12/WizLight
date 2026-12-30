# WizLight release and Vercel deployment

## Prompt for the next agent

Finish the app packages, verify the GitHub release and deploy the approved static site for [Namans12/wiz2](https://github.com/Namans12/wiz2) within the owner's authorization. Preserve other contributors' work and the approved design. The Apple Silicon packaging instructions were updated on 16 December 2026. Recheck the repository and release state before acting.

**The website fixes are complete.** All fonts and the icon are local. The site has a main landmark, working links without JavaScript, and platform-specific first-run instructions. Download buttons come from `site/release.json`. There is no visitor-side GitHub API call. Publishing a GitHub release alone will not update the website. Refresh and deploy the manifest in step 3 after every stable release.

### 1. Start from the correct files

- The working directory is `C:\Users\naman\Desktop\wizlight-master`. Run `git status -sb`, `git remote -v`, `git fetch origin` and review staged, unstaged and untracked work. The app and workflows have in-progress edits. Stage only reviewed files.
- The audited files were uncommitted on `work/welcome-page` at `0661fa7`. Its remote copy has the older design. At audit time `master` at `47c899b` had no site. The earlier site snapshot predates the Apple Silicon change. Check that the current Mac card says “Apple Silicon only” and that the release manifest helper requires one DMG. If working elsewhere, use the owner's current files or merge the supplied handoff archive into an existing checkout after checking for newer work.
- Include **all nine site files** in Git and the deployment. These are `index.html`, `release.json`, `wizlight.webp`, and the three WOFF2 files with three matching OFL notices in `site/fonts/`. Include `scripts/update_site_release.py` and `tests/test_site_release.py` in the repository outside the public directory. Keep the approved bulb, title shadow, switch, picker and layout unchanged.
- Run `python -m http.server 5173 --bind 127.0.0.1 --directory site` if the [local preview](http://localhost:5173/) is offline. Check [the lit state](http://localhost:5173/?light=on) and the source links. Use HTTP so the browser can load the JSON.
- Run `python -m pytest -q tests/test_site_release.py tests/test_version_consistency.py` and `ruff check scripts/update_site_release.py tests/test_site_release.py`. Keep the empty manifest until a complete stable build is ready. For later releases, keep the previous verified manifest until its replacement passes verification.

### 2. Build and verify the packages

Read `.github/workflows/ci.yml`, `.github/workflows/release.yml`, `docs/releasing.md`, `packaging/`, `src/__init__.py`, `wizlight-android/pubspec.yaml` and `wizlight-android/android/app/build.gradle.kts`. Desktop was at `1.0.0` and Android at `1.0.0+1`. Keep the Android build number increasing for updates.

| Website target | Required public asset for v1.0.0 |
| --- | --- |
| Windows installer | `WizLight-1.0.0-Setup.exe` |
| Windows portable | `WizLight-1.0.0-portable.zip` |
| Android | `WizLight-1.0.0.apk` |
| macOS Apple Silicon | `WizLight-1.0.0-macOS-arm64.dmg` |
| Checksums | `SHA256SUMS.txt` |

- The expected public URL is `https://github.com/Namans12/wiz2/releases/download/v1.0.0/<filename>`. The audited workflow names match these five entries. Check each filename case-sensitively. Keep the workflow names aligned with `scripts/update_site_release.py` and its tests.
- Correct `docs/releasing.md`. Its debug-key fallback description conflicts with the tagged build, which fails if signing inputs are missing. GitHub listed all four repository secret names at audit time, namely `ANDROID_KEYSTORE_BASE64`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS` and `ANDROID_KEY_PASSWORD`. Values and key ownership were not verified. Reuse the existing release identity. Never print or commit signing material. Verify the signed APK certificate fingerprint against the owner's trusted fingerprint.
- Run the project CI checks, including Python tests and lint, Flutter analysis and tests, Android native tests and desktop smoke tests. Check that the local release workflow's frozen desktop smoke tests and Android launcher checks are included in the reviewed commit. The [green master CI run](https://github.com/Namans12/wiz2/actions/runs/48164697584) predates the approved local work.
- Run the Release workflow in build-only mode on the reviewed branch with `workflow_dispatch`. A site-only PR does not match its packaging path filters. Confirm Windows portable startup, installer clean install and upgrade, the Apple Silicon package, microphone and screen capture after restart, and Android application ID `com.wizlight.app`, phone and TV launchers, signing and upgrade. Track physical WiZ, Mac, phone and TV checks separately from emulation. PR builds use debug signing.
- Review merge and deployment ordering before pushing. A merge into a Vercel production branch may publish immediately. Use a preview first. With owner authorization, merge the tested changes into the intended production branch and verify the exact commit to tag. Check that the tag is free. A pushed `v1.0.0` tag triggers public release publication. Avoid moving an existing tag. An optional release candidate stays hidden on the stable site.

### 3. Activate the verified downloads

1. Confirm the stable release is public in [GitHub Releases](https://github.com/Namans12/wiz2/releases). Work from the reviewed release version. Use Python 3.10+ and the authenticated GitHub CLI from the repository root. The helper reads the desktop version via `packaging/version_tools.py`, then fetches the exact corresponding tag. There is no website version literal to bump.
2. Run these commands after the workflow has uploaded all assets.

   ```sh
   python scripts/update_site_release.py
   git diff -- site/release.json
   ```

3. The helper checks the tag, stable publication status, case-sensitive filenames, uploaded state and nonzero sizes. It refuses incomplete releases and leaves the previous manifest intact on lookup failure. Never replace a failed result with guessed URLs. Never put credentials in the site.
4. Download all four packages and the checksum list through the resulting links in a clean directory. Follow redirects. Confirm the filenames and formats and compare SHA-256 for each package against the list. Use `sha256sum -c SHA256SUMS.txt` where available or PowerShell `Get-FileHash -Algorithm SHA256`. Verify the Android certificate separately. The helper does not verify file contents or signatures.
5. Review and commit the verified `site/release.json` change to the deployment branch. Check the Vercel preview with a fresh browser session before promotion. If automating later, put this step after successful stable publication and keep the manifest update reviewable. Do not publish a release candidate on the stable site.

### 4. Deploy and verify Vercel

Use the intended Vercel team and project. Confirm whether it is already linked and check the production branch and automatic deployments before merging. Follow [Vercel's static build settings](https://vercel.com/docs/builds/configure-a-build).

| Setting | Value |
| --- | --- |
| Git root directory | `site` |
| Framework preset | Other |
| Build command | Empty, skip build |
| Output directory | `.` relative to `site` |
| Install | No package installation needed for this HTML page |
| Production branch | Confirm the branch containing the approved page, expected `master` after merge |

Serve only `site/`. Keep app files, scripts, credentials and package output outside the public root. Confirm the production branch and automatic promotion settings before merging.

- Test the HTTPS preview and production URL. Check `/`, `/release.json`, `/wizlight.webp`, and the three font responses. Verify that `/pyproject.toml` is inaccessible. Confirm the deployment commit, compression, cache revalidation for the manifest and correct domain.
- Check all five release links, checksum visibility, the Apple Silicon label and device badge, Android card, docs, source ZIP, hash navigation, copy buttons and back-to-top behaviour. The source ZIP follows the default branch. Confirm the source, release and instructions agree.
- Review the canonical and social preview URLs once a production domain is assigned. Repeat Lighthouse against HTTPS. Check the first switch tap on a real phone, Safari and the intended device mix.
- On failure, restore the previous verified deployment or the source-only site. Report commit IDs, CI run links, tag, five asset URLs, verification results, preview and production URLs, and open tests. This handoff itself grants no authority to publish or change production.

## Website verification before the Apple Silicon change

| Local check | Result |
| --- | --- |
| Lighthouse 13.8.0 | Desktop and mobile each scored 100 for performance, accessibility, best practices and SEO in the final run. Lab results vary. |
| Loading | Desktop LCP 0.3 s, mobile 1.1 s. All page-load HTTP requests stayed on the site. |
| Appearance | Compared the previous and current lit hero in Spectrum, Warm and Sync at 390 × 844 and 1440 × 900 in Chrome. The unlit view matched exactly. The largest per-channel difference in the lit views was 3/255. |
| Responsive behaviour | Chrome, Firefox and Playwright WebKit at 31 viewport sizes each, in both source-only and simulated full-release states. All 186 layout checks passed. |
| Links and interactions | All 17 current links, four copy controls, power, Spectrum, Warm, Sync, keyboard, emulated touch, scrolling and source fallback checked. Package buttons used simulated assets. |
| First tap | Four paired tests in fresh headless Chrome processes at 390 × 844 with touch emulation measured 328–344 ms before and 128 ms after. The shared switch and bulb handler caches gradients on first use. Keep the CSS fallback for browsers that restrict canvas export. Recheck on physical devices. |
| Repository | 22 focused tests passed and Ruff passed. Local pytest warned about the asyncio configuration. Use the project's dev environment for full CI. |

No production deployment, real installer checks, signing verification or physical-device certification was performed in this website pass. The local reports are under `output/playwright/wiz-desktop.report.html` and `output/playwright/wiz-mobile.report.html`. This ignored directory is optional and outside the public site.
