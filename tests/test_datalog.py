"""Tests for datalog locator, shot-boundary indexer, parity, and keyword search."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from vkwmap.core.model import Die
from vkwmap.datalog.index import (
    DatalogStore,
    SiteDatalogIndex,
    _iter_chunked_matching_lines,
    direct_scan_die,
    locate_matching_line,
)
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


def test_scan_keyword_lines_wafer_and_exact_line_locate(
    synthetic_wmd: Path, tmp_path: Path
) -> None:
    raw_dir = synthetic_wmd.parent
    wm = load_wafer_map(synthetic_wmd, mode="compat")
    dies = wm.visible_dies(require_bin=True)
    store = DatalogStore(search_dir=raw_dir, lot=wm.lot)

    # Case-insensitive wafer-wide line scan across all visible dies
    prog_events: list[tuple[int, int, int]] = []
    res = store.scan_keyword_lines_wafer(
        dies,
        "vread",
        case_sensitive=False,
        include_shot_headers=False,
        progress_cb=lambda s, tot, found: prog_events.append((s, tot, found)),
    )
    assert res.cancelled is False
    assert res.matched_die_count == len(dies)
    assert len(res.matches) == len(dies)
    assert prog_events[0] == (0, 2, 0)
    assert prog_events[-1][0] == 2

    # Case-sensitive miss when casing differs
    res_cs = store.scan_keyword_lines_wafer(dies, "vread", case_sensitive=True)
    assert res_cs.matches == []

    # Shot header option captures B:INIT_VCC lines too
    res_hdr = store.scan_keyword_lines_wafer(dies, "INIT_VCC", include_shot_headers=True)
    assert len(res_hdr.matches) == len(dies)

    # Duplicate line occ_index + exact line landing via extract_die_and_locate_line
    dup_log = tmp_path / "DUP_S0001.txt"
    dup_log.write_text(
        "\n".join(
            [
                "G:----:----,----:001:START",
                "T:0001:0010,0020:001:STEP_OK val=1",
                "T:0001:0010,0020:001:OTHER",
                "T:0001:0010,0020:001:STEP_OK val=1",
                "E:0001:0010,0020:001:DONE",
            ]
        )
        + "\n",
        encoding="ascii",
    )
    from vkwmap.core.model import Die

    dup_die = Die(x=10, y=20, bin=1, testresult=1, site=1, sitedut=1, sysdut=1, shot=0, order=0)
    dup_store = DatalogStore(search_dir=tmp_path, lot="DUP")
    dup_scan = dup_store.scan_keyword_lines_wafer([dup_die], "STEP_OK")
    assert len(dup_scan.matches) == 2
    assert [m.occ_index for m in dup_scan.matches] == [0, 1]

    ext_res, line_no = dup_store.extract_die_and_locate_line(
        dup_die.site,
        dup_die.sysdut,
        dup_die.x,
        dup_die.y,
        dup_die.shot,
        target_text=dup_scan.matches[1].line_text,
        target_kind=dup_scan.matches[1].kind,
        occ_index=dup_scan.matches[1].occ_index,
    )
    assert line_no == 4
    assert ext_res.lines[line_no - 1] == "STEP_OK val=1"

    # Cancellation stops scan cleanly
    res_cancel = store.scan_keyword_lines_wafer(dies, "Vread", cancel_check=lambda: True)
    assert res_cancel.cancelled is True
    assert res_cancel.matches == []

    # Non-Latin-1 keywords are rejected cleanly (never partially stripped to ASCII)
    res_non_latin = store.scan_keyword_lines_wafer(dies, "測試Vread")
    assert res_non_latin.matches == []
    assert res_non_latin.matched_die_count == 0
    assert (
        store.scan_keyword_wafer(dies, KeywordQuery(keyword="測試Vread", mode="line"))
        == {}
    )

    # Exact max_matches boundary does not set truncated=True; overflowing by 1 does
    res_exact_limit = dup_store.scan_keyword_lines_wafer([dup_die], "STEP_OK", max_matches=2)
    assert len(res_exact_limit.matches) == 2
    assert res_exact_limit.truncated is False

    res_over_limit = dup_store.scan_keyword_lines_wafer([dup_die], "STEP_OK", max_matches=1)
    assert len(res_over_limit.matches) == 1
    assert res_over_limit.truncated is True

    # Cross-kind duplicate line (identical body on G header and T line) locates exact kind
    xkind_log = tmp_path / "XKIND_S0001.txt"
    xkind_log.write_text(
        "\n".join(
            [
                "G:----:----,----:001:START",
                "G:----:----,----:001:Device PowerDown!!",
                "T:0001:0010,0020:001:STEP_1",
                "T:0001:0010,0020:001:Device PowerDown!!",
                "E:0001:0010,0020:001:DONE",
            ]
        )
        + "\n",
        encoding="ascii",
    )
    xkind_store = DatalogStore(search_dir=tmp_path, lot="XKIND")
    xkind_scan = xkind_store.scan_keyword_lines_wafer(
        [dup_die], "PowerDown", include_shot_headers=True
    )
    assert [(m.kind, m.occ_index) for m in xkind_scan.matches] == [("G", 0), ("T", 0)]
    t_match = xkind_scan.matches[1]
    ext_xk = xkind_store.extract_die(
        dup_die.site,
        dup_die.sysdut,
        dup_die.x,
        dup_die.y,
        dup_die.shot,
        include_shot_headers=True,
        strip_prefix=True,
    )
    assert ext_xk.line_kinds == ["G", "G", "T", "T", "E"]
    assert (
        locate_matching_line(
            ext_xk.lines,
            ext_xk.line_kinds,
            t_match.line_text,
            target_kind=t_match.kind,
            occ_index=t_match.occ_index,
        )
        == 4
    )


def test_iter_chunked_matching_lines_edge_cases(tmp_path: Path) -> None:
    log = tmp_path / "chunk_edge.txt"
    lines = [
        "G:----:----,----:001:HEADER_ALPHA",
        "T:0001:0001,0001:001:CROSS_CHUNK_KEY_ONE\r",
        "T:0001:0001,0001:001:NO_MATCH_LINE",
        "T:0001:0001,0001:001:lowercase_key_end",
    ]
    # Mixed \r\n and \n, plus EOF without trailing newline
    raw_bytes = (
        lines[0].encode("ascii")
        + b"\n"
        + lines[1].encode("ascii")
        + b"\n"
        + lines[2].encode("ascii")
        + b"\r\n"
        + lines[3].encode("ascii")
    )
    log.write_bytes(raw_bytes)

    def _ref(needle: bytes, case_sensitive: bool) -> list[tuple[int, bytes]]:
        out: list[tuple[int, bytes]] = []
        pat = None if case_sensitive else re.compile(re.escape(needle), re.IGNORECASE)
        off = 0
        for chunk in raw_bytes.splitlines(keepends=True):
            line = chunk.rstrip(b"\r\n")
            hit = (needle in line) if pat is None else (pat.search(line) is not None)
            if hit:
                out.append((off, line))
            off += len(chunk)
        return out

    cs_got = list(_iter_chunked_matching_lines(log, b"KEY_", None, chunk_size=7))
    assert cs_got == _ref(b"KEY_", True)

    ci_pat = re.compile(re.escape(b"key_"), re.IGNORECASE)
    ci_got = list(_iter_chunked_matching_lines(log, b"key_", ci_pat, chunk_size=7))
    assert ci_got == _ref(b"key_", False)


def test_scan_efa_wafer_wildcard_and_upward_hash_header(tmp_path: Path) -> None:
    efa_log = tmp_path / "EFA_S0001.txt"
    efa_log.write_text(
        "\n".join(
            [
                "G:----:----,----:001:############    1. Opens_Check test  ############",
                "T:0001:0010,0020:001:PASS Opens Check",
                "G:----:----,----:001:############  129. Status_Register_Write test  ############",
                "T:0001:0010,0020:001:Fail Write Status Register 2 (D=0x0)",
                "T:0002:0011,0020:001:Fail Write Status Register 2 (D=0x0)",
                "T:0001:0010,0020:001:Fail Write Status Register 2 (D=0x0)",
                "E:0001:0010,0020:001:DUT1 END",
                "G:----:----,----:002:############   91. Margin_Read test  ############",
                "T:0001:0012,0021:002:Fail Margin Read (Vcc=2600mV)",
                "E:0001:0012,0021:002:DUT1 END",
            ]
        )
        + "\n",
        encoding="ascii",
    )
    d1 = Die(x=10, y=20, bin=96, testresult=2, site=1, sitedut=1, sysdut=1, shot=0, order=0)
    d2 = Die(x=11, y=20, bin=96, testresult=2, site=1, sitedut=2, sysdut=2, shot=0, order=1)
    d3 = Die(x=12, y=21, bin=14, testresult=2, site=1, sitedut=1, sysdut=1, shot=1, order=2)
    store = DatalogStore(search_dir=tmp_path, lot="EFA")

    # Full target set across both shots
    res_all = store.scan_efa_wafer([d1, d2, d3], "FAIL *")
    assert res_all.cancelled is False
    assert res_all.truncated is False
    assert res_all.matched_die_count == 3
    assert [(m.die.x, m.die.y, m.occ_index) for m in res_all.matches] == [
        (10, 20, 0),
        (10, 20, 1),
        (11, 20, 0),
        (12, 21, 0),
    ]
    assert res_all.matches[0].test_header == "############  129. Status_Register_Write test  ############"
    assert res_all.matches[3].test_header == "############   91. Margin_Read test  ############"

    # Subset of shots (span-bounded read: only shot 1 -> TD=2)
    res_sub = store.scan_efa_wafer([d3], "FAIL *")
    assert len(res_sub.matches) == 1
    assert res_sub.matches[0].die.x == 12
    assert "Margin_Read" in res_sub.matches[0].test_header

    # Invalid patterns (wildcard-only or non-Latin-1) return empty cleanly
    assert store.scan_efa_wafer([d1], "*").matches == []
    assert store.scan_efa_wafer([d1], "測試FAIL").matches == []

    # Exact max_matches boundary & cancel check
    assert store.scan_efa_wafer([d1], "FAIL *", max_matches=2).truncated is False
    assert store.scan_efa_wafer([d1], "FAIL *", max_matches=1).truncated is True
    assert store.scan_efa_wafer([d1], "FAIL *", cancel_check=lambda: True).cancelled is True


def test_scan_total_test_time_wafer_primary_and_fallback(tmp_path: Path) -> None:
    from vkwmap.reports.bin_per_site import render_test_time_per_site

    primary_dir = tmp_path / "primary"
    primary_dir.mkdir()
    (primary_dir / "TT_S0001.txt").write_text(
        "\n".join(
            [
                "T:0001:0010,0020:001:STEP_1",
                "F:----:----,----:001:Total Test Time = 807.907 (S)",
                "T:0001:0012,0020:002:STEP_1",
                "F:----:----,----:002:Total Test Time = 802.605 (S)",
            ]
        )
        + "\n",
        encoding="ascii",
    )
    (primary_dir / "TT_S0002.txt").write_text(
        "\n".join(
            [
                "T:0002:0014,0020:001:STEP_1",
                "F:----:----,----:001:Total Test Time = 815.250 (S)",
                "T:0002:0016,0020:002:STEP_1",
                "F:----:----,----:002:Total Test Time = 800.100 (S)",
            ]
        )
        + "\n",
        encoding="ascii",
    )

    store = DatalogStore(search_dir=primary_dir, lot="TT")
    mat = store.scan_total_test_time_wafer([1, 2, 99])  # Site 99 missing gracefully
    assert mat.sites == [1, 2]
    assert mat.shots == [1, 2]
    assert mat.source == "Total Test Time"
    assert mat.times[(1, 1)] == 807.907
    assert mat.times[(2, 2)] == 800.1
    assert mat.shot_min[1] == 807.907
    assert mat.shot_max[1] == 815.25
    assert abs(mat.grand_max_sum - (815.25 + 802.605)) < 1e-6

    txt = render_test_time_per_site(mat)
    assert "Total Test Time per Site (s)" in txt
    assert "Shot1" in txt and "Site1" in txt and "Max" in txt and "Avg" in txt

    # Fallback to E:...Current DUT Test Time when Total Test Time line is absent
    fb_dir = tmp_path / "fallback"
    fb_dir.mkdir()
    (fb_dir / "FB_S0001.txt").write_text(
        "\n".join(
            [
                "E:0001:0010,0020:001:DUT1, @Bin = 1, Current DUT Test Time = 611 (sec)",
                "E:0002:0011,0020:001:DUT2, @Bin = 96, Current DUT Test Time = 662 (sec)",
            ]
        )
        + "\n",
        encoding="ascii",
    )
    fb_store = DatalogStore(search_dir=fb_dir, lot="FB")
    fb_mat = fb_store.scan_total_test_time_wafer([1])
    assert fb_mat.source == "Current DUT Test Time"
    assert fb_mat.times[(1, 1)] == 662.0


def test_keyword_fa_header_context_between_adjacent_and_exact_occ_index(
    tmp_path: Path,
) -> None:
    from vkwmap.datalog.index import (
        KeywordContextFilter,
        get_line_header_context,
        search_die_lines_with_context,
    )

    log_path = tmp_path / "CTX_S0001.txt"
    log_path.write_text(
        "\n".join(
            [
                "G:----:----,----:001:START",
                "G:----:----,----:001:////////////////////////   15, Pre_PGM ////////////////////////",
                "G:----:----,----:001:############   15. Pre_PGM test  ############",
                "T:0001:0010,0020:001:Pass Pre_PGM",
                # Occ #0 of target line (under 15 -> 70 -> 22)
                "G:----:----,----:001:############   70. NX3B03 test  ############",
                "T:0001:0010,0020:001:T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=0; DATA=0)",
                "G:----:----,----:001:############   22. Sector_Erase test  ############",
                "T:0001:0010,0020:001:Pass Sector_Erase",
                # Target bracket: 94. PI3B42 -> 107. QP3B32 -> 70. NX3B03 (Occ #1) -> 44. Pulse_Red_Auto_Pre_PGM
                "G:----:----,----:001:############   94. PI3B42 test  ############",
                "T:0001:0010,0020:001:Pass PI3B42",
                "G:----:----,----:001:////////////////////////  107, QP3B32 ////////////////////////",
                "G:----:----,----:001:############  107. QP3B32 test  ############",
                "T:0001:0010,0020:001:Pass QP3B32",
                "G:----:----,----:001:////////////////////////   70, NX3B03 ////////////////////////",
                "G:----:----,----:001:############   70. NX3B03 test  ############",
                "T:0001:0010,0020:001:T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=0; DATA=0)",
                "G:----:----,----:001:////////////////////////   44, Pulse_Red_Auto_Pre_PGM ////////////////////////",
                "G:----:----,----:001:############   44. Pulse_Red_Auto_Pre_PGM test  ############",
                "T:0001:0010,0020:001:Perform 2 Pulse Red Auto Pre PGM",
                # Occ #2 after 44 -> 70 -> 88 (//// Fake_Header //// must be ignored)
                "G:----:----,----:001:////////////   999, Fake_Slash_Header ////////////",
                "G:----:----,----:001:############   70. NX3B03 test  ############",
                "T:0001:0010,0020:001:T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=0; DATA=0)",
                "G:----:----,----:001:############   88. Final_Read test  ############",
                "E:0001:0010,0020:001:DUT1, @Bin = 96",
                # Shot 2: repeated [A -> Mid(X) -> B -> Mid(Y) -> A -> Mid(Z) -> B] to test strict bracket isolation
                "G:----:----,----:002:############   10. Alpha test  ############",
                "G:----:----,----:002:############   15. Mid test  ############",
                "T:0001:0012,0020:002:TARGET_DUP step=X",
                "G:----:----,----:002:############   20. Beta test  ############",
                "G:----:----,----:002:############   15. Mid test  ############",
                "T:0001:0012,0020:002:TARGET_DUP step=Y",
                "G:----:----,----:002:############   10. Alpha test  ############",
                "G:----:----,----:002:############   15. Mid test  ############",
                "T:0001:0012,0020:002:TARGET_DUP step=Z",
                "G:----:----,----:002:############   20. Beta test  ############",
                "E:0001:0012,0020:002:DUT1, @Bin = 96",
            ]
        )
        + "\n",
        encoding="ascii",
    )

    die1 = Die(x=10, y=20, bin=96, testresult=2, site=1, sitedut=1, sysdut=1, shot=0, order=0)
    die2 = Die(x=12, y=20, bin=96, testresult=2, site=1, sitedut=1, sysdut=1, shot=1, order=1)
    store = DatalogStore(search_dir=tmp_path, lot="CTX")
    target_kw = "NX3B03 Read(Vcc=2050mV; Start addr=0; DATA=0)"

    # 1. Unfiltered scan collects all 3 occurrences with surrounding headers & //// ignored
    unfiltered = store.scan_keyword_lines_wafer([die1], target_kw)
    assert [m.occ_index for m in unfiltered.matches] == [0, 1, 2]
    assert unfiltered.matches[0].prev_header == "15. Pre_PGM test"
    assert unfiltered.matches[0].test_header == "70. NX3B03 test"
    assert unfiltered.matches[0].next_header == "22. Sector_Erase test"
    assert unfiltered.matches[1].prev_header == "107. QP3B32 test"
    assert unfiltered.matches[1].test_header == "70. NX3B03 test"
    assert unfiltered.matches[1].next_header == "44. Pulse_Red_Auto_Pre_PGM test"
    assert unfiltered.matches[2].prev_header == "44. Pulse_Red_Auto_Pre_PGM test"
    assert unfiltered.matches[2].next_header == "88. Final_Read test"

    # 2. Between mode with raw pasted #### headers catches Occ #1 across intermediate 107. QP3B32
    ctx_between = KeywordContextFilter(
        prev_header="############   94. PI3B42 test  ############",
        next_header="############   44. Pulse_Red_Auto_Pre_PGM test  ############",
        mode="between",
    )
    res_between = store.scan_keyword_lines_wafer(
        [die1], target_kw, context_filter=ctx_between
    )
    assert len(res_between.matches) == 1
    hit = res_between.matches[0]
    assert hit.occ_index == 1  # NOT 0!
    assert hit.prev_header == "107. QP3B32 test"
    assert hit.next_header == "44. Pulse_Red_Auto_Pre_PGM test"

    ext_res, line_no = store.extract_die_and_locate_line(
        die1.site,
        die1.sysdut,
        die1.x,
        die1.y,
        die1.shot,
        target_text=hit.line_text,
        target_kind=hit.kind,
        occ_index=hit.occ_index,
    )
    assert line_no == 16  # 1-based line of Occ #1 inside die1 extract
    assert ext_res.lines[line_no - 2] == "############   70. NX3B03 test  ############"
    assert ext_res.lines[line_no - 5] == "############  107. QP3B32 test  ############"

    # 3. Adjacent mode rejects non-adjacent 94 -> 44, accepts exact 107 -> 44
    res_adj_miss = store.scan_keyword_lines_wafer(
        [die1],
        target_kw,
        context_filter=KeywordContextFilter(
            prev_header="94. PI3B42",
            next_header="44. Pulse_Red_Auto_Pre_PGM",
            mode="adjacent",
        ),
    )
    assert res_adj_miss.matches == []

    res_adj_hit = store.scan_keyword_lines_wafer(
        [die1],
        target_kw,
        context_filter=KeywordContextFilter(
            prev_header="107. QP3B32",
            next_header="44. Pulse_Red_Auto_Pre_PGM",
            mode="adjacent",
        ),
    )
    assert [m.occ_index for m in res_adj_hit.matches] == [1]

    # 4. Single-side context filters
    assert [
        m.occ_index
        for m in store.scan_keyword_lines_wafer(
            [die1], target_kw, context_filter=KeywordContextFilter(prev_header="107. QP3B32")
        ).matches
    ] == [1, 2]
    assert [
        m.occ_index
        for m in store.scan_keyword_lines_wafer(
            [die1], target_kw, context_filter=KeywordContextFilter(next_header="22. Sector_Erase")
        ).matches
    ] == [0]
    assert [
        m.occ_index
        for m in store.scan_keyword_lines_wafer(
            [die1], target_kw, context_filter=KeywordContextFilter(current_header="70. NX3B03")
        ).matches
    ] == [0, 1, 2]

    # 5. Repeated [Alpha -> Beta] brackets exclude step=Y sitting between Beta and next Alpha
    res_bracket = store.scan_keyword_lines_wafer(
        [die2],
        "TARGET_DUP",
        context_filter=KeywordContextFilter(
            prev_header="10. Alpha", next_header="20. Beta", mode="between"
        ),
    )
    assert [m.line_text for m in res_bracket.matches] == [
        "TARGET_DUP step=X",
        "TARGET_DUP step=Z",
    ]

    # 6. Single-die line search & cursor context helper
    die_lines = ext_res.lines
    p_h, c_h, n_h = get_line_header_context(die_lines, line_no)
    assert (p_h, c_h, n_h) == (
        "107. QP3B32 test",
        "70. NX3B03 test",
        "44. Pulse_Red_Auto_Pre_PGM test",
    )
    die_hits = search_die_lines_with_context(
        die_lines, target_kw, context_filter=ctx_between
    )
    assert len(die_hits) == 1
    assert die_hits[0].line_no == line_no
    assert die_hits[0].prev_header == "107. QP3B32 test"
    assert die_hits[0].next_header == "44. Pulse_Red_Auto_Pre_PGM test"


def test_keyword_wildcard_wafer_and_single_die_search(tmp_path: Path) -> None:
    from vkwmap.datalog.index import locate_matching_line, search_die_lines_with_context
    from vkwmap.datalog.parametric import apply_wildcard_keys

    lot = "WC_LOT"
    die = Die(x=3, y=4, testresult=0, sitedut=1, sysdut=1, order=1, bin=96, site=1, shot=0)
    s1 = tmp_path / f"{lot}_W01_20260101_S0001.txt"
    s1.write_text(
        "\n".join(
            [
                "G:----:----,----:001:############ 70. NX3B03 test ############",
                "T:0001:0003,0004:001:T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=0; DATA=0)",
                "T:0001:0003,0004:001:T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=128; DATA=FF)",
                "T:0001:0003,0004:001:T70 Fail NX3B03 Read(Vcc=1800mV; Start addr=0; DATA=0)",
                "E:0001:0003,0004:001:DUT1, @Bin = 96",
            ]
        )
        + "\n",
        encoding="ascii",
    )

    store = DatalogStore(search_dir=tmp_path, lot=lot)
    pattern = apply_wildcard_keys(
        "T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=0; DATA=0)",
        "Start addr, DATA",
    )
    assert pattern == "T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=*; DATA=*)"

    res_wc = store.scan_keyword_lines_wafer([die], pattern, wildcard=True)
    assert [m.line_text for m in res_wc.matches] == [
        "T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=0; DATA=0)",
        "T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=128; DATA=FF)",
    ]

    # Literal mode (wildcard=False) does not treat `*` as a wildcard
    res_lit = store.scan_keyword_lines_wafer([die], pattern, wildcard=False)
    assert res_lit.matches == []

    # Jump-to-line lands on the second matched line accurately
    ext = store.extract_die(
        die.site,
        die.sysdut,
        die.x,
        die.y,
        die.shot,
        include_shot_headers=True,
        strip_prefix=True,
    )
    second = res_wc.matches[1]
    target_line = locate_matching_line(
        ext.lines,
        ext.line_kinds,
        second.line_text,
        target_kind=second.kind,
        occ_index=second.occ_index,
    )
    assert target_line == 3

    # Single-die search also supports wildcard=True vs wildcard=False
    die_wc = search_die_lines_with_context(ext.lines, pattern, wildcard=True)
    assert [h.line_no for h in die_wc] == [2, 3]
    assert search_die_lines_with_context(ext.lines, pattern, wildcard=False) == []


def test_early_binout_stops_global_gb_and_preserves_f_footer(tmp_path: Path) -> None:
    lot = "SYN_BINOUT"
    d_fail = Die(x=26, y=8, testresult=0, sitedut=10, sysdut=550, order=1, bin=98, site=1, shot=0)
    d_pass = Die(x=27, y=8, testresult=1, sitedut=1, sysdut=541, order=2, bin=1, site=1, shot=0)
    s1 = tmp_path / f"{lot}_W01_20260101_S0001.txt"
    s1.write_text(
        "\n".join(
            [
                "G:----:----,----:001:############   98. Repair_Algorithm_4BAM2 test  ############",
                "T:0550:0026,0008:001:STEP_CHECK tag=early_fail",
                "T:0541:0027,0008:001:STEP_CHECK tag=survivor",
                "G:----:----,----:001:*** PowerDown(98) ***",
                "E:0550:0026,0008:001:DUT10, @Bin = 98, Current DUT Test Time = 905 (sec)",
                "G:----:----,----:001:############  142. Margin_Read test  ############",
                "G:----:----,----:001:Margin_Read_Val = 123",
                "T:0541:0027,0008:001:Pass Margin Read",
                "E:0541:0027,0008:001:DUT1, @Bin = 1, Current DUT Test Time = 4755 (sec)",
                "G:----:----,----:001:** BinOut All Dut!!!",
                "F:----:----,----:001:**** All DUTs BinOut ****",
                "F:----:----,----:001:Total Test Time = 4755.907 (S)",
                "B:----:----,----:001:Test Tlow = 5",
                "G:----:----,----:001:MAX_REJ_BIN_cnt = 250",
                "F:----:----,----:001:End Gen_DL Procedure",
            ]
        )
        + "\n",
        encoding="ascii",
    )

    store = DatalogStore(search_dir=tmp_path, lot=lot)

    # 1. extract_die stops G:/B: after each die's E:, while preserving F: footer lines
    ext_fail = store.extract_die(
        d_fail.site,
        d_fail.sysdut,
        d_fail.x,
        d_fail.y,
        d_fail.shot,
        include_shot_headers=True,
        strip_prefix=True,
    )
    assert ext_fail.lines == [
        "############   98. Repair_Algorithm_4BAM2 test  ############",
        "STEP_CHECK tag=early_fail",
        "*** PowerDown(98) ***",
        "DUT10, @Bin = 98, Current DUT Test Time = 905 (sec)",
        "**** All DUTs BinOut ****",
        "Total Test Time = 4755.907 (S)",
        "End Gen_DL Procedure",
    ]
    assert ext_fail.line_kinds == ["G", "T", "G", "E", "F", "F", "F"]

    ext_pass = store.extract_die(
        d_pass.site,
        d_pass.sysdut,
        d_pass.x,
        d_pass.y,
        d_pass.shot,
        include_shot_headers=True,
        strip_prefix=True,
    )
    assert ext_pass.lines == [
        "############   98. Repair_Algorithm_4BAM2 test  ############",
        "STEP_CHECK tag=survivor",
        "*** PowerDown(98) ***",
        "############  142. Margin_Read test  ############",
        "Margin_Read_Val = 123",
        "Pass Margin Read",
        "DUT1, @Bin = 1, Current DUT Test Time = 4755 (sec)",
        "**** All DUTs BinOut ****",
        "Total Test Time = 4755.907 (S)",
        "End Gen_DL Procedure",
    ]
    assert ext_pass.line_kinds == ["G", "T", "G", "G", "G", "T", "E", "F", "F", "F"]

    # 2. scan_keyword_lines_wafer isolates next_header and global G:/B: vs F: lines per die
    res_step = store.scan_keyword_lines_wafer([d_fail, d_pass], "STEP_CHECK")
    by_coord = {(m.die.x, m.die.y): m for m in res_step.matches}
    assert by_coord[(26, 8)].test_header == "98. Repair_Algorithm_4BAM2 test"
    assert by_coord[(26, 8)].next_header == ""
    assert by_coord[(27, 8)].test_header == "98. Repair_Algorithm_4BAM2 test"
    assert by_coord[(27, 8)].next_header == "142. Margin_Read test"

    res_margin = store.scan_keyword_lines_wafer(
        [d_fail, d_pass], "Margin_Read", include_shot_headers=True
    )
    assert {(m.die.x, m.die.y) for m in res_margin.matches} == {(27, 8)}

    res_footer = store.scan_keyword_lines_wafer(
        [d_fail, d_pass], "All DUTs BinOut", include_shot_headers=True
    )
    assert {(m.die.x, m.die.y) for m in res_footer.matches} == {(26, 8), (27, 8)}

    # 3. scan_keyword_wafer parity with extract_die(include_shot_headers=True)
    for kw, expected in (
        ("Margin_Read_Val =", {(27, 8): "123"}),
        ("Test Tlow =", {}),
        ("Total Test Time =", {(26, 8): "4755.907", (27, 8): "4755.907"}),
    ):
        q = KeywordQuery(keyword=kw, mode="number")
        got = store.scan_keyword_wafer(
            [d_fail, d_pass], q, include_shot_headers=True, strip_prefix=True
        )
        assert got == expected
