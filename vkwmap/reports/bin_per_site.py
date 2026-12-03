"""ASCII Bin Summary per Site crosstab report (`BinSummaryPerSite.TXT`)."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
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


@dataclass(frozen=True, slots=True)
class PerSiteTestTimeMatrix:
    """Structured Site x Shot Total Test Time matrix extracted from site datalogs."""

    sites: list[int]
    shots: list[int]
    times: dict[tuple[int, int], float]
    site_totals: dict[int, float]
    shot_min: dict[int, float]
    shot_max: dict[int, float]
    shot_avg: dict[int, float]
    grand_max_sum: float
    global_min: float
    global_max: float
    unit: str = "s"
    source: str = "Total Test Time"


def build_test_time_matrix(
    sites: Sequence[int],
    site_shot_times: Mapping[int, Mapping[int, float]],
    *,
    unit: str = "s",
    source: str = "Total Test Time",
) -> PerSiteTestTimeMatrix:
    """Build a Site x Shot test-time matrix with per-shot and global summary stats."""
    all_sites = sorted({int(s) for s in sites} | {int(s) for s in site_shot_times.keys()})
    shots = sorted(
        {int(td) for shot_map in site_shot_times.values() for td in shot_map.keys()}
    )
    times: dict[tuple[int, int], float] = {}
    for s in all_sites:
        s_map = site_shot_times.get(s)
        if not s_map:
            continue
        for td, val in s_map.items():
            times[(s, int(td))] = float(val)

    if not shots or not times:
        return PerSiteTestTimeMatrix(
            sites=all_sites,
            shots=[],
            times={},
            site_totals={s: 0.0 for s in all_sites},
            shot_min={},
            shot_max={},
            shot_avg={},
            grand_max_sum=0.0,
            global_min=0.0,
            global_max=0.0,
            unit=unit,
            source=source,
        )

    # Keep sites ordered; if caller gave sites that have data or omitted them, keep consistent rows
    active_sites = [s for s in all_sites if any((s, td) in times for td in shots)] or all_sites
    site_totals = {
        s: sum(times[(s, td)] for td in shots if (s, td) in times) for s in active_sites
    }
    shot_min: dict[int, float] = {}
    shot_max: dict[int, float] = {}
    shot_avg: dict[int, float] = {}
    for td in shots:
        vals = [times[(s, td)] for s in active_sites if (s, td) in times]
        if vals:
            shot_min[td] = min(vals)
            shot_max[td] = max(vals)
            shot_avg[td] = sum(vals) / len(vals)

    all_vals = list(times.values())
    return PerSiteTestTimeMatrix(
        sites=active_sites,
        shots=shots,
        times=times,
        site_totals=site_totals,
        shot_min=shot_min,
        shot_max=shot_max,
        shot_avg=shot_avg,
        grand_max_sum=sum(shot_max.values()),
        global_min=min(all_vals),
        global_max=max(all_vals),
        unit=unit,
        source=source,
    )


def render_test_time_per_site(m: PerSiteTestTimeMatrix) -> str:
    """Render Site x Shot Total Test Time ASCII table with CRLF line endings."""
    sep = "+---------" + "+----------" * (len(m.shots) + 1) + "+"
    header_cols = "".join(f"| {f'Shot{td}':>8s} " for td in m.shots) + "|   Total  |"
    lines = [
        f"Total Test Time per Site ({m.unit}) [{m.source}]",
        sep,
        f"|Site\\Shot{header_cols}",
        sep,
    ]
    for site in m.sites:
        cells = "".join(
            f"| {m.times[(site, td)]:8.1f} " if (site, td) in m.times else "|        - "
            for td in m.shots
        )
        lines.append(f"| {f'Site{site}':>7s} {cells}| {m.site_totals.get(site, 0.0):8.1f} |")
    lines.append(sep)
    max_cells = "".join(
        f"| {m.shot_max[td]:8.1f} " if td in m.shot_max else "|        - " for td in m.shots
    )
    lines.append(f"| {'Max':>7s} {max_cells}| {m.grand_max_sum:8.1f} |")
    avg_cells = "".join(
        f"| {m.shot_avg[td]:8.1f} " if td in m.shot_avg else "|        - " for td in m.shots
    )
    avg_sum = sum(m.shot_avg.values())
    lines.append(f"| {'Avg':>7s} {avg_cells}| {avg_sum:8.1f} |")
    lines.append(sep)
    return "\r\n".join(lines) + "\r\n"
