"""CSV wafer map export matching golden `VKMAP_*.CSV` byte-for-byte."""

from __future__ import annotations

from pathlib import Path

from ..core.model import BinType, WaferMap


def render_csv_map(wm: WaferMap, bin_type: BinType = BinType.DATA_BIN) -> str:
    """Render wafer grid CSV with CRLF endings and top/bottom X headers."""
    g = wm.grid
    xs = range(g.xorg, g.xorg + g.xsize)
    ys = range(g.yorg, g.yorg + g.ysize)
    kw_vals = wm.keyword_values

    header = "," + ",".join(f"x{x}" for x in xs)
    lines = [header]
    for y in ys:
        row = [f"y{y}"]
        for x in xs:
            d = wm.die_at(x, y)
            row.append("" if d is None else d.value_for_bin_type(bin_type, kw_vals))
        row.append(f"y{y}")
        lines.append(",".join(row))
    lines.append(header)
    return "\r\n".join(lines) + "\r\n"


def write_csv_map(
    wm: WaferMap,
    out_path: str | Path,
    bin_type: BinType = BinType.DATA_BIN,
) -> Path:
    """Write wafer map CSV as raw CRLF bytes."""
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(render_csv_map(wm, bin_type).encode("utf-8"))
    return p
