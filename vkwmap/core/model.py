"""WaferMap, Die, GridSpec, and BinType domain definitions."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Literal

RangeMode = Literal["compat", "full"]


class BinType(str, Enum):
    """Display / report bin field modes matching original menu 131."""

    DATA_BIN = "data_bin"
    ALT1 = "alt1"
    ALT2 = "alt2"
    ALT3 = "alt3"
    ALT4 = "alt4"
    REJECT = "reject"
    MODE = "mode"
    LEGAL_OPEN = "legal_open"
    SITE = "site"
    DLOG_PTR = "dlog_ptr"
    KEYWORD = "keyword"

    @property
    def menu_label(self) -> str:
        labels = {
            BinType.DATA_BIN: "Data Bin",
            BinType.ALT1: "Alt 1 Bin",
            BinType.ALT2: "Alt 2 Bin",
            BinType.ALT3: "Alt 3 Bin",
            BinType.ALT4: "Alt 4 Bin",
            BinType.REJECT: "Reject",
            BinType.MODE: "Mode",
            BinType.LEGAL_OPEN: "Legal Open",
            BinType.SITE: "Site",
            BinType.DLOG_PTR: "Dlog ptr",
            BinType.KEYWORD: "Keyword",
        }
        return labels[self]


@dataclass(slots=True, frozen=True)
class GridSpec:
    """2D coordinate bounding box of a wafer grid."""

    xorg: int
    yorg: int
    xsize: int
    ysize: int

    @property
    def xmin(self) -> int:
        return self.xorg

    @property
    def xmax(self) -> int:
        return self.xorg + self.xsize - 1

    @property
    def ymin(self) -> int:
        return self.yorg

    @property
    def ymax(self) -> int:
        return self.yorg + self.ysize - 1

    def contains(self, x: int, y: int) -> bool:
        """Return True if (x, y) falls inside [xorg, xorg+xsize) x [yorg, yorg+ysize)."""
        return (
            self.xorg <= x < self.xorg + self.xsize
            and self.yorg <= y < self.yorg + self.ysize
        )


@dataclass(slots=True)
class Die:
    """Single die record parsed from a wafer map file."""

    x: int
    y: int
    bin: int | None
    testresult: int
    site: int
    sitedut: int
    sysdut: int
    shot: int
    order: int
    sort: int = 0
    userdata: dict[str, str] = field(default_factory=dict)
    alt: tuple[int | None, int | None, int | None, int | None] = (
        None,
        None,
        None,
        None,
    )
    reject: int | None = None
    mode: int | None = None
    legal: int | None = None
    dlog_offset: int | None = None

    def numeric_value_for_bin_type(self, bin_type: BinType) -> int | None:
        """Return integer value for bin types that support numeric filtering/reporting."""
        if bin_type == BinType.DATA_BIN:
            return self.bin
        if bin_type == BinType.ALT1:
            return self.alt[0]
        if bin_type == BinType.ALT2:
            return self.alt[1]
        if bin_type == BinType.ALT3:
            return self.alt[2]
        if bin_type == BinType.ALT4:
            return self.alt[3]
        if bin_type == BinType.REJECT:
            return self.reject
        if bin_type == BinType.MODE:
            return self.mode
        if bin_type == BinType.LEGAL_OPEN:
            return self.legal
        if bin_type == BinType.SITE:
            return self.site if self.bin is not None else None
        return None

    def value_for_bin_type(
        self,
        bin_type: BinType,
        keyword_values: dict[tuple[int, int], str] | None = None,
    ) -> str:
        """Return display string for the requested BinType."""
        if bin_type == BinType.DLOG_PTR:
            if self.dlog_offset is not None:
                return hex(self.dlog_offset)
            return f"{self.sysdut}:{self.shot + 1}" if self.bin is not None else ""
        if bin_type == BinType.KEYWORD:
            return keyword_values.get((self.x, self.y), "") if keyword_values else ""
        val = self.numeric_value_for_bin_type(bin_type)
        return "" if val is None else str(val)


@dataclass
class WaferMap:
    """Loaded wafer map with both compat and full grid definitions."""

    source: Path
    fmt: str
    lot: str
    wafer: str
    program: str
    sort: int
    device: str
    start: datetime | None
    end: datetime | None
    grid: GridSpec
    compat_grid: GridSpec
    full_grid: GridSpec
    mode: RangeMode
    dies: list[Die]
    revision: str = ""
    stationno: int = 0
    oriflaangle: int = 0
    waferid: str = ""
    shotcount: int = 0
    maxstndut: int = 0
    default_bin_type_name: str = "Categories"
    keyword_values: dict[tuple[int, int], str] = field(default_factory=dict)
    _coord_map: dict[tuple[int, int], Die] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._coord_map = {(d.x, d.y): d for d in self.dies}

    def die_at(self, x: int, y: int) -> Die | None:
        """Return Die at wafer coordinates (x, y) in O(1), or None."""
        return self._coord_map.get((x, y))

    def window_title(self) -> str:
        """Format window title matching VK_WMap.exe (`ADV_WMap  Lot#:%s  Wafer#:%2.2s  Program:%s`)."""
        return f"ADV_WMap  Lot#:{self.lot}  Wafer#:{self.wafer[:2]}  Program:{self.program}"

    def visible_dies(self, *, require_bin: bool = False) -> list[Die]:
        """Return dies falling within the active grid."""
        g = self.grid
        if require_bin:
            return [d for d in self.dies if g.contains(d.x, d.y) and d.bin is not None]
        return [d for d in self.dies if g.contains(d.x, d.y)]

    def compat_excluded_count(self) -> int:
        """Count binned dies excluded by the original compat grid."""
        cg = self.compat_grid
        return sum(1 for d in self.dies if d.bin is not None and not cg.contains(d.x, d.y))

    def with_mode(self, mode: RangeMode) -> WaferMap:
        """Return a shallow view switching active mode and grid without reparsing."""
        new_grid = self.compat_grid if mode == "compat" else self.full_grid
        return replace(self, mode=mode, grid=new_grid)

    def bin_type_label(self, bin_type: BinType) -> str:
        """Return display/report caption for the specified bin type."""
        if bin_type == BinType.DATA_BIN:
            return self.default_bin_type_name
        return bin_type.menu_label
