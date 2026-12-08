"""Wafer repair-info models and line parsers (`rblk_cam_used_no`, `RBLK_Repair_Analysis`, `ReadBack_CAM`)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..core.model import Die

_WS_RE = re.compile(r"\s+")
_RBLK_CAM_USED_NO_RE = re.compile(
    r"\brblk_cam_used_no(?:\s*\[\s*\d+\s*\])?\s*[:=]\s*(0x\s*[0-9a-fA-F]+|[^\s,;)\]]+)",
    re.IGNORECASE,
)
_RBLK_REPAIRABLE_RE = re.compile(
    r"\b(RA_BLOCK\d+)\s+repairable\s*;\s*X\s*=\s*(0x\s*[0-9a-fA-F]+|\d+)",
    re.IGNORECASE,
)
_RA_AB_RE = re.compile(
    r"\bRA\s*=\s*(\d+)\s*,\s*"
    r"(X|Y|IO)\s*\(\s*(After|Before)\s*\)\s*(?:\[\s*\d+\s*\])?\s*=\s*(0x\s*[0-9a-fA-F]+|\d+)\s*,\s*"
    r"(?:X|Y|IO)\s*\(\s*(After|Before)\s*\)\s*(?:\[\s*\d+\s*\])?\s*=\s*(0x\s*[0-9a-fA-F]+|\d+)",
    re.IGNORECASE,
)
_CAM_NO_AB_RE = re.compile(
    r"\bCAM_No\s*\(\s*(After|Before)\s*\)\s*(?:\[\s*\d+\s*\])?\s*=\s*(0x\s*[0-9a-fA-F]+|\d+)\s*,\s*"
    r"CAM_No\s*\(\s*(After|Before)\s*\)\s*(?:\[\s*\d+\s*\])?\s*=\s*(0x\s*[0-9a-fA-F]+|\d+)",
    re.IGNORECASE,
)
_HEADER_TEST_NO_RE = re.compile(r"^\s*(\d+)\s*[\.,]")


def normalize_hex_token(raw: str) -> tuple[str, int | None]:
    """Normalize spaced hex literals (e.g. `0x   e` -> `('0xe', 14)`) or decimal integers."""
    cleaned = _WS_RE.sub("", raw.strip())
    if not cleaned:
        return "", None
    low = cleaned.lower()
    if low.startswith("0x"):
        digits = low[2:]
        if not digits:
            return low, None
        try:
            val = int(digits, 16)
            return f"0x{val:x}", val
        except ValueError:
            return low, None
    try:
        val = int(cleaned, 10)
        return str(val), val
    except ValueError:
        return low, None


def extract_header_test_no(clean_header: str) -> str | None:
    """Extract leading test number from a cleaned `####` header (e.g. `'19. ...'` -> `'19'`)."""
    m = _HEADER_TEST_NO_RE.match(clean_header)
    return m.group(1) if m else None


def parse_rblk_cam_used_no(line: str) -> str | None:
    """Parse `rblk_cam_used_no` value from a datalog line (`0x  2` -> `'2'`)."""
    m = _RBLK_CAM_USED_NO_RE.search(line)
    if m is None:
        return None
    val = _WS_RE.sub("", m.group(1).strip())
    if not val:
        return None
    if val.lower().startswith("0x"):
        digits = val[2:].lower().lstrip("0")
        return digits or "0"
    return val


@dataclass(slots=True, frozen=True)
class RblkRepairEntry:
    """Single repairable block entry from `*RBLK_Repair_Analysis*`."""

    block: str
    x_addr: str

    def display_text(self) -> str:
        return f"{self.block}({self.x_addr})"


def parse_rblk_repairable_line(line: str) -> RblkRepairEntry | None:
    """Parse `RA_BLOCK106 repairable; X=0x35000` into `RblkRepairEntry`."""
    m = _RBLK_REPAIRABLE_RE.search(line)
    if m is None:
        return None
    block = m.group(1).upper()
    norm_addr, _ = normalize_hex_token(m.group(2))
    return RblkRepairEntry(block=block, x_addr=norm_addr)


def parse_ra_after_before_line(line: str) -> tuple[int, str, str, str, bool] | None:
    """Parse `RA=..., X/Y/IO (After/Before) = ...` into `(ra, axis, after, before, is_mismatch)`."""
    m = _RA_AB_RE.search(line)
    if m is None:
        return None
    ra = int(m.group(1))
    axis = m.group(2).upper()
    tag1 = m.group(3).lower()
    raw1 = m.group(4)
    tag2 = m.group(5).lower()
    raw2 = m.group(6)
    if tag1 == "after" and tag2 == "before":
        raw_after, raw_before = raw1, raw2
    elif tag1 == "before" and tag2 == "after":
        raw_after, raw_before = raw2, raw1
    else:
        return None
    norm_after, int_after = normalize_hex_token(raw_after)
    norm_before, int_before = normalize_hex_token(raw_before)
    if int_after is not None and int_before is not None:
        mismatch = int_after != int_before
    else:
        mismatch = norm_after != norm_before
    return ra, axis, norm_after, norm_before, mismatch


def parse_cam_no_line(line: str) -> tuple[str, str, bool] | None:
    """Parse `CAM_No(After)[...]=..., CAM_No(Before)[...]=...` into `(after, before, mismatch)`."""
    m = _CAM_NO_AB_RE.search(line)
    if m is None:
        return None
    tag1 = m.group(1).lower()
    raw1 = m.group(2)
    tag2 = m.group(3).lower()
    raw2 = m.group(4)
    if tag1 == "after" and tag2 == "before":
        raw_after, raw_before = raw1, raw2
    elif tag1 == "before" and tag2 == "after":
        raw_after, raw_before = raw2, raw1
    else:
        return None
    norm_after, int_after = normalize_hex_token(raw_after)
    norm_before, int_before = normalize_hex_token(raw_before)
    if int_after is not None and int_before is not None:
        mismatch = int_after != int_before
    else:
        mismatch = norm_after != norm_before
    return norm_after, norm_before, mismatch


@dataclass(slots=True, frozen=True)
class CamRepairEntry:
    """Merged `X / Y / IO` After-vs-Before repair record for one `RA` index."""

    ra: int
    x_after: str = ""
    x_before: str = ""
    y_after: str = ""
    y_before: str = ""
    io_after: str = ""
    io_before: str = ""
    x_mismatch: bool = False
    y_mismatch: bool = False
    io_mismatch: bool = False

    @property
    def has_mismatch(self) -> bool:
        return self.x_mismatch or self.y_mismatch or self.io_mismatch

    @staticmethod
    def _format_axis(after: str, before: str, mismatch: bool) -> str:
        if mismatch:
            return f"A:{after} ≠ B:{before}"
        return after or before

    def display_x(self) -> str:
        return self._format_axis(self.x_after, self.x_before, self.x_mismatch)

    def display_y(self) -> str:
        return self._format_axis(self.y_after, self.y_before, self.y_mismatch)

    def display_io(self) -> str:
        return self._format_axis(self.io_after, self.io_before, self.io_mismatch)

    def summary_text(self) -> str:
        parts: list[str] = []
        if self.x_after or self.x_before:
            parts.append(f"X={self.display_x()}")
        if self.y_after or self.y_before:
            parts.append(f"Y={self.display_y()}")
        if self.io_after or self.io_before:
            parts.append(f"IO={self.display_io()}")
        prefix = "⚠ " if self.has_mismatch else ""
        return f"{prefix}RA={self.ra}({', '.join(parts)})"


def build_cam_repair_entries(
    ra_records: Sequence[tuple[int, str, str, str, bool]],
) -> tuple[CamRepairEntry, ...]:
    """Merge `(ra, axis, after, before, mismatch)` lines into ordered `CamRepairEntry` tuples."""
    groups: list[dict[str, object]] = []
    latest_by_ra: dict[int, int] = {}
    for ra, axis, after, before, mismatch in ra_records:
        idx = latest_by_ra.get(ra)
        if idx is None or (axis, "after") in groups[idx]:
            slot: dict[str, object] = {"ra": ra}
            latest_by_ra[ra] = len(groups)
            groups.append(slot)
        else:
            slot = groups[idx]
        slot[(axis, "after")] = after
        slot[(axis, "before")] = before
        slot[(axis, "mismatch")] = mismatch

    out: list[CamRepairEntry] = []
    for slot in groups:
        out.append(
            CamRepairEntry(
                ra=int(slot["ra"]),  # type: ignore[arg-type]
                x_after=str(slot.get(("X", "after"), "")),
                x_before=str(slot.get(("X", "before"), "")),
                y_after=str(slot.get(("Y", "after"), "")),
                y_before=str(slot.get(("Y", "before"), "")),
                io_after=str(slot.get(("IO", "after"), "")),
                io_before=str(slot.get(("IO", "before"), "")),
                x_mismatch=bool(slot.get(("X", "mismatch"), False)),
                y_mismatch=bool(slot.get(("Y", "mismatch"), False)),
                io_mismatch=bool(slot.get(("IO", "mismatch"), False)),
            )
        )
    return tuple(out)


@dataclass(slots=True, frozen=True)
class DieRepairInfo:
    """Aggregated repair information for a single wafer die."""

    die: Die
    rblk_cam_used_no: str = ""
    rblk_repairs: tuple[RblkRepairEntry, ...] = ()
    cam_repairs: tuple[CamRepairEntry, ...] = ()
    cam_no_after: str = ""
    cam_no_before: str = ""
    cam_no_mismatch: bool = False
    readback_header: str = ""
    rblk_header: str = ""

    @property
    def has_mismatch(self) -> bool:
        return self.cam_no_mismatch or any(e.has_mismatch for e in self.cam_repairs)

    @property
    def has_repair(self) -> bool:
        return (
            bool(self.cam_repairs or self.rblk_repairs)
            or (bool(self.rblk_cam_used_no) and self.rblk_cam_used_no not in ("0", "0x0"))
        )

    @property
    def status_text(self) -> str:
        return "⚠ Before≠After" if self.has_mismatch else "OK"

    def rblk_summary(self) -> str:
        return ", ".join(e.display_text() for e in self.rblk_repairs)

    def cam_summary(self) -> str:
        parts = [e.summary_text() for e in self.cam_repairs]
        if self.cam_no_mismatch:
            parts.append(f"⚠ CAM_No(A:{self.cam_no_after} ≠ B:{self.cam_no_before})")
        return "; ".join(parts)

    def jump_target_header(self) -> str:
        return self.readback_header or self.rblk_header


@dataclass(slots=True)
class WaferRepairScanResult:
    """Result of wafer-wide bottom-up repair info scan."""

    dies: list[DieRepairInfo]
    total_dies: int
    repaired_die_count: int
    rblk_die_count: int
    mismatch_die_count: int
    elapsed_sec: float
    cancelled: bool = False
