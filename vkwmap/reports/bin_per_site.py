"""ASCII Bin Summary per Site crosstab report (`BinSummaryPerSite.TXT`)."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from ..core.model import BinType, WaferMap


@dataclass(frozen=True, slots=True)
class PerSiteBinMatrix:
    """Structured Site x Bin crosstab data for ASCII reports and heatmap UI."""

    label: str
    sites: list[int]
    bins: list[int]
    counts: dict[tuple[int, int], int]
    site_totals: dict[int, int]
    bin_totals: dict[int, int]
    grand_total: int
    pass_bins: frozenset[int]


def compute_bin_per_site(
    wm: WaferMap, bin_type: BinType = BinType.DATA_BIN
) -> PerSiteBinMatrix:
    """Aggregate visible die counts by `(site, bin)` plus totals and pass flags."""
    site_bin_counts: dict[int, Counter[int]] = defaultdict(Counter)
    bin_totals: Counter[int] = Counter()
    pass_bins: set[int] = set()
    for d in wm.visible_dies():
        val = d.numeric_value_for_bin_type(bin_type)
        if val is None:
            continue
        site_bin_counts[d.site][val] += 1
        bin_totals[val] += 1
        if d.testresult == 1:
            pass_bins.add(val)

    sites = sorted(site_bin_counts.keys())
    bins = sorted(bin_totals.keys())
    counts: dict[tuple[int, int], int] = {
        (site, b): cnt
        for site, row_counts in site_bin_counts.items()
        for b, cnt in row_counts.items()
    }
    site_totals = {site: sum(site_bin_counts[site].values()) for site in sites}
    bin_totals_dict = {b: bin_totals[b] for b in bins}
    return PerSiteBinMatrix(
        label=wm.bin_type_label(bin_type),
        sites=sites,
        bins=bins,
        counts=counts,
        site_totals=site_totals,
        bin_totals=bin_totals_dict,
        grand_total=sum(bin_totals_dict.values()),
        pass_bins=frozenset(pass_bins),
    )


def render_bin_per_site(wm: WaferMap, bin_type: BinType = BinType.DATA_BIN) -> str:
    """Render Site x Bin crosstab ASCII table using VK_WMap column widths."""
    m = compute_bin_per_site(wm, bin_type)
    sep = "+---------" + "+--------" * (len(m.bins) + 1) + "+"
    header_cols = "".join(f"| {f'Bin{b}':>6s} " for b in m.bins) + "|  Total |"
    lines = [
        f"{m.label} - Bin Summary per Site",
        sep,
        f"|Site\\BIN {header_cols}",
        sep,
    ]

    for site in m.sites:
        cells = "".join(f"| {m.counts.get((site, b), 0):6d} " for b in m.bins)
        lines.append(f"| {f'Site{site}':>7s} {cells}| {m.site_totals.get(site, 0):6d} |")

    lines.append(sep)
    total_cells = "".join(f"| {m.bin_totals.get(b, 0):6d} " for b in m.bins)
    lines.append(f"| {'Total':>7s} {total_cells}| {m.grand_total:6d} |")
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
