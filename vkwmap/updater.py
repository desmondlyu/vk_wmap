"""GitHub Releases update checker and self-updater for PyInstaller/source builds."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from . import GITHUB_REPO, __version__

_USER_AGENT = "VK_WMap-Updater/1.0"
_VERSION_PREFIX_RE = re.compile(r"^[vV]+")
_VERSION_DIGITS_RE = re.compile(r"\d+")
_SHA256_RE = re.compile(r"([0-9a-fA-F]{64})")


@dataclass(slots=True, frozen=True)
class ReleaseInfo:
    """Metadata describing the latest GitHub Release and downloadable Windows asset."""

    tag_name: str
    name: str
    body: str
    html_url: str
    published_at: str
    asset_name: str | None = None
    asset_url: str | None = None
    asset_size: int = 0
    sha256_url: str | None = None


@dataclass(slots=True, frozen=True)
class UpdateCheckResult:
    """Outcome of querying GitHub Releases for a newer version."""

    status: Literal["update_available", "up_to_date", "no_release", "error"]
    current_version: str
    release: ReleaseInfo | None = None
    error: str = ""


def is_frozen_build() -> bool:
    """Return True when running from a PyInstaller frozen executable."""
    return bool(getattr(sys, "frozen", False))


def repo_root_if_source() -> Path | None:
    """Return the Git repository root when running from source, or None."""
    if is_frozen_build():
        return None
    root = Path(__file__).resolve().parent.parent
    return root if (root / ".git").exists() else None


def parse_version(raw: str) -> tuple[int, ...]:
    """Parse tag/version string (e.g. 'v0.2.0', '1.2.3-rc1') into numeric tuple."""
    cleaned = _VERSION_PREFIX_RE.sub("", raw.strip())
    core = re.split(r"[-+]", cleaned, maxsplit=1)[0]
    nums = [int(m) for m in _VERSION_DIGITS_RE.findall(core)]
    return tuple(nums) if nums else (0,)


def is_newer_version(latest_tag: str, current_version: str) -> bool:
    """Return True if `latest_tag` represents a strictly higher version than `current_version`."""
    latest = parse_version(latest_tag)
    current = parse_version(current_version)
    width = max(len(latest), len(current))
    latest_padded = latest + (0,) * (width - len(latest))
    current_padded = current + (0,) * (width - len(current))
    return latest_padded > current_padded


def select_release_asset(assets: list[dict]) -> tuple[dict | None, str | None]:
    """Select preferred Windows ZIP/EXE release asset and matching SHA-256 asset URL."""
    candidates: list[tuple[int, dict]] = []
    sha_urls: dict[str, str] = {}
    fallback_sha_url: str | None = None

    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if not name or not url:
            continue
        low = name.lower()
        if low.endswith(".sha256") or "sha256sums" in low:
            sha_urls[low] = url
            if fallback_sha_url is None:
                fallback_sha_url = url
            continue
        if low.endswith(".zip"):
            if any(tok in low for tok in ("vkwmap", "vk_wmap", "win")):
                candidates.append((0, asset))
            else:
                candidates.append((1, asset))
        elif low.endswith(".exe"):
            candidates.append((2, asset))

    if not candidates:
        return None, fallback_sha_url

    candidates.sort(key=lambda item: item[0])
    chosen = candidates[0][1]
    chosen_low = str(chosen.get("name") or "").lower()
    sha_url = sha_urls.get(f"{chosen_low}.sha256") or fallback_sha_url
    return chosen, sha_url


def check_latest_release(
    current_version: str = __version__,
    *,
    repo: str = GITHUB_REPO,
    timeout: float = 5.0,
) -> UpdateCheckResult:
    """Query GitHub Releases API for the latest published release."""
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": _USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return UpdateCheckResult(status="no_release", current_version=current_version)
        return UpdateCheckResult(
            status="error",
            current_version=current_version,
            error=f"GitHub HTTP {exc.code}: {exc.reason}",
        )
    except Exception as exc:  # noqa: BLE001
        return UpdateCheckResult(
            status="error",
            current_version=current_version,
            error=str(exc),
        )

    if not isinstance(payload, dict) or not payload.get("tag_name"):
        return UpdateCheckResult(
            status="error",
            current_version=current_version,
            error="Invalid GitHub release payload.",
        )

    tag_name = str(payload.get("tag_name") or "").strip()
    assets = payload.get("assets")
    chosen_asset, sha_url = select_release_asset(
        assets if isinstance(assets, list) else []
    )
    release = ReleaseInfo(
        tag_name=tag_name,
        name=str(payload.get("name") or tag_name),
        body=str(payload.get("body") or ""),
        html_url=str(
            payload.get("html_url") or f"https://github.com/{repo}/releases/latest"
        ),
        published_at=str(payload.get("published_at") or ""),
        asset_name=(
            str(chosen_asset.get("name")) if chosen_asset is not None else None
        ),
        asset_url=(
            str(chosen_asset.get("browser_download_url"))
            if chosen_asset is not None
            else None
        ),
        asset_size=(
            int(chosen_asset.get("size") or 0) if chosen_asset is not None else 0
        ),
        sha256_url=sha_url,
    )
    if is_newer_version(tag_name, current_version):
        return UpdateCheckResult(
            status="update_available",
            current_version=current_version,
            release=release,
        )
    return UpdateCheckResult(
        status="up_to_date",
        current_version=current_version,
        release=release,
    )


def fetch_text_url(url: str, *, timeout: float = 10.0) -> str:
    """Download a small UTF-8 text asset (such as a .sha256 file)."""
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def download_release_asset(
    url: str,
    dest_path: Path,
    *,
    total_bytes: int = 0,
    progress_cb: Callable[[int, int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    timeout: float = 15.0,
) -> Path:
    """Stream-download a release binary/archive to `dest_path`, cleaning up on error/cancel."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    downloaded = 0
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if total_bytes <= 0:
                hdr_len = resp.headers.get("Content-Length")
                if hdr_len and hdr_len.isdigit():
                    total_bytes = int(hdr_len)
            with dest_path.open("wb") as fh:
                while True:
                    if cancel_check is not None and cancel_check():
                        raise RuntimeError("Download cancelled.")
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb is not None:
                        progress_cb(downloaded, total_bytes)
        return dest_path
    except Exception:
        if dest_path.exists():
            dest_path.unlink(missing_ok=True)
        raise


def verify_sha256(file_path: Path, expected_sha256_text: str) -> bool:
    """Verify SHA-256 digest of `file_path` against raw hash or `<hex>  <name>` text."""
    m = _SHA256_RE.search(expected_sha256_text)
    if not m:
        return False
    expected = m.group(1).lower()
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest().lower() == expected


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> Path:
    """Safely extract `zip_path` into `dest_dir`, blocking Zip-Slip traversal."""
    dest_root = dest_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise zipfile.BadZipFile(f"Corrupt ZIP entry: {bad}")
        for info in zf.infolist():
            member_path = (dest_root / info.filename).resolve()
            if member_path != dest_root and dest_root not in member_path.parents:
                raise ValueError(f"Unsafe ZIP entry path rejected: {info.filename}")
        zf.extractall(dest_root)

    entries = [p for p in dest_root.iterdir()]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return dest_root


def build_windows_update_script(
    pid: int,
    payload_path: Path,
    app_dir: Path,
    target_exe: Path,
    *,
    is_zip_dir: bool,
    staging_dir: Path,
    relaunch_args: list[str] | None = None,
) -> str:
    """Generate a Windows `.cmd` helper script that replaces files after `pid` exits."""
    args_str = subprocess.list2cmdline(relaunch_args) if relaunch_args else ""
    relaunch_cmd = (
        f'start "" "{target_exe}" {args_str}'.rstrip()
        if args_str
        else f'start "" "{target_exe}"'
    )
    # NOTE: `timeout` aborts the whole script when no console is attached, so waiting is
    # done with `ping` (works headless). The old exe is always relaunched, even if the
    # copy step failed, so the app never silently disappears; details go to the log.
    if is_zip_dir:
        copy_block = (
            f'robocopy "{payload_path}" "{app_dir}" /E /R:5 /W:1 >> "%LOG%" 2>&1\r\n'
            "set COPY_RC=%ERRORLEVEL%\r\n"
            "echo [%TIME%] robocopy exit code=%COPY_RC% (>=8 means failed) >> \"%LOG%\"\r\n"
        )
    else:
        backup_exe = target_exe.with_suffix(".exe.bak")
        copy_block = (
            f'if exist "{target_exe}" copy /Y "{target_exe}" "{backup_exe}" >nul\r\n'
            f'copy /Y "{payload_path}" "{target_exe}" >> "%LOG%" 2>&1\r\n'
            "set COPY_RC=%ERRORLEVEL%\r\n"
            "echo [%TIME%] copy exit code=%COPY_RC% (non-zero means failed) >> \"%LOG%\"\r\n"
        )

    return (
        "@echo off\r\n"
        "setlocal\r\n"
        'set "LOG=%TEMP%\\vkwmap_update.log"\r\n'
        f"set TARGET_PID={int(pid)}\r\n"
        'echo [%DATE% %TIME%] update script started, waiting for PID %TARGET_PID% > "%LOG%"\r\n'
        "set RETRIES=0\r\n"
        ":wait_loop\r\n"
        'tasklist /FI "PID eq %TARGET_PID%" 2>nul | find "%TARGET_PID%" >nul\r\n'
        "if errorlevel 1 goto do_copy\r\n"
        "set /a RETRIES+=1\r\n"
        "if %RETRIES% GEQ 30 goto do_copy\r\n"
        "ping -n 2 127.0.0.1 >nul\r\n"
        "goto wait_loop\r\n"
        ":do_copy\r\n"
        'echo [%TIME%] wait finished after %RETRIES% retries >> "%LOG%"\r\n'
        "ping -n 3 127.0.0.1 >nul\r\n"
        f"{copy_block}"
        'echo [%TIME%] relaunching application >> "%LOG%"\r\n'
        f"{relaunch_cmd}\r\n"
        f'rmdir /S /Q "{staging_dir}" >nul 2>&1\r\n'
        '(goto) 2>nul & del "%~f0"\r\n'
    )


def apply_frozen_update(
    downloaded_file: Path,
    *,
    sha256_text: str | None = None,
    app_dir: Path | None = None,
    target_exe: Path | None = None,
    dry_run: bool = False,
) -> Path:
    """Verify/extract a downloaded release package and launch Windows updater script."""
    if sha256_text is not None and not verify_sha256(downloaded_file, sha256_text):
        raise ValueError("SHA-256 verification failed for downloaded update package.")

    exe_path = (target_exe or Path(sys.executable)).resolve()
    install_dir = (app_dir or exe_path.parent).resolve()
    staging_dir = Path(tempfile.mkdtemp(prefix="vkwmap_update_"))
    low = downloaded_file.name.lower()

    try:
        if low.endswith(".zip"):
            payload_dir = safe_extract_zip(downloaded_file, staging_dir / "extracted")
            # Preserve exact executable name if archive unpacked VK_WMap.exe inside
            candidate_exe = payload_dir / exe_path.name
            if not candidate_exe.exists():
                found_exes = list(payload_dir.glob("*.exe"))
                if not found_exes:
                    raise FileNotFoundError(
                        "Update archive does not contain an .exe executable."
                    )
                exe_path = install_dir / found_exes[0].name
            script_text = build_windows_update_script(
                os.getpid(),
                payload_dir,
                install_dir,
                exe_path,
                is_zip_dir=True,
                staging_dir=staging_dir,
                relaunch_args=sys.argv[1:],
            )
        elif low.endswith(".exe"):
            staged_exe = staging_dir / downloaded_file.name
            shutil.copy2(downloaded_file, staged_exe)
            script_text = build_windows_update_script(
                os.getpid(),
                staged_exe,
                install_dir,
                exe_path,
                is_zip_dir=False,
                staging_dir=staging_dir,
                relaunch_args=sys.argv[1:],
            )
        else:
            raise ValueError(f"Unsupported update asset format: {downloaded_file.name}")

        script_path = staging_dir / "apply_update.cmd"
        script_path.write_text(script_text, encoding="utf-8", newline="")
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    if not dry_run:
        launch_update_script(script_path)
    return script_path


def launch_update_script(script_path: Path) -> subprocess.Popen:
    """Start the updater `.cmd` headless and independent of the current process.

    Do NOT use DETACHED_PROCESS here: with it `cmd.exe /C <script>` dies before running
    the script (verified on Windows 11), so nothing is copied and the app never restarts.
    """
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    return subprocess.Popen(
        ["cmd.exe", "/C", str(script_path)],
        creationflags=creation_flags,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def apply_git_source_update(repo_dir: Path) -> tuple[bool, str]:
    """Fail-safe source checkout update using `git pull --ff-only` when `.git` exists."""
    if not (repo_dir / ".git").exists():
        return False, "Current installation is not a Git repository."
    try:
        st = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=True,
        )
        if st.stdout.strip():
            return (
                False,
                "Local uncommitted changes detected; automatic git pull aborted.",
            )
        subprocess.run(
            ["git", "fetch", "--tags", "origin"],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=True,
        )
        subprocess.run(
            ["git", "pull", "--ff-only", "origin", "main"],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=True,
        )
        return True, "Updated source repository via git pull --ff-only."
    except FileNotFoundError:
        return False, "Git executable not found in PATH."
    except subprocess.CalledProcessError as exc:
        msg = (exc.stderr or exc.stdout or str(exc)).strip()
        return False, f"Git update failed: {msg}"
