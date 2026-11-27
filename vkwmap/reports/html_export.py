"""HTML wafer map export (standard + w/Log) matching golden `VKMAP_*.html`."""

from __future__ import annotations

import html
from collections import Counter
from pathlib import Path
from typing import Callable

from ..core.colors import ColorScheme, DEFAULT_COLORS
from ..core.model import BinType, Die, WaferMap
from .bin_summary import compute_bin_counts


def render_html_map(
    wm: WaferMap,
    *,
    title_name: str,
    bin_type: BinType = BinType.DATA_BIN,
    colors: ColorScheme = DEFAULT_COLORS,
    with_log: bool = False,
    log_sections: list[tuple[Die, str]] | None = None,
) -> str:
    """Render HTML wafer map; matches golden HTML byte-for-byte when `with_log=False`."""
    g = wm.grid
    xs = list(range(g.xorg, g.xorg + g.xsize))
    ys = list(range(g.yorg, g.yorg + g.ysize))
    bin_label = wm.bin_type_label(bin_type)
    kw_vals = wm.keyword_values

    parts: list[str] = [
        f"<html>\r\n<head>\r\n<title>{html.escape(title_name)}</title>\r\n</head>\r\n<body>\r\n",
        f"Lot Number: {html.escape(wm.lot)}<br>\r\n",
        f"Wafer Number: {html.escape(wm.wafer)}<br>\r\n",
        f"Sort Flow: {wm.sort}<br>\r\n",
        f"Device Type: {html.escape(wm.device)}<br>\r\n",
        f"<table cellspacing=0 border=2>\r\n<caption>{html.escape(bin_label)}</caption>\r\n",
    ]

    x_hdr = (
        "<tr align=center valign=center><td></td>"
        + "".join(f"<td>x{x:02d}</td>" for x in xs)
        + "<td></td></tr>\r\n"
    )
    parts.append(x_hdr)

    log_anchor_coords: set[tuple[int, int]] = set()
    if with_log and log_sections is not None:
        log_anchor_coords = {(d.x, d.y) for d, _ in log_sections}

    for y in ys:
        row = [f"<tr align=center valign=center><td>y{y:02d}</td>"]
        for x in xs:
            d = wm.die_at(x, y)
            bg, fg = colors.cell_colors(d)
            val = "" if d is None else d.value_for_bin_type(bin_type, kw_vals)
            if with_log and val != "" and (not log_anchor_coords or (x, y) in log_anchor_coords):
                anchor = f"X{x}Y{y}"
                row.append(
                    f"<td bgcolor={bg}><font color={fg}><a href=#{anchor}>{html.escape(val)}</a></font></td>"
                )
            else:
                row.append(f"<td bgcolor={bg}><font color={fg}>{html.escape(val)}</font></td>")
        row.append(f"<td>y{y:02d}</td></tr>\r\n")
        parts.append("".join(row))

    parts.append(x_hdr)
    parts.append("</table>\r\n<br><br>\r\n")

    # Bin Report bar table
    counts, pass_flags = compute_bin_counts(wm, bin_type)
    if counts:
        total = sum(counts.values())
        parts.append(
            f"<table cellspacing=0 border=2 width=80% bgcolor=#e3e3e3>"
            f"<caption><h4>Bin Report of {html.escape(bin_label)}, Total Die={total}<h4></caption>\r\n"
        )
        for b in sorted(counts):
            cnt = counts[b]
            pct = cnt * 100.0 / total if total > 0 else 0.0
            bar_color = colors.bin_bar_color(pass_flags.get(b, False), b)
            parts.append(f"<tr align=left valign=center><td>Bin{b:3d}, count={cnt:4d}, percentage={pct:6.2f}%\r\n")
            parts.append(f"<hr size=20 width={pct:.2f}% align=left color={bar_color}>\r\n")
            parts.append("</td></tr>")
        parts.append("</table>\r\n")
    else:
        # Fallback for non-numeric bin types such as Keyword
        str_counts: Counter[str] = Counter()
        for d in wm.visible_dies():
            s = d.value_for_bin_type(bin_type, kw_vals)
            if s != "":
                str_counts[s] += 1
        total = sum(str_counts.values())
        parts.append(
            f"<table cellspacing=0 border=2 width=80% bgcolor=#e3e3e3>"
            f"<caption><h4>Bin Report of {html.escape(bin_label)}, Total Die={total}<h4></caption>\r\n"
        )
        for val, cnt in sorted(str_counts.items()):
            pct = cnt * 100.0 / total if total > 0 else 0.0
            parts.append(
                f"<tr align=left valign=center><td>{html.escape(val)}, count={cnt:4d}, percentage={pct:6.2f}%\r\n"
                f"<hr size=20 width={pct:.2f}% align=left color=#ffffff>\r\n"
                f"</td></tr>"
            )
        parts.append("</table>\r\n")

    parts.append("<hr width=100%>\r\n")

    if with_log:
        parts.append("<h4>Per Die Datalog</h4>\r\n")
        parts.append('<font face="Times New Roman" size=2>\r\n')
        for d, log_text in (log_sections or []):
            anchor = f"X{d.x}Y{d.y}"
            parts.append("<br><br><hr width=100% size=10 color=red>\r\n")
            parts.append(
                f"<a name={anchor}><font color=blue><b>$ X={d.x}, Y={d.y}</b></font></a>\r\n"
            )
            parts.append(f"<PRE>{html.escape(log_text)}</PRE>\r\n")
        parts.append("</font>\r\n")

    parts.append("</body>\r\n</html>\r\n")
    return "".join(parts)


def write_html_map(
    wm: WaferMap,
    out_path: str | Path,
    *,
    bin_type: BinType = BinType.DATA_BIN,
    colors: ColorScheme = DEFAULT_COLORS,
) -> Path:
    """Write standard HTML wafer map to `out_path` using CRLF bytes."""
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    content = render_html_map(
        wm,
        title_name=p.name,
        bin_type=bin_type,
        colors=colors,
        with_log=False,
    )
    p.write_bytes(content.encode("utf-8"))
    return p


def write_html_map_with_log(
    wm: WaferMap,
    out_path: str | Path,
    *,
    extract_fn: Callable[[Die], str],
    bin_type: BinType = BinType.DATA_BIN,
    colors: ColorScheme = DEFAULT_COLORS,
    max_dies: int | None = None,
    progress_cb: Callable[[int, int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> Path | None:
    """Write HTML wafer map with Per Die Datalog anchors and `<PRE>` sections."""
    p = Path(out_path)
    target_dies = wm.visible_dies(require_bin=True)
    if max_dies is not None and max_dies > 0:
        target_dies = target_dies[:max_dies]

    sections: list[tuple[Die, str]] = []
    total = len(target_dies)
    for idx, d in enumerate(target_dies, 1):
        if cancel_check is not None and cancel_check():
            return None
        sections.append((d, extract_fn(d)))
        if progress_cb is not None:
            progress_cb(idx, total)

    if cancel_check is not None and cancel_check():
        return None

    content = render_html_map(
        wm,
        title_name=p.name,
        bin_type=bin_type,
        colors=colors,
        with_log=True,
        log_sections=sections,
    )
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content.encode("utf-8"))
    return p
