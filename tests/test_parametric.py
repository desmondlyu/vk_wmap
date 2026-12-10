"""Unit tests for CP datalog noise filtering, test-header outline, and parametric extraction."""

from __future__ import annotations

from pathlib import Path

from vkwmap.core.model import Die
from vkwmap.datalog.index import DatalogStore
from vkwmap.datalog.parametric import (
    apply_wildcard_keys,
    compute_param_stats,
    extract_clean_header,
    extract_test_headers,
    filter_datalog_lines,
    infer_param_spec_from_line,
    is_noise_line,
    is_real_fail_line,
    parse_aggregate_keys,
    parse_numeric_fields,
    suggest_default_field_index,
)


def test_noise_filter_real_fail_and_header_outline() -> None:
    lines = [
        "G:----:----,----:001:--------------------------------------------",
        "### 15. icc1 test ###",
        "*DUT1 Pass.",
        "I[0][RA_BK00](A0=0); 1; 2;",
        "RED_COL_USED[0][RA_BK00](A0=0); 1;",
        "** d0=1)",
        "Device PowerDown!!",
        "FAIL:----- ----- -----",
        "Leaky fail count = 0",
        "Fail Leak Row 97 RA_Block.(Vcc=2050mV; I=243320nA)",
        "############  129. Status_Register_Write test  ############",
        "DUT1, @Bin = 96, Current DUT Test Time = 611 (sec)",
    ]
    kinds = ["G", "G", "T", "T", "T", "T", "T", "G", "T", "T", "G", "E"]

    assert extract_clean_header("### 15. icc1 test ###") == "15. icc1 test"
    assert extract_test_headers(lines) == [
        (2, "15. icc1 test"),
        (11, "129. Status_Register_Write test"),
    ]
    assert is_noise_line("*DUT1 Pass.") is True
    assert is_noise_line("RED_COL_USED[0][RA_BK00](A0=0); 1;") is True
    assert is_noise_line("Device PowerDown!!") is True
    assert is_real_fail_line("Leaky fail count = 0") is False
    assert is_real_fail_line("FAIL:----- ----- -----") is False
    assert is_real_fail_line(lines[9]) is True

    vis_clean, orig_clean = filter_datalog_lines(lines, kinds, "clean")
    assert orig_clean == [2, 9, 10, 11, 12]
    assert len(vis_clean) == 5

    vis_fail, orig_fail = filter_datalog_lines(lines, kinds, "fail_headers")
    assert orig_fail == [2, 10, 11, 12]
    assert "Fail Leak Row 97" in vis_fail[1]


def test_parse_numeric_fields_and_default_selection() -> None:
    f1 = parse_numeric_fields(
        "Fail Leak Row 97 RA_Block.(Vcc=2050mV; Vhh=7000mV; CS=9000mV; I=243320nA)"
    )
    assert [(f.key, f.value, f.unit) for f in f1] == [
        ("Vcc", 2050.0, "mV"),
        ("Vhh", 7000.0, "mV"),
        ("CS", 9000.0, "mV"),
        ("I", 243320.0, "nA"),
    ]
    assert suggest_default_field_index(f1) == 3

    f2 = parse_numeric_fields("DUT 1, Pin=2, value=-328 mV")
    assert [(f.key, f.value, f.unit) for f in f2] == [
        ("Pin", 2.0, ""),
        ("value", -328.0, "mV"),
    ]
    assert suggest_default_field_index(f2) == 1

    # Hex addresses are ignored while measurement value is extracted
    f3 = parse_numeric_fields("Cell current X=0x3fff_UPPERRANG_U128 , I= 89320")
    assert [(f.key, f.value, f.unit) for f in f3] == [("I", 89320.0, "")]

    # Non-unit alpha suffix without space like OPT[0:3]=1A is rejected cleanly
    f_opt = parse_numeric_fields("Pass OPT Read(Vcc=2050mV;OPT[0:3]=1A)")
    assert [(f.key, f.value, f.unit) for f in f_opt] == [("Vcc", 2050.0, "mV")]

    f4 = parse_numeric_fields("DUT28, @Bin = 96, Current DUT Test Time = 611 (sec)")
    assert [(f.key, f.value, f.unit) for f in f4] == [
        ("@Bin", 96.0, ""),
        ("Current DUT Test Time", 611.0, "sec"),
    ]
    assert suggest_default_field_index(f4) == 1


def test_scan_param_wafer_exact_aggregate_and_header_guard(tmp_path: Path) -> None:
    lot = "SAMPLE_LOT99"
    d1 = Die(x=10, y=20, testresult=1, sitedut=1, sysdut=1, order=1, bin=3, site=1, shot=0)
    d2 = Die(x=11, y=20, testresult=0, sitedut=1, sysdut=2, order=2, bin=96, site=2, shot=0)
    d3 = Die(x=12, y=20, testresult=1, sitedut=1, sysdut=3, order=3, bin=3, site=1, shot=1)
    dies = [d1, d2, d3]

    s1_log = tmp_path / f"{lot}_Wafer01_20260101_S0001.txt"
    s1_log.write_text(
        "\n".join(
            [
                "G:----:----,----:001:############ 71. Leaky_Row test ############",
                "T:0001:0010,0020:001:Pass Leak Row 97 RA_Block.(Vcc=2050mV; I=120nA)",
                "T:0001:0010,0020:001:Pass Leak Row 105 RA_Block.(Vcc=2050mV; I=340nA)",
                "G:----:----,----:001:############ 99. Other_Leak test ############",
                "T:0001:0010,0020:001:Pass Leak Row 97 RA_Block.(Vcc=2050mV; I=99999nA)",
                "E:0001:0010,0020:001:DUT1, @Bin = 3, Current DUT Test Time = 4000 (sec)",
                "G:----:----,----:002:############ 71. Leaky_Row test ############",
                "T:0003:0012,0020:002:Pass Leak Row 97 RA_Block.(Vcc=2050mV; I=80nA)",
                "E:0003:0012,0020:002:DUT1, @Bin = 3, Current DUT Test Time = 4010 (sec)",
            ]
        )
        + "\n",
        encoding="ascii",
    )
    s2_log = tmp_path / f"{lot}_Wafer01_20260101_S0002.txt"
    s2_log.write_text(
        "\n".join(
            [
                "G:----:----,----:001:############ 71. Leaky_Row test ############",
                "T:0002:0011,0020:001:Fail Leak Row 97 RA_Block.(Vcc=2050mV; I=5000nA)",
                "T:0002:0011,0020:001:Fail Leak Row 105 RA_Block.(Vcc=2050mV; I=7000nA)",
                "E:0002:0011,0020:001:DUT2, @Bin = 96, Current DUT Test Time = 611 (sec)",
            ]
        )
        + "\n",
        encoding="ascii",
    )

    store = DatalogStore(search_dir=tmp_path, lot=lot)
    sample_line = "Pass Leak Row 97 RA_Block.(Vcc=2050mV; I=120nA)"
    flds = parse_numeric_fields(sample_line)

    # 1. Exact line + ignore_pass_fail + header_filter (excludes 99999nA from test 99)
    spec_exact = infer_param_spec_from_line(
        sample_line,
        "############ 71. Leaky_Row test ############",
        flds[1],
        match_mode="exact_line",
        ignore_pass_fail=True,
    )
    res_exact = store.scan_param_wafer(dies, spec_exact)
    got_exact = {(dv.die.x, dv.die.y): dv.value for dv in res_exact.values}
    assert got_exact == {(10, 20): 120.0, (11, 20): 5000.0, (12, 20): 80.0}
    assert res_exact.stats is not None and res_exact.stats.count == 3

    # 2. Aggregate Max across Row 97 & Row 105
    spec_agg = infer_param_spec_from_line(
        sample_line,
        "############ 71. Leaky_Row test ############",
        flds[1],
        match_mode="aggregate",
        aggregation="max",
        ignore_pass_fail=True,
    )
    res_agg = store.scan_param_wafer(dies, spec_agg)
    got_agg = {(dv.die.x, dv.die.y): dv.value for dv in res_agg.values}
    assert got_agg == {(10, 20): 340.0, (11, 20): 7000.0, (12, 20): 80.0}

    # 3. E: Test Time extraction across Pass and Fail dies with pass_only filter
    e_line = "DUT1, @Bin = 3, Current DUT Test Time = 4000 (sec)"
    e_flds = parse_numeric_fields(e_line)
    spec_time = infer_param_spec_from_line(
        e_line,
        "",
        e_flds[1],
        match_mode="exact_line",
        header_filter="",
        die_scope="pass_only",
    )
    res_time = store.scan_param_wafer(dies, spec_time)
    got_time = {(dv.die.x, dv.die.y): dv.value for dv in res_time.values}
    assert got_time == {(10, 20): 4000.0, (12, 20): 4010.0}

    st = compute_param_stats([10.0, 20.0, 30.0, 40.0], 5)
    assert st is not None
    assert st.count == 4 and st.missing == 1 and st.vmin == 10.0 and st.vmax == 40.0


def test_parse_aggregate_keys_and_custom_wildcard_substitution(tmp_path: Path) -> None:
    assert parse_aggregate_keys("Row, Block / blk; row* ; Pin= , Start addr ") == (
        "Row",
        "Block",
        "blk",
        "Pin",
        "Start addr",
    )
    assert parse_aggregate_keys("") == ()
    assert parse_aggregate_keys(["Row *", "Pin=", "ROW"]) == ("Row", "Pin")

    assert (
        apply_wildcard_keys(
            "T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=0; DATA=0)",
            "Start addr, DATA",
        )
        == "T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=*; DATA=*)"
    )
    assert (
        apply_wildcard_keys(
            "T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=128; DATA=FF)",
            "Start addr, DATA",
        )
        == "T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=*; DATA=*)"
    )
    assert apply_wildcard_keys("Pass Leak Row#48 Block 2", "Row") == "Pass Leak Row#* Block 2"

    # 1. Only "Row" specified -> Row 48 becomes Row *, Block 2 stays untouched
    line_rb = "Pass Leak Row 48 Block 2 RA_Block.(Vcc=2050mV; I=680nA)"
    flds_rb = parse_numeric_fields(line_rb)
    spec_row_only = infer_param_spec_from_line(
        line_rb,
        "71. Leaky_Row test",
        flds_rb[1],
        match_mode="aggregate",
        aggregate_keys="Row",
    )
    assert "Row *" in spec_row_only.line_signature
    assert "Block 2" in spec_row_only.line_signature

    # 2. Custom keys "T, D" on Unlock Write Status Register line -> T=*mS, D=0x*, Tspec untouched
    line_td = "Fail Unlock Write Status Register RSR T=1mS (Vcc=2050mV; D=0x0; Tspec=5ms~15mS)"
    flds_td = parse_numeric_fields(line_td)
    spec_td = infer_param_spec_from_line(
        line_td,
        "59. UnLock_Write_SR2 test",
        flds_td[0],
        match_mode="aggregate",
        aggregate_keys="T, D",
    )
    assert "T=*mS" in spec_td.line_signature
    assert "D=0x*" in spec_td.line_signature
    assert "Tspec=5ms~15mS" in spec_td.line_signature

    # 3. Empty keys -> no extra index replaced
    spec_empty = infer_param_spec_from_line(
        line_rb,
        "71. Leaky_Row test",
        flds_rb[1],
        match_mode="aggregate",
        aggregate_keys="",
    )
    assert "Row 48" in spec_empty.line_signature
    assert "Block 2" in spec_empty.line_signature

    # 4. Custom keys "X, _U" -> X=0x* and _U*
    line_xu = "Cell current X=0x3fff_UPPERRANG_U128 , I=89320nA"
    flds_xu = parse_numeric_fields(line_xu)
    spec_xu = infer_param_spec_from_line(
        line_xu,
        "88. Cell_Current",
        flds_xu[0],
        match_mode="aggregate",
        aggregate_keys="X, _U",
    )
    assert "X=0x*" in spec_xu.line_signature
    assert "_U*" in spec_xu.line_signature

    # 5. scan_param_wafer with aggregate_keys="Row" aggregates across Rows within Block 0 only
    lot = "CUSTOM_KEY_LOT"
    d1 = Die(x=1, y=1, testresult=1, sitedut=1, sysdut=1, order=1, bin=1, site=1, shot=0)
    s1_log = tmp_path / f"{lot}_Wafer01_20260101_S0001.txt"
    s1_log.write_text(
        "\n".join(
            [
                "G:----:----,----:001:############ 71. Leaky_Row test ############",
                "T:0001:0001,0001:001:Pass Leak Row 10 Block 0 (Vcc=2050mV; I=100nA)",
                "T:0001:0001,0001:001:Pass Leak Row 20 Block 0 (Vcc=2050mV; I=250nA)",
                "T:0001:0001,0001:001:Pass Leak Row 30 Block 1 (Vcc=2050mV; I=999nA)",
            ]
        )
        + "\n",
        encoding="ascii",
    )
    store = DatalogStore(search_dir=tmp_path, lot=lot)
    sample_blk0 = "Pass Leak Row 10 Block 0 (Vcc=2050mV; I=100nA)"
    f_blk0 = parse_numeric_fields(sample_blk0)
    spec_blk0 = infer_param_spec_from_line(
        sample_blk0,
        "############ 71. Leaky_Row test ############",
        f_blk0[1],
        match_mode="aggregate",
        aggregation="max",
        aggregate_keys="Row",
    )
    res_blk0 = store.scan_param_wafer([d1], spec_blk0)
    assert len(res_blk0.values) == 1
    assert res_blk0.values[0].value == 250.0
    assert res_blk0.values[0].raw_count == 2
