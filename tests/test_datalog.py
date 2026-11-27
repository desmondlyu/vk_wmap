"""Tests for datalog locator, shot-boundary indexer, parity, and keyword search."""

from __future__ import annotations

from pathlib import Path

import pytest

from vkwmap.datalog.index import DatalogStore, SiteDatalogIndex, direct_scan_die
from vkwmap.datalog.keyword import KeywordQuery, extract_keyword_value
from vkwmap.datalog.locate import MultipleDatalogFilesError, locate_site_datalog
from vkwmap.parsers.registry import load_wafer_map


def test_locate_site_datalog_synthetic_and_errors(
    synthetic_wmd: Path, tmp_path: Path
) -> None:
    raw_dir = synthetic_wmd.parent
    p = locate_site_datalog(raw_dir, "SAMPLE_LOT01", 1)
    assert p.name == "SAMPLE_LOT01_Wafer01_20260101_S0001.txt"

    with pytest.raises(FileNotFoundError):
        locate_site_datalog(tmp_path, "SAMPLE_LOT01", 1)

    (tmp_path / "SAMPLE_LOT01_A_S0001.txt").write_text("a\n", encoding="ascii")
    (tmp_path / "SAMPLE_LOT01_B_S0001.txt").write_text("b\n", encoding="ascii")
    with pytest.raises(MultipleDatalogFilesError, match="More than one datalog file found"):
        locate_site_datalog(tmp_path, "SAMPLE_LOT01", 1)


def test_synthetic_multi_site_datalog_parity(synthetic_wmd: Path) -> None:
    raw_dir = synthetic_wmd.parent
    wm = load_wafer_map(synthetic_wmd, mode="compat")
    store = DatalogStore(search_dir=raw_dir, lot=wm.lot)

    # Check dies across both sites, both shots, and pass/fail bins
    targets = [
        next(d for d in wm.visible_dies(require_bin=True) if d.bin == 1 and d.shot == 0),
        next(d for d in wm.visible_dies(require_bin=True) if d.bin == 176),
        next(d for d in wm.visible_dies(require_bin=True) if d.bin == 25),
    ]
    for die in targets:
        site_file = locate_site_datalog(raw_dir, wm.lot, die.site)
        res = store.extract_die(die.site, die.sysdut, die.x, die.y, die.shot)
        expected = direct_scan_die(site_file, die.sysdut, die.x, die.y, die.shot + 1)
        assert len(res.lines) == 3
        assert res.lines == expected


def test_synthetic_non_monotonic_td_fallback(tmp_path: Path) -> None:
    log = tmp_path / "LOT1_S0001.txt"
    log.write_text(
        "\n".join(
            [
                "G:----:----,----:001:START",
                "T:0001:0010,0020:001:Vread = 1.85V, PASS",
                "T:0001:0010,0020:002:Other shot",
                "E:0001:0010,0020:001:DUT1, @Bin = 1",
            ]
        )
        + "\n",
        encoding="ascii",
    )
    idx = SiteDatalogIndex.build(log, probe_step=16)
    assert len(idx.td_spans[1]) == 2
    store = DatalogStore(search_dir=tmp_path, lot="LOT1")
    res = store.extract_die(1, 1, 10, 20, 0)
    assert len(res.lines) == 2


def test_keyword_extraction_modes() -> None:
    lines = [
        "T:0001:0010,0020:001:Measure Vcc = +1.825 V; status=OK",
        "T:0001:0010,0020:001:SubKey: item_alpha,next",
    ]
    assert extract_keyword_value(lines, KeywordQuery(keyword="Vcc =", mode="eol")) == "+1.825 V; status=OK"
    assert extract_keyword_value(lines, KeywordQuery(keyword="Vcc =", mode="number")) == "+1.825"
    assert extract_keyword_value(lines, KeywordQuery(keyword="Vcc =", mode="length", length=7)) == " +1.825"
    assert (
        extract_keyword_value(
            lines, KeywordQuery(keyword="SubKey:", mode="span_excluding", exclude_chars=",;")
        )
        == "item_alpha"
    )
    assert (
        extract_keyword_value(
            lines, KeywordQuery(keyword="Measure", sub_keyword="status=", mode="eol")
        )
        == "OK"
    )
    assert (
        extract_keyword_value(["MyVcc = 3.3"], KeywordQuery(keyword="Vcc", whole_word=True))
        is None
    )


def test_optional_real_site1_datalog_parity(real_wmd_path: Path | None) -> None:
    if real_wmd_path is None:
        pytest.skip("Set VKWMAP_REAL_WMD to run real datalog parity.")
    raw_dir = real_wmd_path.parent
    wm = load_wafer_map(real_wmd_path, mode="compat")
    site1_dies = [d for d in wm.visible_dies(require_bin=True) if d.site == 1]
    if not site1_dies:
        pytest.skip("No site-1 dies found in provided wafer map.")

    chosen = []
    pass_die = next((d for d in site1_dies if d.testresult == 1), None)
    fail_die = next((d for d in site1_dies if d.testresult != 1), None)
    for d in (pass_die, fail_die):
        if d is not None and d not in chosen:
            chosen.append(d)

    store = DatalogStore(search_dir=raw_dir, lot=wm.lot)
    s1_file = locate_site_datalog(raw_dir, wm.lot, 1)
    for die in chosen:
        res = store.extract_die(die.site, die.sysdut, die.x, die.y, die.shot)
        expected = direct_scan_die(s1_file, die.sysdut, die.x, die.y, die.shot + 1)
        assert len(res.lines) > 0
        assert res.lines == expected


def test_scan_keyword_wafer_parity_and_cancel(synthetic_wmd: Path) -> None:
    raw_dir = synthetic_wmd.parent
    wm = load_wafer_map(synthetic_wmd, mode="compat")
    dies = wm.visible_dies(require_bin=True)
    store = DatalogStore(search_dir=raw_dir, lot=wm.lot)

    for kw in ("Vread =", "INIT_VCC ="):
        query = KeywordQuery(keyword=kw, mode="number")
        expected: dict[tuple[int, int], str] = {}
        for d in dies:
            res = store.extract_die(
                d.site,
                d.sysdut,
                d.x,
                d.y,
                d.shot,
                include_shot_headers=True,
                strip_prefix=True,
            )
            val = extract_keyword_value(res.lines, query)
            if val is not None:
                expected[(d.x, d.y)] = val

        fast = store.scan_keyword_wafer(
            dies,
            query,
            include_shot_headers=True,
            strip_prefix=True,
        )
        assert len(fast) > 0
        assert fast == expected

    # Early cancellation stops without processing the wafer
    cancelled = store.scan_keyword_wafer(
        dies,
        KeywordQuery(keyword="Vread =", mode="number"),
        include_shot_headers=True,
        strip_prefix=True,
        cancel_check=lambda: True,
    )
    assert cancelled == {}

    # extract_die also respects cancel_check
    die0 = dies[0]
    res_cancelled = store.extract_die(
        die0.site,
        die0.sysdut,
        die0.x,
        die0.y,
        die0.shot,
        cancel_check=lambda: True,
    )
    assert res_cancelled.lines == []
