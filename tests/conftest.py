"""Shared synthetic fixtures and optional real-data hooks for VK_WMap tests."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Iterable

import pytest

ENV_REAL_WMD = "VKWMAP_REAL_WMD"
ENV_GOLDEN_DIR = "VKWMAP_GOLDEN_DIR"

SYNTH_LOT = "SAMPLE_LOT01"
SYNTH_WAFER = "01"
SYNTH_PROGRAM = "DEMO_PROG.PRO"

# (x, y, testresult, bin, site, sitedut, sysdut, shot, sort)
DieTuple = tuple[int, int, int, int | None, int, int, int, int, int]

# Compat region bounds: x in [10..49], y in [10..69] -> compat GridSpec(9, 9, 42, 62)
# Tested dies before first testresult=0: 25 dies (22 pass + 3 fail)
# Excluded after first testresult=0: 2 dies -> full GridSpec(9, 9, 48, 68)
SYNTH_COMPAT_DIES: list[DieTuple] = [
    (10, 10, 1, 1, 1, 1, 1, 0, 0),
    (49, 69, 1, 1, 1, 2, 2, 0, 0),
    (20, 20, 1, 1, 1, 3, 3, 0, 0),
    (21, 20, 1, 1, 1, 4, 4, 0, 0),
    (22, 20, 1, 2, 2, 1, 25, 0, 0),
    (23, 20, 1, 1, 2, 2, 26, 0, 0),
    (24, 20, 1, 254, 1, 5, 5, 0, 0),
    (20, 21, 1, 1, 1, 6, 6, 0, 0),
    (21, 21, 1, 1, 2, 3, 27, 0, 0),
    (22, 21, 2, 176, 1, 7, 7, 0, 0),
    (23, 21, 1, 1, 2, 4, 28, 0, 0),
    (24, 21, 1, 1, 1, 8, 8, 0, 0),
    (20, 22, 1, 1, 1, 1, 1, 1, 0),
    (21, 22, 1, 254, 2, 1, 25, 1, 0),
    (22, 22, 1, 1, 1, 2, 2, 1, 0),
    (23, 22, 2, 25, 2, 2, 26, 1, 0),
    (24, 22, 1, 1, 1, 3, 3, 1, 0),
    (20, 23, 1, 1, 1, 4, 4, 1, 0),
    (21, 23, 2, 96, 1, 5, 5, 1, 0),
    (22, 23, 1, 1, 2, 3, 27, 1, 0),
    (23, 23, 1, 2, 2, 4, 28, 1, 0),
    (24, 23, 1, 1, 1, 6, 6, 1, 0),
    (22, 24, 1, 1, 1, 7, 7, 1, 0),
    (23, 24, 1, 254, 2, 5, 29, 1, 0),
    (24, 24, 1, 1, 1, 8, 8, 1, 0),
]
SYNTH_UNTESTED_SENTINEL: DieTuple = (50, 70, 0, None, 1, 9, 9, 1, 0)
SYNTH_EXCLUDED_DIES: list[DieTuple] = [
    (54, 75, 1, 1, 1, 10, 10, 1, 0),
    (55, 75, 1, 254, 2, 6, 30, 1, 0),
]


def render_wmd_xml(
    dies: Iterable[DieTuple],
    *,
    lotno: str = SYNTH_LOT,
    waferno: str = SYNTH_WAFER,
    programname: str = SYNTH_PROGRAM,
) -> str:
    """Build a valid T5830 `.wmd` XML document from synthetic die records."""
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        "<wfmp_waferdata_file>",
        "  <revision>4.03</revision>",
        "  <stationno>1</stationno>",
        "  <oriflaangle>180</oriflaangle>",
        f"  <programname>{programname}</programname>",
        f"  <lotno>{lotno}</lotno>",
        f"  <waferno>{waferno}</waferno>",
        "  <waferid>SYNTH_WAFER_01</waferid>",
        "  <shotcount>2</shotcount>",
        "  <starttime>1700000000</starttime>",
        "  <endtime>1700003600</endtime>",
        "  <maxstndut>1536</maxstndut>",
    ]
    for x, y, tr, bin_val, site, sitedut, sysdut, shot, sort_val in dies:
        cat_xml = f"<categories>{bin_val}</categories>" if bin_val is not None else ""
        lines.append(
            "  <diedata>"
            f"<address>{x},{y}</address>"
            f"<sysdut>{sysdut}</sysdut>"
            f"<site>{site}</site>"
            f"<sitedut>{sitedut}</sitedut>"
            f"<shot>{shot}</shot>"
            f"<testresult>{tr}</testresult>"
            f"{cat_xml}"
            f"<sort>{sort_val}</sort>"
            "</diedata>"
        )
    lines.append("</wfmp_waferdata_file>")
    return "\n".join(lines) + "\n"


def _write_site_datalog(path: Path, dies: Iterable[DieTuple]) -> None:
    by_shot: dict[int, list[DieTuple]] = {}
    for d in dies:
        if d[3] is None:
            continue
        by_shot.setdefault(d[7], []).append(d)

    out_lines: list[str] = ["Data Log Ver: 1.0"]
    for shot in sorted(by_shot):
        td = shot + 1
        out_lines.append(f"G:----:----,----:{td:03d}:SHOT_START shot={shot}")
        out_lines.append(f"B:----:----,----:{td:03d}:INIT_VCC = 3.30V")
        for x, y, tr, bin_val, _site, _sitedut, sysdut, _shot, _sort in by_shot[shot]:
            status = "PASS" if tr == 1 else "FAIL"
            out_lines.append(
                f"T:{sysdut:04d}:{x:04d},{y:04d}:{td:03d}:Vread = 1.80 V, status={status}"
            )
            out_lines.append(
                f"T:{sysdut:04d}:{x:04d},{y:04d}:{td:03d}:Icc = 12.5 uA"
            )
            out_lines.append(
                f"E:{sysdut:04d}:{x:04d},{y:04d}:{td:03d}:DUT{sysdut}, @Bin = {bin_val}, Current DUT Test Time = 0.050 s"
            )
        out_lines.append(f"F:----:----,----:{td:03d}:SHOT_END")
    path.write_text("\n".join(out_lines) + "\n", encoding="ascii")


def write_synthetic_wafer_dir(base_dir: Path) -> Path:
    """Write a complete synthetic `.wmd` + per-site datalog fixture directory."""
    base_dir.mkdir(parents=True, exist_ok=True)
    all_dies = SYNTH_COMPAT_DIES + [SYNTH_UNTESTED_SENTINEL] + SYNTH_EXCLUDED_DIES
    wmd_path = base_dir / f"{SYNTH_LOT}_{SYNTH_WAFER}_STN1.wmd"
    wmd_path.write_text(render_wmd_xml(all_dies), encoding="utf-8")

    for site_num in (1, 2):
        site_dies = [d for d in all_dies if d[4] == site_num and d[3] is not None]
        log_path = base_dir / f"{SYNTH_LOT}_Wafer{SYNTH_WAFER}_20260101_S{site_num:04d}.txt"
        _write_site_datalog(log_path, site_dies)
    return wmd_path


@pytest.fixture
def synthetic_wmd(tmp_path: Path) -> Path:
    """Return path to a self-contained synthetic `.wmd` with matching site datalogs."""
    return write_synthetic_wafer_dir(tmp_path / "wafer_case")


@pytest.fixture
def make_wmd_file(tmp_path: Path) -> Callable[[str, Iterable[DieTuple]], Path]:
    """Factory fixture writing arbitrary synthetic `.wmd` files inside `tmp_path`."""

    def _make(filename: str, dies: Iterable[DieTuple]) -> Path:
        p = tmp_path / filename
        p.write_text(render_wmd_xml(dies), encoding="utf-8")
        return p

    return _make


@pytest.fixture(scope="session")
def real_wmd_path() -> Path | None:
    """Optional real `.wmd` path supplied via `VKWMAP_REAL_WMD` for local regression checks."""
    raw = os.environ.get(ENV_REAL_WMD, "").strip()
    if not raw:
        return None
    p = Path(raw)
    return p if p.is_file() else None


@pytest.fixture(scope="session")
def real_golden_dir() -> Path | None:
    """Optional golden reference directory supplied via `VKWMAP_GOLDEN_DIR`."""
    raw = os.environ.get(ENV_GOLDEN_DIR, "").strip()
    if not raw:
        return None
    p = Path(raw)
    return p if p.is_dir() else None
