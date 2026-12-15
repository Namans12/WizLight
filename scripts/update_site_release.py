"""Refresh the static download manifest after publishing a stable GitHub release.

Run from the release checkout with Python 3.10+ and the GitHub CLI installed.
An incomplete release or failed lookup leaves the previous manifest intact.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "Namans12/WizLight"
MANIFEST = ROOT / "site" / "release.json"


def build_manifest(version: str, release: dict) -> dict:
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Expected a stable desktop version")
    if (
        release.get("tag_name") != f"v{version}"
        or release.get("draft") is not False
        or release.get("prerelease") is not False
        or not release.get("published_at")
    ):
        raise ValueError(f"Expected a published stable release for v{version}")
    prefix = f"WizLight-{version}"
    files = {
        "exe": f"{prefix}-Setup.exe",
        "zip": f"{prefix}-portable.zip",
        "apk": f"{prefix}.apk",
        "arm": f"{prefix}-macOS-arm64.dmg",
        "sums": "SHA256SUMS.txt",
    }
    uploaded = {
        asset["name"]
        for asset in release["assets"]
        if asset.get("state") == "uploaded" and asset.get("size", 0) > 0
    }
    missing = sorted(set(files.values()) - uploaded)
    if missing:
        raise ValueError("Missing or incomplete release assets: " + ", ".join(missing))
    return {"version": version, "files": files}


def main() -> None:
    version = subprocess.check_output(
        [sys.executable, str(ROOT / "packaging/version_tools.py"), "--print"], text=True
    ).strip()
    release = json.loads(
        subprocess.check_output(
            ["gh", "api", f"repos/{REPO}/releases/tags/v{version}"], timeout=30
        )
    )
    manifest = build_manifest(version, release)
    temporary = MANIFEST.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    temporary.replace(MANIFEST)
    print(f"Updated {MANIFEST} for v{version}. Verify checksums before deployment.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
        sys.exit(f"Could not refresh website downloads: {exc}")
