"""Unit tests for GitHub Releases updater and PyInstaller staging logic."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
import time
import urllib.error
import zipfile
from pathlib import Path

import pytest

from vkwmap.settings import AppSettings
from vkwmap.updater import (
    apply_frozen_update,
    build_windows_update_script,
    check_latest_release,
    is_newer_version,
    launch_update_script,
    parse_version,
    safe_extract_zip,
    select_release_asset,
    verify_sha256,
)


class _FakeResponse(io.BytesIO):
    def __init__(self, raw: bytes) -> None:
        super().__init__(raw)
        self.headers = {"Content-Length": str(len(raw))}

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_args) -> None:
        self.close()


def test_version_parsing_and_comparison() -> None:
    assert parse_version("v0.2.0") == (0, 2, 0)
    assert parse_version("V1.10.2-rc1") == (1, 10, 2)
    assert is_newer_version("v0.2.0", "0.1.0") is True
    assert is_newer_version("v0.10.0", "0.2.0") is True
    assert is_newer_version("v0.1.0", "0.1.0") is False
    assert is_newer_version("v0.0.9", "0.1.0") is False


def test_select_release_asset_prefers_vkwmap_zip_and_pairs_sha256() -> None:
    assets = [
        {"name": "source.tar.gz", "browser_download_url": "https://ex/source.tar.gz"},
        {"name": "VK_WMap.exe", "browser_download_url": "https://ex/VK_WMap.exe"},
        {
            "name": "VK_WMap_v0.2.0_win64.zip.sha256",
            "browser_download_url": "https://ex/VK_WMap_v0.2.0_win64.zip.sha256",
        },
        {
            "name": "VK_WMap_v0.2.0_win64.zip",
            "browser_download_url": "https://ex/VK_WMap_v0.2.0_win64.zip",
            "size": 123456,
        },
    ]
    chosen, sha_url = select_release_asset(assets)
    assert chosen is not None
    assert chosen["name"] == "VK_WMap_v0.2.0_win64.zip"
    assert sha_url == "https://ex/VK_WMap_v0.2.0_win64.zip.sha256"

    exe_only, sha2 = select_release_asset(
        [{"name": "VK_WMap.exe", "browser_download_url": "https://ex/VK_WMap.exe"}]
    )
    assert exe_only is not None and exe_only["name"] == "VK_WMap.exe"
    assert sha2 is None


def test_check_latest_release_states(monkeypatch) -> None:
    # 1. 200 OK with newer release
    payload_newer = {
        "tag_name": "v0.2.0",
        "name": "VK_WMap v0.2.0",
        "body": "- Added auto updater",
        "html_url": "https://github.com/desmondlyu/vk_wmap/releases/tag/v0.2.0",
        "published_at": "2026-12-01T08:00:00Z",
        "assets": [
            {
                "name": "VK_WMap_v0.2.0_win64.zip",
                "browser_download_url": "https://ex/VK_WMap_v0.2.0_win64.zip",
                "size": 4096,
            }
        ],
    }
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_a, **_k: _FakeResponse(json.dumps(payload_newer).encode("utf-8")),
    )
    res_new = check_latest_release("0.1.0")
    assert res_new.status == "update_available"
    assert res_new.release is not None
    assert res_new.release.tag_name == "v0.2.0"
    assert res_new.release.asset_name == "VK_WMap_v0.2.0_win64.zip"

    # 2. 200 OK up-to-date
    res_same = check_latest_release("0.2.0")
    assert res_same.status == "up_to_date"

    # 3. 404 no published release yet
    def _raise_404(*_a, **_k):
        raise urllib.error.HTTPError("https://ex", 404, "Not Found", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr("urllib.request.urlopen", _raise_404)
    assert check_latest_release("0.1.0").status == "no_release"

    # 4. Network error returns safe error status
    def _raise_offline(*_a, **_k):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr("urllib.request.urlopen", _raise_offline)
    err = check_latest_release("0.1.0")
    assert err.status == "error"
    assert "offline" in err.error


def test_zip_extract_sha256_and_dry_run_update(tmp_path: Path) -> None:
    app_dir = tmp_path / "install"
    app_dir.mkdir()
    target_exe = app_dir / "VK_WMap.exe"
    target_exe.write_bytes(b"old-exe")

    zip_path = tmp_path / "VK_WMap_v0.2.0_win64.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("VK_WMap/VK_WMap.exe", b"new-exe-bytes")
        zf.writestr("VK_WMap/_internal/data.txt", b"payload")

    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    sha_text = f"{digest}  VK_WMap_v0.2.0_win64.zip"
    assert verify_sha256(zip_path, sha_text) is True
    assert verify_sha256(zip_path, "0" * 64) is False

    # Bad hash raises before staging
    with pytest.raises(ValueError, match="SHA-256"):
        apply_frozen_update(
            zip_path,
            sha256_text="f" * 64,
            app_dir=app_dir,
            target_exe=target_exe,
            dry_run=True,
        )

    # Dry-run succeeds, extracts nested single folder, builds robocopy without /MIR
    cmd_path = apply_frozen_update(
        zip_path,
        sha256_text=sha_text,
        app_dir=app_dir,
        target_exe=target_exe,
        dry_run=True,
    )
    assert cmd_path.is_file()
    cmd_body = cmd_path.read_text(encoding="utf-8")
    assert "robocopy" in cmd_body
    assert "/MIR" not in cmd_body
    assert str(target_exe) in cmd_body

    # Zip-Slip path traversal must be rejected
    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../escape.txt", b"bad")
    with pytest.raises(ValueError, match="Unsafe ZIP entry"):
        safe_extract_zip(evil_zip, tmp_path / "safe_out")

    # Single-exe script builds copy /Y with backup
    single_cmd = build_windows_update_script(
        9999,
        tmp_path / "new.exe",
        app_dir,
        target_exe,
        is_zip_dir=False,
        staging_dir=tmp_path,
    )
    assert "copy /Y" in single_cmd
    assert ".exe.bak" in single_cmd
    assert "timeout" not in single_cmd  # aborts the script when no console is attached
    assert "ping -n" in single_cmd
    assert "vkwmap_update.log" in single_cmd


@pytest.mark.skipif(sys.platform != "win32", reason="Windows updater script")
def test_update_script_e2e_waits_replaces_and_relaunches(tmp_path: Path) -> None:
    app_dir = tmp_path / "install"
    app_dir.mkdir()
    (app_dir / "VK_WMap.INI").write_text("keep-me", encoding="utf-8")
    (app_dir / "old.txt").write_text("old", encoding="utf-8")

    payload = tmp_path / "payload"
    payload.mkdir()
    (payload / "old.txt").write_text("new", encoding="utf-8")
    (payload / "added.txt").write_text("added", encoding="utf-8")

    staging = tmp_path / "staging"
    staging.mkdir()
    marker = tmp_path / "relaunched.txt"
    writer = tmp_path / "marker_writer.py"
    writer.write_text(
        f"open(r'{marker}', 'w').write('ok')\n", encoding="utf-8"
    )

    # Stand-in for the running app: the script must wait until this process exits.
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    script_text = build_windows_update_script(
        sleeper.pid,
        payload,
        app_dir,
        Path(sys.executable),
        is_zip_dir=True,
        staging_dir=staging,
        relaunch_args=[str(writer)],
    )
    script_path = staging / "apply_update.cmd"
    script_path.write_text(script_text, encoding="utf-8", newline="")

    # Real launch path used by apply_frozen_update (headless, no console attached).
    launch_update_script(script_path)

    time.sleep(1.5)
    assert sleeper.poll() is None
    assert (app_dir / "old.txt").read_text(encoding="utf-8") == "old"  # not copied early
    assert not marker.exists()

    deadline = time.time() + 40
    while time.time() < deadline and not marker.exists():
        time.sleep(0.5)
    sleeper.wait(timeout=10)

    assert marker.exists(), "application was not relaunched after update"
    assert (app_dir / "old.txt").read_text(encoding="utf-8") == "new"
    assert (app_dir / "added.txt").read_text(encoding="utf-8") == "added"
    assert (app_dir / "VK_WMap.INI").read_text(encoding="utf-8") == "keep-me"


def test_settings_skipped_version_roundtrip(tmp_path: Path) -> None:
    ini = tmp_path / "VK_WMap.INI"
    s = AppSettings.load(ini)
    assert s.skipped_version == ""
    s.skipped_version = "v0.2.0"
    s.save()

    reloaded = AppSettings.load(ini)
    assert reloaded.skipped_version == "v0.2.0"
