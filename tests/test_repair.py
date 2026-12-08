"""Tests for bottom-up wafer Repair Info parsing, reverse chunked streaming, and mismatch detection."""

from __future__ import annotations

from pathlib import Path

from vkwmap.core.model import Die
from vkwmap.datalog.index import DatalogStore, _iter_reverse_chunked_multi_find_lines
from vkwmap.datalog.repair import (
    normalize_hex_token,
    parse_cam_no_line,
    parse_ra_after_before_line,
    parse_rblk_cam_used_no,
    parse_rblk_repairable_line,
)


def test_repair_line_parsers_and_hex_normalization() -> None:
    assert normalize_hex_token("0x   e") == ("0xe", 14)
    assert normalize_hex_token("0x  9") == ("0x9", 9)
    assert normalize_hex_token("0x002002") == ("0x2002", 0x2002)
    assert normalize_hex_token("0x0") == ("0x0", 0)

    assert parse_rblk_cam_used_no("rblk_cam_used_no = 2") == "2"
    assert parse_rblk_cam_used_no("RBLK_CAM_USED_NO[0]=3") == "3"
    assert parse_rblk_cam_used_no("rblk_cam_used_no = 0x  2") == "2"
    assert parse_rblk_cam_used_no("rblk_cam_used_no = 0x   0") == "0"
    assert parse_rblk_cam_used_no("rblk_cam_used_no = 0x2") == "2"
    assert parse_rblk_cam_used_no("rblk_cam_used_no = 0x0a") == "a"
    assert parse_rblk_cam_used_no("unrelated line") is None

    rblk = parse_rblk_repairable_line("RA_BLOCK106 repairable; X=0x35000")
    assert rblk is not None
    assert rblk.block == "RA_BLOCK106"
    assert rblk.x_addr == "0x35000"

    # Indexed format & spaced hex match
    assert parse_ra_after_before_line(
        "RA=18, X (After)[0] = 0x9000, X (Before)[0] = 0x9000"
    ) == (18, "X", "0x9000", "0x9000", False)
    assert parse_ra_after_before_line(
        "RA=18, Y (After)[0] = 0x   e, Y (Before)[0] = 0x0e"
    ) == (18, "Y", "0xe", "0xe", False)

    # Unindexed screenshot format & mismatch
    assert parse_ra_after_before_line(
        "RA=4, Y (After) = 0x  9, Y (Before) = 0x  9"
    ) == (4, "Y", "0x9", "0x9", False)
    assert parse_ra_after_before_line(
        "RA=4, X (After) = 0x2002, X (Before) = 0x2003"
    ) == (4, "X", "0x2002", "0x2003", True)

    assert parse_cam_no_line("CAM_No(After)[1]=2, CAM_No(Before)[1]=2") == ("2", "2", False)
    assert parse_cam_no_line("CAM_No(After)[1]=2, CAM_No(Before)[1]=1") == ("2", "1", True)


def test_reverse_chunked_multi_find_lines_edge_cases(tmp_path: Path) -> None:
    log = tmp_path / "rev_edge.txt"
    lines = [
        "G:----:----,----:001:#### HEADER_ALPHA ####",
        "T:0001:0001,0001:001:RA=1, X (After) = 0x10, X (Before) = 0x10\r",
        "T:0001:0001,0001:001:NO_HIT_LINE",
        "T:0001:0001,0001:001:rblk_cam_used_no = 2",
    ]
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

    got = list(
        _iter_reverse_chunked_multi_find_lines(
            log,
            (b"####", b"ra=", b"rblk_cam_used_no"),
            chunk_size=7,
        )
    )
    assert [ln.decode("ascii") for ln in got] == [
        "T:0001:0001,0001:001:rblk_cam_used_no = 2",
        "T:0001:0001,0001:001:RA=1, X (After) = 0x10, X (Before) = 0x10",
        "G:----:----,----:001:#### HEADER_ALPHA ####",
    ]


def test_scan_repair_info_wafer_bottom_up_nested_and_mismatch(tmp_path: Path) -> None:
    log = tmp_path / "REP_S0001.txt"
    log.write_text(
        "\n".join(
            [
                # Earlier (stale) repair blocks for Shot 1 Die 1 — must be overridden by later blocks
                "G:----:----,----:001:############   19. ReadBack_CAMInfo test  ############",
                "T:0001:0010,0020:001:RA=1, X (After)[0] = 0x1111, X (Before)[0] = 0x1111",
                "T:0001:0010,0020:001:rblk_cam_used_no = 1",
                "G:----:----,----:001:############  100. RBLK_Repair_Analysis test  ############",
                "T:0001:0010,0020:001:RA_BLOCK10 repairable; X=0x10000",
                "G:----:----,----:001:<<< Test Time >>>, 100, RBLK_Repair_Analysis, 0.1 ,(S)",
                # Final RBLK_Repair_Analysis for Die 1 (2 blocks) + Die 2 (0 blocks)
                "G:----:----,----:001:############  100. RBLK_Repair_Analysis test  ############",
                "T:0001:0010,0020:001:#&&&&&&&&&&&&&&&# FBLK_NO[dut_count]= 1",
                "T:0001:0010,0020:001:RA_BLOCK106 repairable; X=0x35000",
                "T:0001:0010,0020:001:RA_BLOCK122 repairable; X=0x3d000",
                "T:0001:0010,0020:001:rblk_cam_used_no = 2",
                "G:----:----,----:001:<<< Test Time >>>, 100, RBLK_Repair_Analysis, 0.2 ,(S)",
                # Final ReadBack_CAM with nested same-number Margin_Read_Fuse_Page sub-header
                "G:----:----,----:001://////////////////////// 19, ReadBack_CAMInfo_onlyread_IBLK_check ////////////////////////",
                "G:----:----,----:001:############  19. ReadBack_CAMInfo_onlyread_IBLK test  ############",
                "G:----:----,----:001:############  19. Margin_Read_Fuse_Page test  ############",
                # Die 1: RA=4 & RA=5 all match (including spaced hex)
                "T:0001:0010,0020:001:RA=4, X (After) = 0x2002, X (Before) = 0x2002",
                "T:0001:0010,0020:001:RA=4, Y (After) = 0x  9, Y (Before) = 0x  9",
                "T:0001:0010,0020:001:RA=4, IO(After) = 0x  5, IO(Before) = 0x  5",
                "T:0001:0010,0020:001:RA=5, X (After)[0] = 0x2803, X (Before)[0] = 0x2803",
                "T:0001:0010,0020:001:RA=5, Y (After)[0] = 0x  16, Y (Before)[0] = 0x016",
                "T:0001:0010,0020:001:RA=5, IO(After)[0] = 0x   2, IO(Before)[0] = 0x2",
                "T:0001:0010,0020:001:CAM_No(After)[1]=2, CAM_No(Before)[1]=2",
                # Die 2 (same shot): RA=18 has X mismatch and CAM_No mismatch
                "T:0002:0011,0020:001:RA=18, X (After)[0] = 0x9000, X (Before)[0] = 0x9001",
                "T:0002:0011,0020:001:RA=18, Y (After)[0] = 0x   e, Y (Before)[0] = 0x   e",
                "T:0002:0011,0020:001:RA=18, IO(After)[0] = 0x   5, IO(Before)[0] = 0x   5",
                "T:0002:0011,0020:001:CAM_No(After)[1]=2, CAM_No(Before)[1]=1",
                "G:----:----,----:001:<<< Test Time >>>, 19, ReadBack_CAMInfo_onlyread_IBLK_check, 0.329 ,(S)",
                "E:0001:0010,0020:001:DUT1, @Bin = 1",
                "E:0002:0011,0020:001:DUT2, @Bin = 96",
                # Shot 2 Die 3: no repair info at all (and no rblk_cam_used_no parameter)
                "G:----:----,----:002:############   1. Opens_Check test  ############",
                "E:0001:0012,0021:002:DUT1, @Bin = 1",
            ]
        )
        + "\n",
        encoding="ascii",
    )

    d1 = Die(x=10, y=20, bin=1, testresult=1, site=1, sitedut=1, sysdut=1, shot=0, order=0)
    d2 = Die(x=11, y=20, bin=96, testresult=2, site=1, sitedut=2, sysdut=2, shot=0, order=1)
    d3 = Die(x=12, y=21, bin=1, testresult=1, site=1, sitedut=1, sysdut=1, shot=1, order=2)

    store = DatalogStore(search_dir=tmp_path, lot="REP")
    res = store.scan_repair_info_wafer([d1, d2, d3])

    assert res.cancelled is False
    assert res.total_dies == 3
    assert res.repaired_die_count == 2
    assert res.rblk_die_count == 1
    assert res.mismatch_die_count == 1

    i1, i2, i3 = res.dies
    # Die 1: latest rblk_cam_used_no=2, latest RBLK (106 & 122), latest ReadBack_CAM (RA=4, 5), all matched
    assert i1.rblk_cam_used_no == "2"
    assert [e.display_text() for e in i1.rblk_repairs] == [
        "RA_BLOCK106(0x35000)",
        "RA_BLOCK122(0x3d000)",
    ]
    assert [e.ra for e in i1.cam_repairs] == [4, 5]
    assert i1.cam_repairs[0].display_x() == "0x2002"
    assert i1.cam_repairs[0].display_y() == "0x9"
    assert i1.cam_repairs[0].display_io() == "0x5"
    assert i1.cam_repairs[1].display_y() == "0x16"
    assert i1.cam_repairs[1].display_io() == "0x2"
    assert i1.has_mismatch is False
    assert i1.status_text == "OK"

    # Jump to last ReadBack_CAM header lands on line 14 (NOT stale line 1)
    ext1, line_no = store.extract_die_and_locate_line(
        d1.site,
        d1.sysdut,
        d1.x,
        d1.y,
        d1.shot,
        target_text=i1.jump_target_header(),
        find_last=True,
    )
    assert line_no is not None
    assert line_no > 10
    assert "19. ReadBack_CAMInfo_onlyread_IBLK test" in ext1.lines[line_no - 1]

    # Die 2: no rblk_cam_used_no, X mismatch + CAM_No mismatch
    assert i2.rblk_cam_used_no == ""
    assert len(i2.cam_repairs) == 1
    assert i2.cam_repairs[0].ra == 18
    assert i2.cam_repairs[0].x_mismatch is True
    assert i2.cam_repairs[0].display_x() == "A:0x9000 ≠ B:0x9001"
    assert i2.cam_repairs[0].display_y() == "0xe"
    assert i2.cam_repairs[0].display_io() == "0x5"
    assert i2.cam_no_mismatch is True
    assert i2.has_mismatch is True
    assert i2.status_text == "⚠ Before≠After"

    # Die 3: clean no-repair die
    assert i3.has_repair is False
    assert i3.has_mismatch is False
    assert i3.rblk_cam_used_no == ""
    assert i3.cam_repairs == ()


def test_scan_repair_info_wafer_multi_ra_and_spaced_rblk_hex(tmp_path: Path) -> None:
    log = tmp_path / "MRA_S0001.txt"
    log.write_text(
        "\n".join(
            [
                "G:----:----,----:001:////////////////////////   19, ReadBack_CAMInfo_onlyread_check ////////////////////////",
                "G:----:----,----:001:############   19. ReadBack_CAMInfo_onlyread_check test  ############",
                "T:0011:0029,0022:001:>>> Run_APG(_TM_ENA_EXTUPPER_U128), test time = 0.010070 (S)",
                "T:0011:0029,0022:001:>>> Run_APG(_CAMCELL_INFO_AAG046_BILL), test time = 0.011640 (S)",
                "T:0011:0029,0022:001:RA=16, X (After)[0] = 0x8001, X (Before)[0] = 0x8001 ",
                "T:0011:0029,0022:001:RA=16, Y (After)[0] = 0x  17, Y (Before)[0] = 0x  17 ",
                "T:0011:0029,0022:001:RA=16, IO(After)[0] = 0x   5, IO(Before)[0] = 0x   5 ",
                "T:0011:0029,0022:001:RA=30, X (After)[0] = 0xf000, X (Before)[0] = 0xf000 ",
                "T:0011:0029,0022:001:RA=30, Y (After)[0] = 0x   b, Y (Before)[0] = 0x   b ",
                "T:0011:0029,0022:001:RA=30, IO(After)[0] = 0x   1, IO(Before)[0] = 0x   1 ",
                "T:0011:0029,0022:001:>>> Run_APG(_TM_ENA_EXTLOWER_U128), test time = 0.009420 (S)",
                "T:0011:0029,0022:001:RA=19, X (After)[0] = 0x29801, X (Before)[0] = 0x29801 ",
                "T:0011:0029,0022:001:RA=19, Y (After)[0] = 0x   2, Y (Before)[0] = 0x   2 ",
                "T:0011:0029,0022:001:RA=19, IO(After)[0] = 0x   1, IO(Before)[0] = 0x   1 ",
                "T:0011:0029,0022:001:RA=9, X (After)[0] = 0x34801, X (Before)[0] = 0x34801 ",
                "T:0011:0029,0022:001:RA=9, Y (After)[0] = 0x   f, Y (Before)[0] = 0x   f ",
                "T:0011:0029,0022:001:RA=9, IO(After)[0] = 0x   0, IO(Before)[0] = 0x   0 ",
                "T:0011:0029,0022:001:RA=28, X (After)[1] = 0x3e003, X (Before)[1] = 0x3e003 ",
                "T:0011:0029,0022:001:RA=28, Y (After)[1] = 0x  19, Y (Before)[1] = 0x  19 ",
                "T:0011:0029,0022:001:RA=28, IO(After)[1] = 0x   2, IO(Before)[1] = 0x   2 ",
                "T:0011:0029,0022:001:CAM_No(After)[11]=5, CAM_No(Before)[11]=5 ",
                "T:0011:0029,0022:001:rblk_cam_used_no = 0x  2",
                "G:----:----,----:001:<<< Test Time >>>, 19, ReadBack_CAMInfo_onlyread_check, 8.574470 ,(S)",
                "E:0011:0029,0022:001:DUT11, @Bin = 4",
                # Shot 2: rblk_cam_used_no = 0x   0 is NOT treated as repaired
                "T:0001:0010,0010:002:rblk_cam_used_no = 0x   0",
                "E:0001:0010,0010:002:DUT1, @Bin = 1",
            ]
        )
        + "\n",
        encoding="ascii",
    )

    d_multi = Die(x=29, y=22, bin=4, testresult=2, site=1, sitedut=11, sysdut=11, shot=0, order=0)
    d_zero = Die(x=10, y=10, bin=1, testresult=1, site=1, sitedut=1, sysdut=1, shot=1, order=1)
    store = DatalogStore(search_dir=tmp_path, lot="MRA")
    res = store.scan_repair_info_wafer([d_multi, d_zero])

    assert res.repaired_die_count == 1
    assert res.mismatch_die_count == 0
    m_info, z_info = res.dies
    assert m_info.rblk_cam_used_no == "2"
    assert [c.ra for c in m_info.cam_repairs] == [16, 30, 19, 9, 28]
    assert [(c.display_x(), c.display_y(), c.display_io()) for c in m_info.cam_repairs] == [
        ("0x8001", "0x17", "0x5"),
        ("0xf000", "0xb", "0x1"),
        ("0x29801", "0x2", "0x1"),
        ("0x34801", "0xf", "0x0"),
        ("0x3e003", "0x19", "0x2"),
    ]
    assert z_info.rblk_cam_used_no == "0"
    assert z_info.has_repair is False
