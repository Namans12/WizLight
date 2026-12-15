"""Exercise the static site's release manifest without publishing or making HTTP requests."""

import json
import subprocess

import pytest

from scripts import update_site_release as site


FILES = {
    "exe": "WizLight-1.0.0-Setup.exe",
    "zip": "WizLight-1.0.0-portable.zip",
    "apk": "WizLight-1.0.0.apk",
    "arm": "WizLight-1.0.0-macOS-arm64.dmg",
    "sums": "SHA256SUMS.txt",
}


@pytest.fixture
def release():
    return {
        "tag_name": "v1.0.0",
        "published_at": "2026-01-01T00:00:00Z",
        "draft": False,
        "prerelease": False,
        "assets": [
            {"name": name, "state": "uploaded", "size": 42} for name in FILES.values()
        ],
    }


def test_apple_silicon_is_the_only_required_mac_download(release):
    assert site.build_manifest("1.0.0", release)["files"] == FILES


def test_other_mac_build_cannot_replace_apple_silicon(release):
    arm = next(a for a in release["assets"] if a["name"] == FILES["arm"])
    arm["name"] = "WizLight-1.0.0-macOS-intel.dmg"
    with pytest.raises(ValueError, match="macOS-arm64"):
        site.build_manifest("1.0.0", release)


def test_manifest_only_includes_known_files(release):
    for name in ("other.zip", "WizLight-1.0.0-macOS-intel.dmg"):
        release["assets"].append({"name": name, "state": "uploaded", "size": 42})
    assert site.build_manifest("1.0.0", release) == {"version": "1.0.0", "files": FILES}


@pytest.mark.parametrize(
    "change",
    [
        {"tag_name": "v1.1.0"},
        {"draft": True},
        {"prerelease": True},
        {"published_at": None},
    ],
)
def test_rejects_unpublished_or_wrong_version(release, change):
    with pytest.raises(ValueError):
        site.build_manifest("1.0.0", release | change)


@pytest.mark.parametrize(
    "change", [{"size": 0}, {"state": "starter"}, {"name": "wrong.txt"}]
)
def test_incomplete_release_preserves_last_good_manifest(
    release, change, tmp_path, monkeypatch
):
    release["assets"][-1].update(change)
    path = tmp_path / "release.json"
    path.write_text("previous", encoding="utf-8")
    monkeypatch.setattr(site, "MANIFEST", path)
    responses = iter(["1.0.0", json.dumps(release)])
    monkeypatch.setattr(
        subprocess, "check_output", lambda *args, **kwargs: next(responses)
    )
    with pytest.raises(ValueError, match="SHA256SUMS.txt"):
        site.main()
    assert path.read_text(encoding="utf-8") == "previous"
