"""Unit and differential tests for T5830 `.wmd` parser and format registry."""

from __future__ import annotations

from pathlib import Path

import pytest

from vkwmap.core.model import GridSpec
from vkwmap.parsers.registry import load_wafer_map
from vkwmap.reports.csv_export import render_csv_map


def test_synthetic_wmd_compat_and_full_counts(synthetic_wmd: Path) -> None:
    wm_compat = load_wafer_map(synthetic_wmd, mode="compat")
    assert wm_compat.window_title() == (
        "ADV_WMap  Lot#:SAMPLE_LOT01  Wafer#:01  Program:DEMO_PROG.PRO"
    )
    assert wm_compat.grid == GridSpec(xorg=9, yorg=9, xsize=42, ysize=62)
    assert (wm_compat.grid.xmin, wm_compat.grid.xmax) == (9, 50)
    assert (wm_compat.grid.ymin, wm_compat.grid.ymax) == (9, 70)
    assert len(wm_compat.visible_dies(require_bin=True)) == 25
    assert wm_compat.compat_excluded_count() == 2

    wm_full = wm_compat.with_mode("full")
    assert wm_full.mode == "full"
    assert wm_full.grid == GridSpec(xorg=9, yorg=9, xsize=48, ysize=68)
    assert len(wm_full.visible_dies(require_bin=True)) == 27
    assert wm_full.compat_excluded_count() == 2


@pytest.mark.parametrize(
    ("name", "dies", "expected_grid"),
    [
        (
            "case_x_upper.wmd",
            [
                (10, 10, 1, 1, 1, 1, 1, 0, 0),
                (30, 40, 1, 1, 1, 2, 2, 0, 0),
                (31, 40, 0, None, 1, 3, 3, 0, 0),
                (80, 40, 1, 1, 1, 4, 4, 0, 0),
            ],
            GridSpec(xorg=9, yorg=9, xsize=23, ysize=33),
        ),
        (
            "case_y_lower.wmd",
            [
                (10, 25, 1, 1, 1, 1, 1, 0, 0),
                (30, 50, 1, 1, 1, 2, 2, 0, 0),
                (30, 12, 0, None, 1, 3, 3, 0, 0),
                (30, 5, 1, 1, 1, 4, 4, 0, 0),
            ],
            GridSpec(xorg=9, yorg=24, xsize=23, ysize=28),
        ),
        (
            "case_x_lower.wmd",
            [
                (20, 10, 1, 1, 1, 1, 1, 0, 0),
                (40, 30, 1, 1, 1, 2, 2, 0, 0),
                (8, 15, 0, None, 1, 3, 3, 0, 0),
                (3, 15, 1, 1, 1, 4, 4, 0, 0),
            ],
            GridSpec(xorg=19, yorg=9, xsize=23, ysize=23),
        ),
    ],
)
def test_differential_compat_grid_cutoff(make_wmd_file, name: str, dies, expected_grid: GridSpec) -> None:
    wmd = make_wmd_file(name, dies)
    wm = load_wafer_map(wmd, mode="compat")
    assert wm.grid == expected_grid
    csv_lines = render_csv_map(wm).splitlines()
    assert len(csv_lines) == expected_grid.ysize + 2
    assert csv_lines[0].startswith(f",x{expected_grid.xmin},")
    assert csv_lines[0].endswith(f",x{expected_grid.xmax}")


def test_array_too_large_guard(make_wmd_file) -> None:
    wmd = make_wmd_file(
        "too_large.wmd",
        [
            (0, 0, 1, 1, 1, 1, 1, 0, 0),
            (2000, 2000, 1, 1, 1, 2, 2, 0, 0),
        ],
    )
    with pytest.raises(ValueError, match="Array too large"):
        load_wafer_map(wmd, mode="compat")


@pytest.mark.parametrize(
    "filename",
    ["WM001.DAT", "RM001.DAT", "RB001.DAT", "WAFERMAP.BIN", "sample.xml"],
)
def test_stub_formats_raise_not_implemented(tmp_path: Path, filename: str) -> None:
    p = tmp_path / filename
    p.write_bytes(b"stub")
    with pytest.raises(NotImplementedError):
        load_wafer_map(p)


def test_optional_real_wmd_compat_and_full(real_wmd_path: Path | None) -> None:
    if real_wmd_path is None:
        pytest.skip("Set VKWMAP_REAL_WMD to run real-wafer parser checks.")
    wm_compat = load_wafer_map(real_wmd_path, mode="compat")
    wm_full = wm_compat.with_mode("full")
    assert len(wm_full.visible_dies(require_bin=True)) >= len(
        wm_compat.visible_dies(require_bin=True)
    )
    assert wm_compat.compat_excluded_count() == (
        len(wm_full.visible_dies(require_bin=True)) - len(wm_compat.visible_dies(require_bin=True))
    )
