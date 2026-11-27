"""ASCII Bin Summary per Site crosstab report (`BinSummaryPerSite.TXT`)."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path

from ..core.model import BinType, WaferMap


def render_bin_per_site(wm: WaferMap, bin_type: BinType = BinType.DATA_BIN) -> str:
    """Render Site x Bin crosstab ASCII table using VK_WMap column widths."""
    site_bin_counts: dict[int, Counter[int]] = defaultdict(Counter)
    bin_totals: Counter[int] = Counter()
    for d in wm.visible_dies():
        val = d.numeric_value_for_bin_type(bin_type)
        if val is None:
            continue
        site_bin_counts[d.site][val] += 1
        bin_totals[val] += 1

    sites = sorted(site_bin_counts.keys())
    bins = sorted(bin_totals.keys())
    label = wm.bin_type_label(bin_type)

    sep = "+---------" + "+--------" * (len(bins) + 1) + "+"
    header_cols = "".join(f"| {f'Bin{b}':>6s} " for b in bins) + "|  Total |"
    lines = [
        f"{label} - Bin Summary per Site",
        sep,
        f"|Site\\BIN {header_cols}",
        sep,
    ]

    grand_total = 0
    for site in sites:
        row_total = sum(site_bin_counts[site].values())
        grand_total += row_total
        cells = "".join(f"| {site_bin_counts[site].get(b, 0):6d} " for b in bins)
        lines.append(f"| {f'Site{site}':>7s} {cells}| {row_total:6d} |")

    lines.append(sep)
    total_cells = "".join(f"| {bin_totals[b]:6d} " for b in bins)
    lines.append(f"| {'Total':>7s} {total_cells}| {grand_total:6d} |")
    lines.append(sep)
    return "\r\n".join(lines) + "\r\n"


def write_bin_per_site(
    wm: WaferMap,
    out_path: str | Path,
    bin_type: BinType = BinType.DATA_BIN,
) -> Path:
    """Write BinSummaryPerSite.TXT with CRLF line endings."""
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(render_bin_per_site(wm, bin_type).encode("ascii", errors="replace"))
    return p
