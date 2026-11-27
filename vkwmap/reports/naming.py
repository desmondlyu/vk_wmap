"""Default report filename construction and illegal character sanitization."""

from __future__ import annotations

from ..core.model import BinType, WaferMap

ILLEGAL_FILENAME_CHARS = ' .\\/:*?"<>|'


def sanitize_token(token: str) -> str:
    """Replace characters disallowed in VK_WMap report filenames with '_'."""
    out = []
    for ch in token:
        out.append("_" if ch in ILLEGAL_FILENAME_CHARS else ch)
    return "".join(out)


def default_csv_name(wm: WaferMap, bin_type: BinType = BinType.DATA_BIN) -> str:
    """Return default CSV name matching `VKMAP_%s_%s_SORT%d_%s.CSV`."""
    return (
        f"VKMAP_{sanitize_token(wm.lot)}_{sanitize_token(wm.wafer)}"
        f"_SORT{wm.sort}_{sanitize_token(wm.bin_type_label(bin_type))}.CSV"
    )


def default_html_name(
    wm: WaferMap,
    bin_type: BinType = BinType.DATA_BIN,
    *,
    with_log: bool = False,
) -> str:
    """Return default HTML name matching `VKMAP[_LOG]_%s_%s_SORT%d_%s.html`."""
    prefix = "VKMAP_LOG_" if with_log else "VKMAP_"
    return (
        f"{prefix}{sanitize_token(wm.lot)}_{sanitize_token(wm.wafer)}"
        f"_SORT{wm.sort}_{sanitize_token(wm.bin_type_label(bin_type))}.html"
    )
