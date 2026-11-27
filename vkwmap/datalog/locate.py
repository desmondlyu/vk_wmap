"""Site datalog locator matching `%s*_S%04d.txt`."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path

_SITE_SUFFIX_RE = re.compile(r"_S(\d{4})\.txt$", re.IGNORECASE)


class MultipleDatalogFilesError(RuntimeError):
    """Raised when multiple datalog files match `%s*_S%04d.txt`."""

    def __init__(self, message: str, pattern: str, matches: list[Path]) -> None:
        super().__init__(message)
        self.pattern = pattern
        self.matches = matches


def locate_site_datalog(search_dir: Path, lot: str, site: int) -> Path:
    """Locate the unique datalog file for `lot` and `site` inside `search_dir`."""
    d = Path(search_dir)
    if not d.is_dir():
        raise FileNotFoundError(f"Datalog directory does not exist: {d}")

    pattern = f"{lot}*_S{site:04d}.txt" if lot else f"*_S{site:04d}.txt"
    pat_lower = pattern.lower()
    matches = sorted(
        p for p in d.iterdir() if p.is_file() and fnmatch.fnmatch(p.name.lower(), pat_lower)
    )
    if not matches:
        raise FileNotFoundError(f"No datalog file found matching {pattern!r} in {d}")
    if len(matches) > 1:
        raise MultipleDatalogFilesError(
            f"More than one datalog file found!\r\nBase on the key: {pattern}",
            pattern=pattern,
            matches=matches,
        )
    return matches[0]


def discover_all_site_datalogs(search_dir: Path, lot: str) -> dict[int, Path]:
    """Discover all site datalog files (`<lot>*_S%04d.txt`) in `search_dir`."""
    d = Path(search_dir)
    if not d.is_dir():
        raise FileNotFoundError(f"Datalog directory does not exist: {d}")

    lot_prefix = lot.lower()
    found: dict[int, list[Path]] = {}
    for p in sorted(d.iterdir()):
        if not p.is_file():
            continue
        name_l = p.name.lower()
        if lot_prefix and not name_l.startswith(lot_prefix):
            continue
        m = _SITE_SUFFIX_RE.search(p.name)
        if m:
            site = int(m.group(1))
            found.setdefault(site, []).append(p)

    result: dict[int, Path] = {}
    for site, paths in sorted(found.items()):
        if len(paths) > 1:
            pattern = f"{lot}*_S{site:04d}.txt"
            raise MultipleDatalogFilesError(
                f"More than one datalog file found!\r\nBase on the key: {pattern}",
                pattern=pattern,
                matches=paths,
            )
        result[site] = paths[0]
    return result
