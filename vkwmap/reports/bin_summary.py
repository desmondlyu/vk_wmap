"""ASCII Bin Summary report matching golden_BinSummary.txt."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from ..core.model import BinType, WaferMap


def compute_bin_counts(
    wm: WaferMap, bin_type: BinType = BinType.DATA_BIN
) -> tuple[Counter[int], dict[int, bool]]:
    """Count visible dies per integer bin and track whether any die is pass (testresult==1)."""
    counts: Counter[int] = Counter()
    pass_flags: dict[int, bool] = {}
    for d in wm.visible_dies():
        val = d.numeric_value_for_bin_type(bin_type)
        if val is None:
            continue
        counts[val] += 1
        if d.testresult == 1:
            pass_flags[val] = True
        elif val not in pass_flags:
            pass_flags[val] = False
    return counts, pass_flags


def render_bin_summary(wm: WaferMap, bin_type: BinType = BinType.DATA_BIN) -> str:
    """Render Bin Summary ASCII table with CRLF line endings."""
    counts, _ = compute_bin_counts(wm, bin_type)
    sorted_bins = sorted(counts.keys())
    total = sum(counts.values())
    width = max(9, max((len(str(b)) for b in sorted_bins), default=9))
    sep = f"+-{'-' * width}-+---------+---------+"
    title = wm.bin_type_label(bin_type)

    lines = [
        title,
        sep,
        f"| Bin{' ' * (width - 3)} |   Count |     %   |",
        sep,
    ]
    for b in sorted_bins:
        cnt = counts[b]
        pct = (cnt * 100.0 / total) if total > 0 else 0.0
        lines.append(f"| {str(b):>{width}} | {cnt:7d} | {pct:6.2f}% |")
    lines.append(sep)
    lines.append(f"{' ' * (width - 3)}Total : {total:7d}")
    return "\r\n".join(lines) + "\r\n"


def write_bin_summary(
    wm: WaferMap,
    out_path: str | Path,
    bin_type: BinType = BinType.DATA_BIN,
) -> Path:
    """Write BinSummary.TXT in exact CRLF format."""
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(render_bin_summary(wm, bin_type).encode("ascii", errors="replace"))
    return p
