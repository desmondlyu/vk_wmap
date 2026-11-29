"""Report tests for BinSummary, PerSite, CSV, HTML, HTML w/Log, and optional golden checks."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from vkwmap.parsers.registry import load_wafer_map
from vkwmap.reports.bin_per_site import compute_bin_per_site, render_bin_per_site
from vkwmap.reports.bin_summary import render_bin_summary
from vkwmap.reports.csv_export import render_csv_map
from vkwmap.reports.html_export import render_html_map, write_html_map_with_log
from vkwmap.reports.naming import default_csv_name, default_html_name

_TD_CELL_RE = re.compile(
    r"<td bgcolor=(#[0-9a-fA-F]{6})><font color=(#[0-9a-fA-F]{6})>([^<]*)</font></td>"
)


def test_synthetic_bin_summary_and_csv(synthetic_wmd: Path) -> None:
    wm = load_wafer_map(synthetic_wmd, mode="compat")
    summary = render_bin_summary(wm)
    assert "\r\n" in summary
    lines = [l for l in summary.splitlines() if l.strip()]
    assert lines[0] == "Categories"
    assert "Total :      25" in lines[-1]

    csv_text = render_csv_map(wm)
    assert "\r\n" in csv_text
    csv_lines = csv_text.splitlines()
    assert len(csv_lines) == wm.grid.ysize + 2
    assert csv_lines[0] == csv_lines[-1]
    assert csv_lines[0].startswith(",x9,")
    assert csv_lines[0].endswith(",x50")
    assert csv_lines[1].startswith("y9,")
    assert csv_lines[1].endswith(",y9")


def test_synthetic_html_colors_and_bars(synthetic_wmd: Path) -> None:
    wm = load_wafer_map(synthetic_wmd, mode="compat")
    html_text = render_html_map(
        wm, title_name=default_html_name(wm, with_log=False), with_log=False
    )
    assert "\r\n" in html_text
    assert "Lot Number: SAMPLE_LOT01<br>" in html_text
    assert "Wafer Number: 01<br>" in html_text
    assert "<caption>Categories</caption>" in html_text

    cells = _TD_CELL_RE.findall(html_text)
    assert len(cells) == wm.grid.xsize * wm.grid.ysize
    assert ("#e3e3e3", "#080000", "") in cells
    assert ("#00ff00", "#000000", "1") in cells
    assert ("#00ff00", "#000000", "254") in cells
    assert ("#ffffff", "#ff00ff", "176") in cells
    assert "Total Die=25" in html_text


def test_bin_per_site_totals_and_html_w_log(synthetic_wmd: Path, tmp_path: Path) -> None:
    wm = load_wafer_map(synthetic_wmd, mode="compat")
    matrix = compute_bin_per_site(wm)
    assert matrix.sites == [1, 2]
    assert matrix.grand_total == 25
    assert 1 in matrix.pass_bins
    assert sum(matrix.site_totals.values()) == 25
    assert sum(matrix.bin_totals.values()) == 25

    per_site_txt = render_bin_per_site(wm)
    last_data_line = [l for l in per_site_txt.splitlines() if l.startswith("|   Total")][0]
    grand_total = int(last_data_line.strip("|").split("|")[-1].strip())
    assert grand_total == 25

    out_html = tmp_path / "VKMAP_LOG_test.html"
    write_html_map_with_log(
        wm,
        out_html,
        extract_fn=lambda d: f"T:{d.sysdut:04d}:{d.x:04d},{d.y:04d}:{d.shot + 1:03d}:OK",
        max_dies=5,
    )
    content = out_html.read_text(encoding="utf-8")
    assert "<h4>Per Die Datalog</h4>" in content
    assert "<a href=#X" in content
    assert "<a name=X" in content
    assert "<PRE>" in content


def test_optional_real_golden_parity(
    real_wmd_path: Path | None, real_golden_dir: Path | None
) -> None:
    if real_wmd_path is None or real_golden_dir is None:
        pytest.skip("Set VKWMAP_REAL_WMD and VKWMAP_GOLDEN_DIR to run golden parity.")

    wm = load_wafer_map(real_wmd_path, mode="compat")

    golden_summary = real_golden_dir / "golden_BinSummary.txt"
    if golden_summary.is_file():
        gen_lines = [l for l in render_bin_summary(wm).splitlines() if l.strip()]
        gold_lines = [
            l for l in golden_summary.read_text(encoding="utf-8").splitlines() if l.strip()
        ]
        assert gen_lines == gold_lines

    golden_csv = real_golden_dir / "golden" / default_csv_name(wm)
    if golden_csv.is_file():
        assert render_csv_map(wm).encode("utf-8") == golden_csv.read_bytes()

    html_name = default_html_name(wm, with_log=False)
    golden_html = real_golden_dir / "golden" / html_name
    if golden_html.is_file():
        gen_html = render_html_map(wm, title_name=html_name, with_log=False)
        gold_bytes = golden_html.read_bytes()
        assert gen_html.encode("utf-8") == gold_bytes
        assert _TD_CELL_RE.findall(gen_html) == _TD_CELL_RE.findall(
            gold_bytes.decode("utf-8")
        )
