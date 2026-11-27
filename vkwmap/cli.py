"""CLI entrypoints for batch report generation, datalog extraction, and GUI launch."""

from __future__ import annotations

import argparse
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Sequence

from .core.model import BinType, Die, RangeMode
from .datalog.index import DatalogStore
from .parsers.registry import load_wafer_map
from .reports.bin_per_site import render_bin_per_site, write_bin_per_site
from .reports.bin_summary import render_bin_summary, write_bin_summary
from .reports.csv_export import write_csv_map
from .reports.html_export import write_html_map, write_html_map_with_log
from .reports.naming import default_csv_name, default_html_name


def _run_report(args: argparse.Namespace) -> int:
    wmd_path = Path(args.wmd)
    mode: RangeMode = args.mode
    wm = load_wafer_map(wmd_path, mode=mode)
    out_dir = Path(args.out_dir) if args.out_dir else None

    if args.summary:
        text = render_bin_summary(wm, BinType.DATA_BIN)
        sys.stdout.write(text.replace("\r\n", "\n"))
        if out_dir is not None:
            p = write_bin_summary(wm, out_dir / "BinSummary.TXT")
            print(f"[wrote] {p}", file=sys.stderr)

    if args.per_site:
        text = render_bin_per_site(wm, BinType.DATA_BIN)
        if out_dir is not None:
            p = write_bin_per_site(wm, out_dir / "BinSummaryPerSite.TXT")
            print(f"[wrote] {p}", file=sys.stderr)
        else:
            sys.stdout.write(text.replace("\r\n", "\n"))

    if args.csv:
        target_dir = out_dir if out_dir is not None else Path.cwd()
        p = write_csv_map(wm, target_dir / default_csv_name(wm))
        print(f"[wrote] {p}", file=sys.stderr)

    if args.html:
        target_dir = out_dir if out_dir is not None else Path.cwd()
        p = write_html_map(wm, target_dir / default_html_name(wm, with_log=False))
        print(f"[wrote] {p}", file=sys.stderr)

    if args.html_log:
        target_dir = out_dir if out_dir is not None else Path.cwd()
        store = DatalogStore(search_dir=wmd_path.parent, lot=wm.lot)
        max_dies = args.max_log_dies if args.max_log_dies > 0 else None

        def extract_one(d: Die) -> str:
            return store.extract_die(d.site, d.sysdut, d.x, d.y, d.shot).text

        p = write_html_map_with_log(
            wm,
            target_dir / default_html_name(wm, with_log=True),
            extract_fn=extract_one,
            max_dies=max_dies,
        )
        print(f"[wrote] {p}", file=sys.stderr)

    return 0


def _run_datalog(args: argparse.Namespace) -> int:
    wmd_path = Path(args.wmd)
    wm = load_wafer_map(wmd_path, mode=args.mode)
    store = DatalogStore(search_dir=wmd_path.parent, lot=wm.lot)

    if args.index_all:
        tracemalloc.start()
        t0 = time.perf_counter()
        indices = store.index_all_sites()
        dt = time.perf_counter() - t0
        curr, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        total_bytes = sum(idx.file_size for idx in indices.values())
        print(
            f"Indexed {len(indices)} site files ({total_bytes / (1024**3):.2f} GiB) "
            f"in {dt:.3f}s; tracemalloc curr={curr / (1024**2):.2f} MiB, peak={peak / (1024**2):.2f} MiB"
        )

    if args.x is not None and args.y is not None:
        die = wm.die_at(args.x, args.y)
        site = args.site if args.site is not None else (die.site if die else None)
        sysdut = args.sysdut if args.sysdut is not None else (die.sysdut if die else None)
        shot = args.shot if args.shot is not None else (die.shot if die else None)
        if site is None or sysdut is None or shot is None:
            raise SystemExit("Must specify --site/--sysdut/--shot when (x,y) is not in wmd.")
        res = store.extract_die(
            site,
            sysdut,
            args.x,
            args.y,
            shot,
            include_shot_headers=args.include_headers,
            strip_prefix=args.strip_prefix,
        )
        if args.out:
            Path(args.out).write_text(res.text + "\n", encoding="utf-8")
            print(f"[wrote] {args.out} ({len(res.lines)} lines in {res.elapsed_sec:.3f}s)")
        else:
            print(res.window_title())
            print(res.text)
    return 0


def _run_qt_gui(wmd_path: Path | None, mode: RangeMode = "compat") -> int:
    from PySide6.QtWidgets import QApplication

    from .ui.main_window import MainWindow

    app = QApplication(sys.argv[:1])
    win = MainWindow(initial_file=wmd_path, mode=mode)
    win.show()
    return app.exec()


def _run_gui(wmd_path: Path | None, mode: RangeMode = "compat") -> int:
    return _run_qt_gui(wmd_path, mode=mode)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vkwmap", description="VK_WMap Python Rebuild")
    sub = parser.add_subparsers(dest="command", required=True)

    p_rep = sub.add_parser("report", help="Generate wafer map summaries, CSV, or HTML reports")
    p_rep.add_argument("wmd", help="Path to T5830 .wmd file")
    p_rep.add_argument("--mode", choices=("compat", "full"), default="compat")
    p_rep.add_argument("--summary", action="store_true", help="Print / write BinSummary.TXT")
    p_rep.add_argument("--per-site", action="store_true", help="Print / write BinSummaryPerSite.TXT")
    p_rep.add_argument("--csv", action="store_true", help="Write CSV wafer map")
    p_rep.add_argument("--html", action="store_true", help="Write HTML wafer map")
    p_rep.add_argument("--html-log", action="store_true", help="Write HTML wafer map w/Log")
    p_rep.add_argument("--max-log-dies", type=int, default=50, help="Max dies for --html-log (0=all)")
    p_rep.add_argument("--out-dir", default=None, help="Output directory")

    p_dlg = sub.add_parser("datalog", help="Index site datalogs or extract a single die datalog")
    p_dlg.add_argument("wmd", help="Path to T5830 .wmd file")
    p_dlg.add_argument("--mode", choices=("compat", "full"), default="compat")
    p_dlg.add_argument("--index-all", action="store_true", help="Index all site datalog files")
    p_dlg.add_argument("--site", type=int, default=None)
    p_dlg.add_argument("--sysdut", type=int, default=None)
    p_dlg.add_argument("--x", type=int, default=None)
    p_dlg.add_argument("--y", type=int, default=None)
    p_dlg.add_argument("--shot", type=int, default=None)
    p_dlg.add_argument("--include-headers", action="store_true")
    p_dlg.add_argument("--strip-prefix", action="store_true")
    p_dlg.add_argument("--out", default=None)

    p_gui = sub.add_parser("gui", help="Launch PySide6 desktop GUI")
    p_gui.add_argument("wmd", nargs="?", default=None, help="Optional .wmd file to load")
    p_gui.add_argument("--mode", choices=("compat", "full"), default="compat")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if not args_list:
        return _run_gui(None, mode="compat")

    first = args_list[0]
    if first not in ("report", "datalog", "gui", "-h", "--help"):
        return _run_gui(Path(first), mode="compat")

    parser = build_parser()
    ns = parser.parse_args(args_list)
    if ns.command == "report":
        return _run_report(ns)
    if ns.command == "datalog":
        return _run_datalog(ns)
    if ns.command == "gui":
        return _run_gui(
            Path(ns.wmd) if ns.wmd else None,
            mode=ns.mode,
        )
    return 1
