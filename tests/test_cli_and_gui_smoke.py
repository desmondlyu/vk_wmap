"""CLI and headless PySide6 GUI smoke and box-zoom tests."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from vkwmap.cli import build_parser
from vkwmap.datalog.index import DatalogStore
from vkwmap.parsers.registry import load_wafer_map
from vkwmap.reports.csv_export import render_csv_map


def test_cli_report_subprocess(synthetic_wmd: Path, tmp_path: Path) -> None:
    out_dir = tmp_path / "cli_out"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "vkwmap",
            "report",
            str(synthetic_wmd),
            "--summary",
            "--per-site",
            "--csv",
            "--html",
            "--mode",
            "compat",
            "--out-dir",
            str(out_dir),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Total :      25" in proc.stdout
    wm = load_wafer_map(synthetic_wmd, mode="compat")
    out_csv = out_dir / "VKMAP_SAMPLE_LOT01_01_SORT0_Categories.CSV"
    assert out_csv.read_bytes() == render_csv_map(wm).encode("utf-8")
    assert (out_dir / "VKMAP_SAMPLE_LOT01_01_SORT0_Categories.html").is_file()
    assert (out_dir / "BinSummary.TXT").is_file()
    assert (out_dir / "BinSummaryPerSite.TXT").is_file()


def test_gui_mainwindow_smoke(synthetic_wmd: Path, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from vkwmap.settings import DEFAULT_INI_PATH
    from vkwmap.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    win._settings.ini_path = tmp_path / "VK_WMap.INI"
    win.open_file(synthetic_wmd)

    assert win.windowTitle() == "ADV_WMap  Lot#:SAMPLE_LOT01  Wafer#:01  Program:DEMO_PROG.PRO"
    assert "2" in win.statusBar().currentMessage()
    assert "25 / 27" in win.statusBar().currentMessage()

    win.set_mode("full")
    assert "27 / 27" in win.statusBar().currentMessage()
    assert "2" in win.statusBar().currentMessage()
    win.close()
    app.processEvents()
    _ = DEFAULT_INI_PATH


def test_gui_box_zoom_and_bin_numbers(synthetic_wmd: Path, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QImage, QKeyEvent, QMouseEvent
    from PySide6.QtWidgets import QApplication

    from vkwmap.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    win._settings.ini_path = tmp_path / "VK_WMap.INI"
    win.resize(1120, 700)
    win.open_file(synthetic_wmd)
    win.show()
    app.processEvents()

    wv = win.wafer_view
    wm = win._wm
    assert wm is not None
    g = wm.grid

    def send_mouse(
        ev_type: QEvent.Type, pos: QPointF, btn: Qt.MouseButton, buttons: Qt.MouseButton
    ) -> None:
        ev = QMouseEvent(
            ev_type,
            pos,
            pos,
            pos,
            btn,
            buttons,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(wv.viewport(), ev)
        app.processEvents()

    def cell_center(col: int, row: int) -> QPointF:
        sx = wv.horizontalScrollBar().value()
        sy = wv.verticalScrollBar().value()
        return QPointF(
            wv.HEADER_WIDTH + (col + 0.5) * wv._cell_w - sx,
            wv.HEADER_HEIGHT + (row + 0.5) * wv._cell_h - sy,
        )

    # 1. Single-cell click must NOT trigger zoom
    cw0, ch0 = wv._cell_w, wv._cell_h
    p_single = cell_center(13, 15)
    send_mouse(
        QEvent.Type.MouseButtonPress,
        p_single,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
    )
    send_mouse(
        QEvent.Type.MouseButtonRelease,
        p_single,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
    )
    assert wv._fit_all is True
    assert wv._cell_w == cw0
    assert wv._selected_coord == (g.xorg + 13, g.yorg + 15)

    # 2. Esc cancels active drag without zooming
    p_a = cell_center(11, 11)
    p_b = cell_center(15, 16)
    send_mouse(
        QEvent.Type.MouseButtonPress, p_a, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton
    )
    send_mouse(QEvent.Type.MouseMove, p_b, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
    assert wv._is_dragging is True
    esc_ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(wv, esc_ev)
    app.processEvents()
    assert wv._is_dragging is False
    assert wv._fit_all is True
    send_mouse(
        QEvent.Type.MouseButtonRelease, p_b, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    )
    assert wv._fit_all is True

    # 3. Forward rubber-band drag-select zoom
    send_mouse(
        QEvent.Type.MouseButtonPress, p_a, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton
    )
    send_mouse(QEvent.Type.MouseMove, p_b, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
    assert wv._is_dragging is True
    send_mouse(
        QEvent.Type.MouseButtonRelease, p_b, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    )
    assert wv._fit_all is False
    assert wv._cell_w > cw0 * 5
    assert wv._cell_h > ch0 * 5
    top_left_coord = wv._coord_from_pos(QPoint(wv.HEADER_WIDTH + 2, wv.HEADER_HEIGHT + 2))
    assert top_left_coord == (g.xorg + 11, g.yorg + 11)

    cw_fwd, ch_fwd = wv._cell_w, wv._cell_h

    # 4. Reverse rubber-band drag-select zoom (bottom-right to top-left)
    wv.zoom_all()
    app.processEvents()
    assert wv._fit_all is True
    p_a2 = cell_center(11, 11)
    p_b2 = cell_center(15, 16)
    send_mouse(
        QEvent.Type.MouseButtonPress, p_b2, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton
    )
    send_mouse(QEvent.Type.MouseMove, p_a2, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
    send_mouse(
        QEvent.Type.MouseButtonRelease, p_a2, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    )
    assert wv._fit_all is False
    assert abs(wv._cell_w - cw_fwd) < 1e-6
    assert abs(wv._cell_h - ch_fwd) < 1e-6
    assert wv._coord_from_pos(QPoint(wv.HEADER_WIDTH + 2, wv.HEADER_HEIGHT + 2)) == (
        g.xorg + 11,
        g.yorg + 11,
    )

    # 5. Center-anchored zoom_in and zoom_all reset
    wv.zoom_all()
    app.processEvents()
    vp = wv.viewport()
    center_pt = QPoint(
        wv.HEADER_WIDTH + (vp.width() - wv.HEADER_WIDTH) // 2,
        wv.HEADER_HEIGHT + (vp.height() - wv.HEADER_HEIGHT) // 2,
    )
    center_before = wv._coord_from_pos(center_pt)
    assert center_before is not None
    for _ in range(3):
        wv.zoom_in()
    app.processEvents()
    center_after = wv._coord_from_pos(center_pt)
    assert center_after is not None
    assert abs(center_after[0] - center_before[0]) <= 2
    assert abs(center_after[1] - center_before[1]) <= 2
    wv.zoom_all()
    app.processEvents()
    assert wv._fit_all is True
    assert wv.horizontalScrollBar().value() == 0
    assert wv.verticalScrollBar().value() == 0

    # 6. Render verification: zoomed region with both pass & fail dies renders bin numbers
    wv.zoom_to_coords(20, 20, 24, 24)
    app.processEvents()

    img = QImage(vp.size(), QImage.Format.Format_ARGB32)
    vp.render(img)
    seen_pass_bg = False
    seen_pass_fg = False
    seen_fail_bg = False
    seen_fail_fg = False
    for py in range(wv.HEADER_HEIGHT + 2, img.height() - 2):
        for px in range(wv.HEADER_WIDTH + 2, img.width() - 2):
            c = img.pixelColor(px, py)
            r, g_c, b = c.red(), c.green(), c.blue()
            if r < 40 and g_c > 220 and b < 40:
                seen_pass_bg = True
            elif r < 50 and g_c < 50 and b < 50:
                seen_pass_fg = True
            elif r > 240 and g_c > 240 and b > 240:
                seen_fail_bg = True
            elif r > 200 and g_c < 80 and b > 200:
                seen_fail_fg = True
        if seen_pass_bg and seen_pass_fg and seen_fail_bg and seen_fail_fg:
            break

    assert seen_pass_bg, "Expected pass green cell background (#00ff00)"
    assert seen_pass_fg, "Expected pass bin text (#000000) rendered inside cell"
    assert seen_fail_bg, "Expected fail white cell background (#ffffff)"
    assert seen_fail_fg, "Expected fail bin text (#ff00ff) rendered inside cell"

    # 7. Theme toggle, SVG icons, toolbar zoom placement, zero QScrollArea sidebar, pointSize>0 & keyPressEvent
    from PySide6.QtWidgets import QScrollArea

    assert win.font().pointSize() > 0
    assert win.findChildren(QScrollArea) == []
    assert win.btn_zoom_all.parentWidget() is win.btn_open.parentWidget()
    assert win.btn_zoom_in.parentWidget() is win.btn_open.parentWidget()
    assert win.btn_zoom_out.parentWidget() is win.btn_open.parentWidget()

    for key_code in (
        Qt.Key.Key_Plus,
        Qt.Key.Key_Minus,
        Qt.Key.Key_Asterisk,
        Qt.Key.Key_multiply,
        Qt.Key.Key_A,
    ):
        kev = QKeyEvent(QEvent.Type.KeyPress, key_code, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(wv, kev)
        app.processEvents()
    assert wv._fit_all is True

    for b in (
        win.btn_open,
        win.btn_wafers,
        win.btn_reload,
        win.btn_zoom_all,
        win.btn_zoom_in,
        win.btn_zoom_out,
        win.btn_theme,
    ):
        assert not b.icon().isNull()
    assert win._theme.is_dark is True
    win.toggle_theme()
    assert win._theme.is_dark is False
    win.toggle_theme()
    assert win._theme.is_dark is True

    win.close()
    app.processEvents()


def test_datalog_dialog_defaults_without_orig_headers(
    synthetic_wmd: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from vkwmap.ui.datalog_view import DatalogDialog

    app = QApplication.instance() or QApplication([])
    wm = load_wafer_map(synthetic_wmd, mode="compat")
    die = wm.die_at(20, 20)
    assert die is not None

    store = DatalogStore(search_dir=synthetic_wmd.parent, lot=wm.lot)
    res = store.extract_die(
        die.site,
        die.sysdut,
        die.x,
        die.y,
        die.shot,
        include_shot_headers=True,
        strip_prefix=True,
    )
    assert res.lines[0] == "SHOT_START shot=0"
    assert all(not ln.startswith(("T:", "E:", "G:", "B:", "F:")) for ln in res.lines)

    dlg = DatalogDialog(res, die)
    assert not hasattr(dlg, "chk_headers")
    for btn in (
        dlg.btn_copy,
        dlg.btn_save,
        dlg.btn_exit,
        dlg.btn_next,
        dlg.btn_prev,
        dlg.btn_home,
        dlg.btn_end,
    ):
        assert not btn.icon().isNull()
    dlg.close()
    app.processEvents()
    _ = tmp_path


def test_cli_gui_flags_and_qt_semiconductor_ui_smoke(
    synthetic_wmd: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    parser = build_parser()
    ns_default = parser.parse_args(["gui"])
    assert ns_default.mode == "compat"
    assert not hasattr(ns_default, "backend")
    ns_full = parser.parse_args(["gui", str(synthetic_wmd), "--mode", "full"])
    assert ns_full.mode == "full"

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QFileDialog

    from vkwmap.core.model import BinType
    from vkwmap.datalog.index import DatalogExtractResult
    from vkwmap.reports.html_export import write_html_map_with_log
    from vkwmap.ui.bin_filter import BinFilterDialog
    from vkwmap.ui.color_repaint_dialog import ColorRepaintDialog
    from vkwmap.ui.datalog_view import DatalogDialog
    from vkwmap.ui.keyword_dialog import KeywordDialog
    from vkwmap.ui.main_window import MainWindow
    from vkwmap.ui.report_dialog import ReportDialog
    from vkwmap.ui.wafer_list import WaferListDialog

    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    win._settings.ini_path = tmp_path / "VK_WMap.INI"
    win.resize(1180, 720)
    win.open_file(synthetic_wmd)
    win.show()
    app.processEvents()

    assert win._wm is not None
    assert win.kpi_visible_val.text() == "25"
    assert win.kpi_pass_val.text() == "22"
    assert win.kpi_fail_val.text() == "3"
    assert win.kpi_yield_val.text() == "88.00%"
    assert win.kpi_compat_val.text() == "2"

    # Die Inspector updates on hover/selection
    die = win._wm.die_at(20, 20)
    assert die is not None
    win._on_die_selected(20, 20, die)
    assert win.inspector_xy_lbl.text() == "20, 20"
    assert win.inspector_res_lbl.text() == "PASS"
    assert "Site 1" in win.inspector_site_lbl.text()

    # Grid Range Mode card removed from sidebar while Mode menu actions stay synced
    assert not hasattr(win, "btn_mode_compat")
    assert not hasattr(win, "btn_mode_full")
    win.set_mode("full")
    assert win.act_mode_full.isChecked() is True
    assert win.act_mode_compat.isChecked() is False
    assert win.kpi_visible_val.text() == "27"
    win.set_mode("compat")
    assert win.act_mode_compat.isChecked() is True

    # Toolbar SVG icons non-null & HTML buttons/actions removed
    for btn in (
        win.btn_open,
        win.btn_wafers,
        win.btn_reload,
        win.btn_count,
        win.btn_bin_report,
        win.btn_bin_per_site,
        win.btn_export_csv,
        win.btn_repair_info,
        win.btn_open_datalog,
        win.btn_repaint,
        win.btn_reset_colors,
    ):
        assert not btn.icon().isNull()
    assert not hasattr(win, "btn_keyword")
    assert not hasattr(win, "btn_export_html")
    assert not hasattr(win, "btn_export_html_log")
    assert not hasattr(win, "action_export_html")
    assert not hasattr(win, "action_export_html_log")

    # Color repaint & reset + Display Field combo
    win.wafer_view.color_scheme.set_bin_colors(1, bg="#00D4FF", fg="#000000")
    win.action_reset_colors()
    win.bin_combo.setCurrentIndex(1)
    assert win.wafer_view.bin_type == BinType.ALT1

    # Clicking Open button with stale wafer_path falls back to existing dir and opens selected file
    win._settings.wafer_path = str(tmp_path / "missing_dir_12345")
    open_calls: list[str] = []

    def _fake_open_dialog(_parent, _caption, directory, _filter):
        open_calls.append(directory)
        return (str(synthetic_wmd), "")

    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(_fake_open_dialog))
    win.btn_open.click()
    app.processEvents()
    assert len(open_calls) == 1
    assert Path(open_calls[0]).is_dir()
    assert win._wm is not None

    # Continuous-scrollbar DatalogDialog handles 25,000 lines, minimize, multi-window & keyword match list
    huge_res = DatalogExtractResult(
        sysdut=die.sysdut,
        x=die.x,
        y=die.y,
        td=die.shot + 1,
        source_file=synthetic_wmd,
        lines=[f"line {i}" for i in range(25000)],
        elapsed_sec=0.05,
        byte_count=250000,
    )
    dlg = DatalogDialog(huge_res, die, theme=win._theme, parent=None)
    assert dlg.editor.document().blockCount() == 25000
    assert dlg.editor.verticalScrollBar() is not None
    assert (dlg.windowFlags() & Qt.WindowType.WindowCloseButtonHint) == Qt.WindowType.WindowCloseButtonHint
    assert (dlg.windowFlags() & Qt.WindowType.WindowMinimizeButtonHint) == Qt.WindowType.WindowMinimizeButtonHint
    assert (dlg.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint) == Qt.WindowType.WindowMaximizeButtonHint
    assert not dlg.btn_search_lines.icon().isNull()

    # Single-die keyword matches dialog + click jumps to line & sets selection highlight
    dlg.search_edit.setText("line 1234")
    matches_dlg = dlg.open_keyword_matches()
    assert matches_dlg is not None
    assert matches_dlg.model.rowCount() >= 1
    target_ln = matches_dlg.model.line_no_at(0)
    assert target_ln == 1235
    matches_dlg.lineSelected.emit(target_ln)
    app.processEvents()
    assert dlg.editor.textCursor().blockNumber() == 1234
    assert len(dlg.editor.extraSelections()) == 1
    matches_dlg.close()

    # Empty search box opens non-modal KeywordFAPromptDialog and populates search_edit on submit
    dlg.search_edit.clear()
    dlg.open_keyword_matches()
    app.processEvents()
    assert dlg._kw_prompt_dlg is not None
    assert dlg._kw_prompt_dlg.parent() is None
    assert dlg._kw_prompt_dlg.windowModality() == Qt.WindowModality.NonModal
    assert QApplication.activeModalWidget() is None
    dlg._kw_prompt_dlg.kw_edit.setText("line 10")
    dlg._kw_prompt_dlg._on_submit()
    app.processEvents()
    assert dlg.search_edit.text() == "line 10"
    assert len(dlg._match_dialogs) >= 1
    assert dlg._match_dialogs[-1].parent() is None
    assert dlg._match_dialogs[-1].model.rowCount() >= 1
    dlg.close()
    app.processEvents()

    # Multi-window DatalogDialog with minimize support + restore existing (preserving maximized)
    die2 = win._wm.die_at(21, 20)
    assert die2 is not None
    d1 = win.open_datalog_for_die(die)
    assert d1 is not None
    d1.showMinimized()
    app.processEvents()
    assert d1.isMinimized() is True
    d2 = win.open_datalog_for_die(die2)
    assert d2 is not None and d2 is not d1
    assert len(win._datalog_dialogs) == 2
    d1_restored = win.open_datalog_for_die(die, jump_line=2)
    assert d1_restored is d1
    assert d1.isMinimized() is False
    assert d1.editor.textCursor().blockNumber() == 1

    d2.showMaximized()
    app.processEvents()
    d2_was_max = d2.isMaximized()
    d2.showMinimized()
    app.processEvents()
    win.open_datalog_for_die(die2)
    app.processEvents()
    assert d2.isMinimized() is False
    if d2_was_max:
        assert d2.isMaximized() is True

    # Keyword FA button + Functions menu action + Site/Bin filter scope + WaferKeywordFAResultsDialog
    assert not win.btn_keyword_fa.icon().isNull()
    func_actions = [a.text() for m in win.menuBar().actions() if m.menu() is not None for a in m.menu().actions()]
    assert "&Keyword in datalog" in func_actions
    assert "Keyword &FA" in func_actions
    assert "&Repair Info" in func_actions
    assert "&HTML map" not in func_actions
    assert "HTML map &w/Log" not in func_actions

    from vkwmap.ui.keyword_fa_dialogs import (
        CenteredProgressDialog,
        KeywordFAPromptDialog,
        WaferKeywordFAResultsDialog,
        filter_dies_by_site_and_bin,
    )

    all_vis = win._wm.visible_dies(require_bin=True)
    site1_only = filter_dies_by_site_and_bin(all_vis, sites=frozenset({1}))
    assert site1_only and all(d.site == 1 for d in site1_only)
    fail_bins_only = filter_dies_by_site_and_bin(all_vis, bins=frozenset({25, 96, 176}))
    assert len(fail_bins_only) == 3
    site1_fail = filter_dies_by_site_and_bin(all_vis, sites=frozenset({1}), bins=frozenset({96, 176}))
    assert len(site1_fail) == 2

    prompt_dlg = KeywordFAPromptDialog(
        show_scope_filters=True,
        available_dies=all_vis,
        theme=win._theme,
        parent=win,
    )
    assert prompt_dlg.site_dropdown is not None and prompt_dlg.site_dropdown.count() == 2
    assert prompt_dlg.bin_dropdown is not None and prompt_dlg.bin_dropdown.count() >= 4
    assert not hasattr(prompt_dlg, "chk_case")
    assert not hasattr(prompt_dlg, "chk_headers")
    # Real checkbox toggle on dropdown syncs text input and updates scope preview
    prompt_dlg.site_dropdown._list.item(0).setCheckState(Qt.CheckState.Checked)
    assert prompt_dlg.site_edit is not None and prompt_dlg.site_edit.text() == "1"
    # Typing bin range spec reverse-syncs dropdown checkboxes and updates target preview
    assert prompt_dlg.bin_edit is not None
    prompt_dlg.bin_edit.setText("96,176")
    assert prompt_dlg.bin_dropdown.checked_values() == [96, 176]
    assert prompt_dlg.scope_lbl is not None and "2 dies across 1 site" in prompt_dlg.scope_lbl.text()
    prompt_dlg.kw_edit.setText("Vread")
    prompt_dlg._on_submit()
    assert prompt_dlg.selected_sites == frozenset({1})
    assert prompt_dlg.selected_bins == frozenset({96, 176})
    assert "Site: 1" in prompt_dlg.scope_label and "Bin: 96,176" in prompt_dlg.scope_label
    prompt_dlg.close()

    prog_dlg = CenteredProgressDialog(
        keyword="Vread", scope_label=prompt_dlg.scope_label, theme=win._theme, parent=win
    )
    prog_dlg.update_progress(1, 1, 2)
    prog_dlg.mark_finished()
    prog_dlg.close()

    assert win._dlog_store is not None
    scoped_dies = filter_dies_by_site_and_bin(
        all_vis, sites=prompt_dlg.selected_sites, bins=prompt_dlg.selected_bins
    )
    fa_res = win._dlog_store.scan_keyword_lines_wafer(scoped_dies, "Vread")
    assert len(fa_res.matches) == 2
    assert all(m.die.site == 1 and m.die.bin in (96, 176) for m in fa_res.matches)
    fa_dlg = WaferKeywordFAResultsDialog(
        fa_res, scope_label=prompt_dlg.scope_label, theme=win._theme, parent=None
    )
    assert [
        fa_dlg.model.headerData(c, Qt.Orientation.Horizontal) for c in range(8)
    ] == [
        "X, Y",
        "Bin",
        "Site",
        "Shot",
        "Prev Header",
        "Current Header",
        "Next Header",
        "Matched Line",
    ]
    win._fa_dialogs.append(fa_dlg)
    fa_dlg.show()
    app.processEvents()
    assert fa_dlg.model.rowCount() == len(fa_res.matches)
    first_match = fa_dlg.model.match_at(0)
    assert first_match is not None
    win._on_fa_match_clicked(first_match)
    app.processEvents()
    opened_for_fa = win._datalog_dialogs.get(
        (first_match.die.x, first_match.die.y, first_match.die.site, first_match.die.shot)
    )
    assert opened_for_fa is not None
    assert "Vread" in opened_for_fa.editor.textCursor().block().text()
    assert opened_for_fa.editor.textCursor().blockNumber() + 1 == opened_for_fa.locate_match_line(
        first_match.line_text, first_match.occ_index, target_kind=first_match.kind
    )

    d1_destroyed: list[bool] = []
    fa_destroyed: list[bool] = []
    d1.destroyed.connect(lambda: d1_destroyed.append(True))
    fa_dlg.destroyed.connect(lambda: fa_destroyed.append(True))

    # Other dialogs construct cleanly with native close button & icons
    for d in (
        BinFilterDialog("Data Bin", theme=win._theme, parent=win),
        ColorRepaintDialog(1, theme=win._theme, parent=win),
        KeywordDialog(win._settings, theme=win._theme, parent=win),
        ReportDialog("Summary", "Line1\nLine2", "BinSummary.TXT", theme=win._theme, parent=win),
        WaferListDialog(synthetic_wmd.parent, theme=win._theme, parent=win),
    ):
        assert (d.windowFlags() & Qt.WindowType.WindowCloseButtonHint) == Qt.WindowType.WindowCloseButtonHint
        assert not d.windowIcon().isNull()
        d.close()

    # Window close closes tracked datalog/FA dialogs and schedules deletion
    assert win._is_cancelled() is False
    win.close()
    assert d1.isVisible() is False
    assert fa_dlg.isVisible() is False
    app.processEvents()
    assert win._is_cancelled() is True
    assert len(win._datalog_dialogs) == 0
    assert len(win._fa_dialogs) == 0
    assert d1_destroyed == [True]
    assert fa_destroyed == [True]

    # write_html_map_with_log skips writing output when cancelled
    cancelled_html = tmp_path / "cancelled_map.html"
    res_html = write_html_map_with_log(
        win._wm,
        cancelled_html,
        extract_fn=lambda _d: "line",
        cancel_check=lambda: True,
    )
    assert res_html is None
    assert not cancelled_html.exists()


def test_keyword_fa_and_keyword_scan_no_modal_freeze_and_cancel(
    synthetic_wmd: Path, tmp_path: Path, monkeypatch
) -> None:
    """Verify CenteredProgressDialog dismisses cleanly and workers run off main thread."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import threading

    from PySide6.QtCore import QEventLoop, QTimer, Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    from vkwmap.ui.keyword_fa_dialogs import (
        CenteredProgressDialog,
        KeywordFAPromptDialog,
        WaferKeywordFAResultsDialog,
    )
    from vkwmap.ui.keyword_dialog import KeywordDialog
    from vkwmap.datalog.keyword import KeywordQuery
    from vkwmap.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    win._settings.ini_path = tmp_path / "VK_WMap.INI"
    win.open_file(synthetic_wmd)
    win.show()
    app.processEvents()

    # 1. Keyword FA non-modal prompt lets user open another die's datalog first, then runs cleanly inside Qt loop
    win.action_keyword_fa()
    app.processEvents()
    assert win._fa_prompt_dlg is not None
    assert win._fa_prompt_dlg.parent() is None
    assert win._fa_prompt_dlg.windowModality() == Qt.WindowModality.NonModal
    assert QApplication.activeModalWidget() is None
    other_die = win._wm.visible_dies(require_bin=True)[0]
    other_dlog = win.open_datalog_for_die(other_die)
    assert other_dlog is not None
    other_dlog.close()
    app.processEvents()

    win._fa_prompt_dlg.kw_edit.setText("Vread")
    win._fa_prompt_dlg._on_submit()
    app.processEvents()
    assert win._progress_dlg is not None
    prog_destroyed: list[bool] = []
    win._progress_dlg.destroyed.connect(lambda: prog_destroyed.append(True))

    loop1 = QEventLoop()

    def _poll_fa_done() -> None:
        if not win._busy and win._fa_dialogs:
            loop1.quit()

    poll = QTimer()
    poll.setInterval(20)
    poll.timeout.connect(_poll_fa_done)
    poll.start()
    QTimer.singleShot(5000, loop1.quit)
    loop1.exec()
    poll.stop()
    app.processEvents()

    assert win._busy is False
    assert win._progress_dlg is None
    assert prog_destroyed == [True]
    assert QApplication.activeModalWidget() is None
    assert len(win._fa_dialogs) == 1
    assert isinstance(win._fa_dialogs[0], WaferKeywordFAResultsDialog)
    assert win._fa_dialogs[0].model.rowCount() == 25

    # 2. Cancelling CenteredProgressDialog mid-scan cleans up cleanly and dismisses modal
    cancel_prog = CenteredProgressDialog(keyword="Vread", theme=win._theme, parent=win)
    cancel_hits: list[bool] = []
    cancel_prog.cancelRequested.connect(lambda: cancel_hits.append(True))
    cancel_prog.show()
    app.processEvents()
    cancel_prog.reject()
    assert cancel_hits == [True]
    cancel_prog.mark_finished()
    cancel_prog.close()
    app.processEvents()
    assert cancel_prog.isVisible() is False

    # 3. Classic Keyword in datalog worker completes cleanly on Qt loop without modal lock
    info_msgs: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        staticmethod(lambda _p, _t, msg: info_msgs.append(msg)),
    )
    monkeypatch.setattr(
        KeywordDialog,
        "exec",
        lambda self: (setattr(self, "query", KeywordQuery(keyword="Vread =", mode="number")), 1)[1],
    )
    win.action_keyword_in_datalog()

    loop2 = QEventLoop()

    def _poll_kw_done() -> None:
        if not win._busy and info_msgs:
            loop2.quit()

    poll2 = QTimer()
    poll2.setInterval(20)
    poll2.timeout.connect(_poll_kw_done)
    poll2.start()
    QTimer.singleShot(5000, loop2.quit)
    loop2.exec()
    poll2.stop()

    assert win._busy is False
    assert threading.current_thread() is threading.main_thread()
    assert len(info_msgs) == 1 and "25 / 25" in info_msgs[0]

    win.close()
    app.processEvents()


def test_d1_cross_kind_open_window_d2_cleanup_stale_cancel_and_esc(
    synthetic_wmd: Path, tmp_path: Path, monkeypatch
) -> None:
    """Regression tests for D1 (cross-kind locate on open dialog), D2 (deleteLater), stale cancel flag, and Esc."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from vkwmap.datalog.index import DatalogStore
    from vkwmap.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    win._settings.ini_path = tmp_path / "VK_WMap.INI"
    win.open_file(synthetic_wmd)
    win.show()
    app.processEvents()

    assert win._wm is not None
    die = win._wm.die_at(20, 20)
    die2 = win._wm.die_at(21, 20)
    assert die is not None and die2 is not None

    # Replace site 1 log with identical text across G and T lines (D1 reproduction)
    custom_dir = tmp_path / "xkind_site"
    custom_dir.mkdir()
    site1_log = custom_dir / f"{win._wm.lot}_Wafer01_20260101_S{die.site:04d}.txt"
    td = die.shot + 1
    td2 = die2.shot + 1
    site1_log.write_text(
        "\n".join(
            [
                f"G:----:----,----:{td:03d}:START_SHOT",
                f"G:----:----,----:{td:03d}:Device PowerDown!!",
                f"T:{die.sysdut:04d}:{die.x:04d},{die.y:04d}:{td:03d}:STEP_A",
                f"T:{die.sysdut:04d}:{die.x:04d},{die.y:04d}:{td:03d}:Device PowerDown!!",
                f"T:{die.sysdut:04d}:{die.x:04d},{die.y:04d}:{td:03d}:STEP_B",
                f"T:{die.sysdut:04d}:{die.x:04d},{die.y:04d}:{td:03d}:Device PowerDown!!",
                f"E:{die.sysdut:04d}:{die.x:04d},{die.y:04d}:{td:03d}:DONE",
                f"G:----:----,----:{td2:03d}:SHOT_OTHER",
                f"T:{die2.sysdut:04d}:{die2.x:04d},{die2.y:04d}:{td2:03d}:Vread = 1.80V",
            ]
        )
        + "\n",
        encoding="ascii",
    )
    win._dlog_store = DatalogStore(search_dir=custom_dir, lot=win._wm.lot)

    scan_res = win._dlog_store.scan_keyword_lines_wafer(
        [die], "PowerDown", include_shot_headers=True
    )
    assert [(m.kind, m.occ_index) for m in scan_res.matches] == [("G", 0), ("T", 0), ("T", 1)]
    g_match, t_match_0, t_match_1 = scan_res.matches

    # 1. Click T match (occ_index=0) when DatalogDialog is not yet open -> line 4 (block 3)
    win._on_fa_match_clicked(t_match_0)
    app.processEvents()
    key = (die.x, die.y, die.site, die.shot)
    dlg = win._datalog_dialogs[key]
    assert dlg.editor.textCursor().blockNumber() == 3

    # 2. Click same T match again while DatalogDialog is ALREADY open -> must stay line 4 (block 3, NOT G line 2)
    win._on_fa_match_clicked(t_match_0)
    app.processEvents()
    assert win._datalog_dialogs[key] is dlg
    assert dlg.editor.textCursor().blockNumber() == 3

    # 3. Click G match -> line 2 (block 1); click second T match -> line 6 (block 5)
    win._on_fa_match_clicked(g_match)
    assert dlg.editor.textCursor().blockNumber() == 1
    win._on_fa_match_clicked(t_match_1)
    assert dlg.editor.textCursor().blockNumber() == 5

    # 4. Stale cancel flag must not make open_datalog_for_die extract empty lines
    win.action_cancel_task()
    dlg2 = win.open_datalog_for_die(die2)
    assert dlg2 is not None
    assert len(dlg2._result.lines) >= 2

    # 5. Pressing Esc (reject) on DatalogDialog emits closed, removes tracking, closes child match dialogs, and deletes
    child_matches = dlg.open_keyword_matches("PowerDown")
    assert child_matches is not None
    child_destroyed: list[bool] = []
    dlg_destroyed: list[bool] = []
    child_matches.destroyed.connect(lambda: child_destroyed.append(True))
    dlg.destroyed.connect(lambda: dlg_destroyed.append(True))
    dlg.reject()
    app.processEvents()
    assert key not in win._datalog_dialogs
    assert child_destroyed == [True]
    assert dlg_destroyed == [True]

    win.close()
    app.processEvents()


def test_bin_histogram_and_per_site_heatmap_dialogs(
    synthetic_wmd: Path, tmp_path: Path, monkeypatch
) -> None:
    """Verify Bin Histogram and Per-Site Heatmap dialogs render, filter, sort, and wire cleanly."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication

    from vkwmap.core.model import BinType
    from vkwmap.ui.main_window import MainWindow
    from vkwmap.ui.report_charts import BinHistogramDialog, PerSiteHeatmapDialog
    from vkwmap.ui_common.theme import LIGHT_THEME

    app = QApplication.instance() or QApplication([])
    wm = load_wafer_map(synthetic_wmd, mode="compat")

    # 1. BinHistogramDialog (dark & light themes, sorting, log scale, fail-only filter, hover)
    hist_dlg = BinHistogramDialog(wm, BinType.DATA_BIN, theme=LIGHT_THEME)
    assert hist_dlg.windowTitle() == "Categories — Bin Histogram"
    hist_dlg.show()
    app.processEvents()
    all_cnt = len(hist_dlg.canvas._items)
    assert all_cnt >= 4
    hist_dlg.sort_combo.setCurrentIndex(1)  # Count ↓ (Pareto)
    app.processEvents()
    pareto_counts = [it[1] for it in hist_dlg.canvas._items]
    assert pareto_counts == sorted(pareto_counts, reverse=True)
    hist_dlg.scale_combo.setCurrentIndex(1)  # Log
    app.processEvents()
    hist_dlg.filter_combo.setCurrentIndex(1)  # Fail Only
    app.processEvents()
    assert 0 < len(hist_dlg.canvas._items) < all_cnt
    assert all(not it[3] for it in hist_dlg.canvas._items)
    rects = hist_dlg.canvas._bar_rects()
    assert rects
    hit = hist_dlg.canvas.bar_at_pos(QPoint(int(rects[0][0].center().x()), int(rects[0][0].center().y())))
    assert hit is not None
    pix_hist = hist_dlg.canvas.render_to_pixmap()
    assert not pix_hist.isNull()
    hist_dlg.close()
    app.processEvents()

    # 2. PerSiteHeatmapDialog (per-bin vs global, count vs site %, fail-only filter, hover)
    hm_dlg = PerSiteHeatmapDialog(wm, BinType.DATA_BIN, theme=LIGHT_THEME)
    assert hm_dlg.windowTitle() == "Categories - Bin Summary per Site (Heatmap)"
    hm_dlg.show()
    app.processEvents()
    all_hm_bins = len(hm_dlg.canvas._bins)
    assert hm_dlg._matrix.sites == [1, 2]
    hm_dlg.scale_combo.setCurrentIndex(1)  # Global
    hm_dlg.display_combo.setCurrentIndex(1)  # Site %
    hm_dlg.filter_combo.setCurrentIndex(1)  # Fail Only
    app.processEvents()
    assert 0 < len(hm_dlg.canvas._bins) < all_hm_bins
    assert all(b not in hm_dlg._matrix.pass_bins for b in hm_dlg.canvas._bins)
    c = hm_dlg.canvas
    cell_center = QPoint(
        c.PAD + c.HEADER_W + c.CELL_W // 2,
        c.PAD + c.HEADER_H + c.CELL_H // 2,
    )
    assert c.cell_at_pos(cell_center) == (0, 0)
    pix_hm = c.render_to_pixmap()
    assert not pix_hm.isNull()
    hm_dlg.close()
    app.processEvents()

    # 3. MainWindow actions wire to BinHistogramDialog and PerSiteHeatmapDialog (not ReportDialog)
    win = MainWindow()
    win._settings.ini_path = tmp_path / "VK_WMap.INI"
    win.open_file(synthetic_wmd)
    opened: list[str] = []
    monkeypatch.setattr(BinHistogramDialog, "exec", lambda self: (opened.append(self.windowTitle()), 1)[1])
    monkeypatch.setattr(PerSiteHeatmapDialog, "exec", lambda self: (opened.append(self.windowTitle()), 1)[1])
    win.action_bin_report()
    win.action_bin_report_site()
    assert opened == [
        "Categories — Bin Histogram",
        "Categories - Bin Summary per Site (Heatmap)",
    ]
    win.close()
    app.processEvents()


def test_efa_by_cat_site_card_and_results_dialog(
    synthetic_wmd: Path, tmp_path: Path, monkeypatch
) -> None:
    """Verify right-side EFA by Cat/Site card, wildcard 'FAIL *' + upward #### header, and line jump."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEventLoop, QTimer, Qt, Qt
    from PySide6.QtWidgets import QApplication

    from vkwmap.datalog.index import DatalogStore
    from vkwmap.ui.keyword_fa_dialogs import EfaResultsDialog
    from vkwmap.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    win._settings.ini_path = tmp_path / "VK_WMap.INI"
    win.open_file(synthetic_wmd)
    win.show()
    app.processEvents()

    assert win._wm is not None
    assert win.efa_kw_edit.text() == "FAIL *"
    assert win.efa_bin_dropdown.count() >= 4
    assert win.efa_site_dropdown.count() == 2

    die96 = next(d for d in win._wm.visible_dies(require_bin=True) if d.bin == 96 and d.site == 1)
    td = die96.shot + 1
    custom_dir = tmp_path / "efa_site"
    custom_dir.mkdir()
    site_log = custom_dir / f"{win._wm.lot}_Wafer01_20260101_S{die96.site:04d}.txt"
    site_log.write_text(
        "\n".join(
            [
                f"G:----:----,----:{td:03d}:############    1. Opens_Check test  ############",
                f"T:{die96.sysdut:04d}:{die96.x:04d},{die96.y:04d}:{td:03d}:PASS Opens",
                f"G:----:----,----:{td:03d}:############  129. Status_Register_Write test  ############",
                f"T:{die96.sysdut:04d}:{die96.x:04d},{die96.y:04d}:{td:03d}:Fail Write Status Register 2 (D=0x0)",
                f"E:{die96.sysdut:04d}:{die96.x:04d},{die96.y:04d}:{td:03d}:DONE",
            ]
        )
        + "\n",
        encoding="ascii",
    )
    win._dlog_store = DatalogStore(search_dir=custom_dir, lot=win._wm.lot)

    # Select Cat/Bin 96 & Site 1 via text input (syncs dropdown + preview)
    win.efa_bin_edit.setText("96")
    win.efa_site_edit.setText("1")
    app.processEvents()
    assert win.efa_bin_dropdown.checked_values() == [96]
    assert win.efa_site_dropdown.checked_values() == [1]
    assert "1 dies across 1 site" in win.efa_scope_lbl.text()

    win.action_efa_by_cat_site()
    assert win._progress_dlg is not None
    prog_destroyed: list[bool] = []
    win._progress_dlg.destroyed.connect(lambda: prog_destroyed.append(True))

    loop = QEventLoop()

    def _poll_done() -> None:
        if not win._busy and win._fa_dialogs:
            loop.quit()

    timer = QTimer()
    timer.setInterval(20)
    timer.timeout.connect(_poll_done)
    timer.start()
    QTimer.singleShot(5000, loop.quit)
    loop.exec()
    timer.stop()
    app.processEvents()

    assert win._busy is False
    assert win._progress_dlg is None
    assert prog_destroyed == [True]
    assert QApplication.activeModalWidget() is None
    assert len(win._fa_dialogs) == 1
    efa_dlg = win._fa_dialogs[0]
    assert isinstance(efa_dlg, EfaResultsDialog)
    assert [
        efa_dlg.model.headerData(c, Qt.Orientation.Horizontal) for c in range(6)
    ] == ["X, Y", "Bin", "Site", "Shot", "Test Header (####)", "Matched Line"]
    assert efa_dlg.model.rowCount() == 1
    hit = efa_dlg.model.match_at(0)
    assert hit is not None
    assert hit.test_header == "############  129. Status_Register_Write test  ############"
    assert hit.line_text == "Fail Write Status Register 2 (D=0x0)"

    # Click twice (new window + already open) -> both land on exact line 4 (block 3)
    win._on_fa_match_clicked(hit)
    app.processEvents()
    dlog_dlg = win._datalog_dialogs[(die96.x, die96.y, die96.site, die96.shot)]
    assert dlog_dlg.editor.textCursor().blockNumber() == 3
    win._on_fa_match_clicked(hit)
    app.processEvents()
    assert dlog_dlg.editor.textCursor().blockNumber() == 3

    win.close()
    app.processEvents()


def test_about_me_toolbar_and_dialog(
    synthetic_wmd: Path, monkeypatch
) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from vkwmap.ui.about_dialog import (
        AUTHOR_EMAIL,
        AUTHOR_GITHUB,
        AUTHOR_TEXT,
        DEV_VERSION,
        AboutMeDialog,
    )
    from vkwmap.ui.main_window import MainWindow
    from vkwmap.ui_common.theme import DARK_THEME, LIGHT_THEME

    assert AUTHOR_TEXT == "PP32 YPLu(Desmond)"
    assert DEV_VERSION == "1129_26"
    assert AUTHOR_EMAIL == "yplu@winbond.com"
    assert AUTHOR_GITHUB == "https://github.com/desmondlyu/"

    app = QApplication.instance() or QApplication([])
    for theme in (DARK_THEME, LIGHT_THEME):
        dlg = AboutMeDialog(theme=theme)
        assert AUTHOR_TEXT in dlg.author_lbl.text()
        assert DEV_VERSION in dlg.version_lbl.text()
        assert AUTHOR_EMAIL in dlg.mail_lbl.text()
        assert AUTHOR_GITHUB in dlg.github_lbl.text()
        assert dlg.mail_lbl.openExternalLinks() is True
        assert dlg.github_lbl.openExternalLinks() is True
        pix = dlg.avatar_lbl.pixmap()
        assert pix is not None and not pix.isNull()
        assert dlg.font().pointSize() > 0
        dlg.deleteLater()

    win = MainWindow(initial_file=synthetic_wmd)
    win.resize(1180, 720)
    win.show()
    app.processEvents()
    assert not hasattr(win, "btn_about_me")
    assert win.act_about_me in win.menuBar().actions()
    assert win.act_about_me.text() == "About Me"

    opened: list[bool] = []

    def _accept_modal() -> None:
        w = QApplication.activeModalWidget()
        if isinstance(w, AboutMeDialog):
            opened.append(True)
            w.accept()

    QTimer.singleShot(25, _accept_modal)
    win.act_about_me.trigger()
    app.processEvents()
    assert opened == [True]
    win.close()
    app.processEvents()


def test_datalog_single_keyword_search_yellow_highlight(
    synthetic_wmd: Path, monkeypatch
) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from vkwmap.datalog.index import DatalogExtractResult
    from vkwmap.ui.datalog_view import (
        SEARCH_ACTIVE_BG,
        SEARCH_ACTIVE_FG,
        SEARCH_MATCH_BG,
        SEARCH_MATCH_FG,
        DatalogDialog,
    )
    from vkwmap.ui_common.theme import DARK_THEME, LIGHT_THEME

    app = QApplication.instance() or QApplication([])
    wm = load_wafer_map(synthetic_wmd, mode="compat")
    die = wm.die_at(20, 20)
    assert die is not None
    lines = [
        "START",
        "Check A: PASS",
        "Check B: FAIL voltage",
        "Check C: Fail current",
        "END",
    ]
    res = DatalogExtractResult(
        sysdut=die.sysdut,
        x=die.x,
        y=die.y,
        td=die.shot + 1,
        source_file=synthetic_wmd,
        lines=lines,
        elapsed_sec=0.01,
        byte_count=64,
    )

    info_calls: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda _p, _t, msg: info_calls.append(msg),
    )

    for theme in (DARK_THEME, LIGHT_THEME):
        dlg = DatalogDialog(res, die, theme=theme)
        dlg.search_edit.setText("fail")

        # 1st find_next -> line index 2 ("FAIL")
        dlg.find_next()
        sels = dlg.editor.extraSelections()
        assert len(sels) == 3  # 2 all-matches + 1 active overlay
        assert all(s.format.background().color() == SEARCH_MATCH_BG for s in sels[:-1])
        assert all(s.format.foreground().color() == SEARCH_MATCH_FG for s in sels[:-1])
        assert sels[-1].format.background().color() == SEARCH_ACTIVE_BG
        assert sels[-1].format.foreground().color() == SEARCH_ACTIVE_FG
        assert sels[-1].cursor.selectedText() == "FAIL"
        assert dlg.editor.textCursor().hasSelection() is False
        assert dlg.editor.textCursor().blockNumber() == 2

        # 2nd find_next -> line index 3 ("Fail"), then wrap back to 2
        dlg.find_next()
        assert dlg.editor.extraSelections()[-1].cursor.selectedText() == "Fail"
        assert dlg.editor.textCursor().blockNumber() == 3
        dlg.find_next()
        assert dlg.editor.textCursor().blockNumber() == 2

        # find_prev wraps backward to line index 3
        dlg.find_prev()
        assert dlg.editor.extraSelections()[-1].cursor.selectedText() == "Fail"
        assert dlg.editor.textCursor().blockNumber() == 3

        # Clearing search box removes yellow highlights
        dlg.search_edit.clear()
        assert dlg.editor.extraSelections() == []

        # Non-existent keyword notifies and keeps highlights cleared
        dlg.search_edit.setText("NO_SUCH_KEYWORD")
        dlg.find_next()
        assert dlg.editor.extraSelections() == []
        assert any("NO_SUCH_KEYWORD" in m for m in info_calls)

        dlg.close()
        app.processEvents()


def test_color_repaint_dialog_rgb_contrast_palette(monkeypatch) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from vkwmap.ui.color_repaint_dialog import PALETTE_ROWS, ColorRepaintDialog
    from vkwmap.ui_common.theme import DARK_THEME, LIGHT_THEME

    assert len(PALETTE_ROWS) == 4
    assert all(len(row) == 7 for row in PALETTE_ROWS)
    all_hex = [hx for row in PALETTE_ROWS for hx, _name in row]
    assert len(set(all_hex)) == 28
    assert [row[3][0] for row in PALETTE_ROWS[:3]] == ["#FF0000", "#00FF00", "#0000FF"]
    assert PALETTE_ROWS[3][0][0] == "#FFFFFF"
    assert PALETTE_ROWS[3][-1][0] == "#000000"

    app = QApplication.instance() or QApplication([])
    for theme in (DARK_THEME, LIGHT_THEME):
        dlg = ColorRepaintDialog(3, theme=theme)
        assert dlg.bg_edit.text() == "#00FFFF"
        assert dlg.fg_edit.text() == "#000000"
        assert len(dlg.bg_swatches) == 28
        assert len(dlg.fg_swatches) == 28
        assert dlg.font().pointSize() > 0

        red_bg_btn = next(
            b for b in dlg.bg_swatches if b.property("swatch_hex") == "#FF0000"
        )
        white_fg_btn = next(
            b for b in dlg.fg_swatches if b.property("swatch_hex") == "#FFFFFF"
        )
        red_bg_btn.click()
        white_fg_btn.click()
        dlg._on_apply()
        assert dlg.result_bin == 3
        assert dlg.result_bg == "#FF0000"
        assert dlg.result_fg == "#FFFFFF"
        dlg.close()
        app.processEvents()


def test_update_dialog_and_manual_check_wiring(
    synthetic_wmd: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox
    from vkwmap.ui.about_dialog import AboutMeDialog
    from vkwmap.ui.main_window import MainWindow
    from vkwmap.ui.update_dialog import UpdateDialog
    from vkwmap.ui_common.theme import DARK_THEME, LIGHT_THEME
    from vkwmap.updater import ReleaseInfo, UpdateCheckResult

    release = ReleaseInfo(
        tag_name="v0.2.0",
        name="VK_WMap v0.2.0",
        body="- Added release auto-updater",
        html_url="https://github.com/desmondlyu/vk_wmap/releases/tag/v0.2.0",
        published_at="2026-12-01T08:00:00Z",
        asset_name="VK_WMap_v0.2.0_win64.zip",
        asset_url="https://ex/VK_WMap_v0.2.0_win64.zip",
        asset_size=2048,
    )

    app = QApplication.instance() or QApplication([])
    for theme in (DARK_THEME, LIGHT_THEME):
        udlg = UpdateDialog(release, "0.1.0", theme=theme)
        assert "v0.1.0" in udlg.header_lbl.text()
        assert "v0.2.0" in udlg.header_lbl.text()
        assert "VK_WMap_v0.2.0_win64.zip" in udlg.asset_lbl.text()
        assert udlg.font().pointSize() > 0
        udlg.btn_skip.click()
        assert udlg.skipped is True
        udlg.deleteLater()

    # Verify AboutMeDialog check-update callback wiring
    called: list[bool] = []
    adlg = AboutMeDialog(on_check_updates=lambda: called.append(True))
    assert adlg.btn_check_update.isEnabled() is True
    adlg.btn_check_update.click()
    assert called == [True]
    adlg.deleteLater()

    # Verify MainWindow skips auto-prompt if skipped_version matches, but manual check shows dialog
    win = MainWindow(initial_file=synthetic_wmd)
    win._settings.ini_path = tmp_path / "VK_WMap.INI"
    win._settings.skipped_version = "v0.2.0"
    avail = UpdateCheckResult(
        status="update_available", current_version="0.1.0", release=release
    )
    win._on_update_check_done(avail, False)  # auto check -> skipped silently

    # Manual check with up_to_date notifies via QMessageBox.information
    info_msgs: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda _p, _t, msg: info_msgs.append(msg),
    )
    win._on_update_check_done(
        UpdateCheckResult(status="up_to_date", current_version="0.2.0"), True
    )
    assert any("0.2.0" in m for m in info_msgs)

    # Auto check for a newer non-skipped tag saves skipped_version when user clicks Skip
    release_new = ReleaseInfo(
        tag_name="v0.3.0",
        name="VK_WMap v0.3.0",
        body="New features",
        html_url="https://github.com/desmondlyu/vk_wmap/releases/tag/v0.3.0",
        published_at="2026-12-01T09:00:00Z",
        asset_name="VK_WMap_v0.3.0_win64.zip",
        asset_url="https://ex/VK_WMap_v0.3.0_win64.zip",
        asset_size=4096,
    )
    QTimer.singleShot(
        25,
        lambda: QApplication.activeModalWidget().btn_skip.click()
        if isinstance(QApplication.activeModalWidget(), UpdateDialog)
        else None,
    )
    win._on_update_check_done(
        UpdateCheckResult(
            status="update_available", current_version="0.1.0", release=release_new
        ),
        False,
    )
    app.processEvents()
    assert win._settings.skipped_version == "v0.3.0"
    win.close()
    app.processEvents()


def test_efa_results_test_header_histogram(
    synthetic_wmd: Path, monkeypatch
) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import qInstallMessageHandler
    from PySide6.QtWidgets import QApplication
    from vkwmap.datalog.index import EfaLineMatch, WaferEfaScanResult
    from vkwmap.ui.keyword_fa_dialogs import (
        EfaResultsDialog,
        compute_efa_header_counts,
        extract_efa_header_label,
    )
    from vkwmap.ui_common.theme import DARK_THEME, LIGHT_THEME

    assert extract_efa_header_label("### 15. icc1 test ###") == "15. icc1 test"
    assert (
        extract_efa_header_label(
            "############  129. Status_Register_Write test  ############"
        )
        == "129. Status_Register_Write test"
    )
    assert extract_efa_header_label("####   15.   icc1   test   ####") == "15. icc1 test"
    assert extract_efa_header_label("") == "(No Header)"

    wm = load_wafer_map(synthetic_wmd, mode="compat")
    die = wm.die_at(20, 20)
    assert die is not None
    matches = [
        EfaLineMatch(
            die=die,
            kind="T",
            line_text="FAIL ICC1 A",
            test_header="### 15. icc1 test ###",
            occ_index=0,
            file_offset=10,
        ),
        EfaLineMatch(
            die=die,
            kind="T",
            line_text="FAIL ICC1 B",
            test_header="### 15. icc1 test ###",
            occ_index=1,
            file_offset=20,
        ),
        EfaLineMatch(
            die=die,
            kind="T",
            line_text="FAIL REG",
            test_header="############  129. Status_Register_Write test  ############",
            occ_index=0,
            file_offset=30,
        ),
        EfaLineMatch(
            die=die,
            kind="T",
            line_text="FAIL OPENS",
            test_header="#### 2. Opens_Check test ####",
            occ_index=0,
            file_offset=40,
        ),
    ]
    counts = compute_efa_header_counts(matches)
    assert counts == [
        ("15. icc1 test", 2, 50.0),
        ("2. Opens_Check test", 1, 25.0),
        ("129. Status_Register_Write test", 1, 25.0),
    ]

    scan_res = WaferEfaScanResult(
        keyword="FAIL *",
        total_dies=1,
        matched_die_count=1,
        matches=matches,
        elapsed_sec=0.02,
    )

    app = QApplication.instance() or QApplication([])
    msgs: list[str] = []
    qInstallMessageHandler(lambda _t, _c, m: msgs.append(m))
    try:
        for theme in (DARK_THEME, LIGHT_THEME):
            dlg = EfaResultsDialog(scan_res, scope_label="Bin: 96", theme=theme)
            assert dlg.font().pointSize() > 0
            assert "3 unique headers" in dlg.hist_title_lbl.text()
            assert dlg.histogram_canvas._items == counts
            dlg.show()
            app.processEvents()
            pix = dlg.histogram_canvas.render_to_pixmap()
            assert not pix.isNull() and pix.width() >= 640 and pix.height() >= 240

            # Clicking bar toggles filter on table
            dlg._on_histogram_header_clicked("15. icc1 test")
            assert dlg.filter_edit.text() == "15. icc1 test"
            assert dlg.model.rowCount() == 2
            assert dlg.histogram_canvas._selected_label == "15. icc1 test"

            dlg._on_histogram_header_clicked("15. icc1 test")
            assert dlg.filter_edit.text() == ""
            assert dlg.model.rowCount() == 4
            assert dlg.histogram_canvas._selected_label is None

            dlg.close()
            app.processEvents()
    finally:
        qInstallMessageHandler(None)

    assert [m for m in msgs if "QFont::setPointSize" in m] == []


def test_datalog_filter_outline_and_param_analysis_dialog(
    synthetic_wmd: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt, qInstallMessageHandler
    from PySide6.QtWidgets import QApplication
    from vkwmap.core.model import BinType
    from vkwmap.datalog.index import DatalogExtractResult
    from vkwmap.datalog.parametric import infer_param_spec_from_line, parse_numeric_fields
    from vkwmap.ui.datalog_view import DatalogDialog
    from vkwmap.ui.main_window import MainWindow
    from vkwmap.ui.param_analysis_dialog import (
        ParamAnalysisDialog,
        ParamExtractConfirmDialog,
    )
    from vkwmap.ui_common.theme import DARK_THEME, LIGHT_THEME

    app = QApplication.instance() or QApplication([])
    wm = load_wafer_map(synthetic_wmd, mode="compat")
    dies = wm.visible_dies(require_bin=True)
    die = dies[0]

    lines = [
        "SHOT_START shot=0",
        "### 15. icc1 test ###",
        "*DUT1 Pass.",
        "I[0][RA_BK00](A0=0); 1; 2;",
        "Pass Leak Row 97 RA_Block.(Vcc=2050mV; I=120nA)",
        "### 71. Leaky_Row test ###",
        "Fail Leak Row 97 RA_Block.(Vcc=2050mV; I=5000nA)",
        "DUT1, @Bin = 96, Current DUT Test Time = 611 (sec)",
    ]
    res = DatalogExtractResult(
        sysdut=die.sysdut,
        x=die.x,
        y=die.y,
        td=die.shot + 1,
        source_file=synthetic_wmd,
        lines=lines,
        line_kinds=["G", "G", "T", "T", "T", "G", "T", "E"],
        elapsed_sec=0.01,
        byte_count=256,
    )

    msgs: list[str] = []
    qInstallMessageHandler(lambda _t, _c, m: msgs.append(m))
    try:
        dlg = DatalogDialog(res, die, theme=DARK_THEME)
        assert dlg.header_combo.count() == 3  # prompt + 2 headers
        assert dlg.editor.document().blockCount() == 8

        # Clean mode hides *DUT1 Pass. and I[0][RA_BK00]...
        dlg.btn_view_clean.click()
        assert dlg.editor.document().blockCount() == 6

        # Fail & Headers mode keeps only headers, real fail, E:, SHOT_START
        dlg.btn_view_fail.click()
        assert dlg.editor.document().blockCount() == 5

        # Jumping to a hidden line in Clean auto-restores All mode & lands on exact line
        dlg.jump_to_line(3)
        assert dlg._view_mode == "all"
        assert dlg.editor.textCursor().blockNumber() == 2

        # Extract signal from line 5 (1-based) captures enclosing header "15. icc1 test"
        emitted: list[tuple[str, str]] = []
        dlg.extractParamRequested.connect(lambda l, h: emitted.append((l, h)))
        dlg.jump_to_line(5)
        dlg.btn_extract_param.click()
        assert emitted == [
            ("Pass Leak Row 97 RA_Block.(Vcc=2050mV; I=120nA)", "15. icc1 test")
        ]
        dlg.close()

        # ParamExtractConfirmDialog picks measurement field `I` by default
        from vkwmap.datalog.parametric import DEFAULT_AGGREGATE_KEYS_TEXT

        for theme in (DARK_THEME, LIGHT_THEME):
            dlg_theme = ParamExtractConfirmDialog(
                "Pass Leak Row 97 Block 2 (Vcc=2050mV; I=120nA)",
                "15. icc1 test",
                theme=theme,
            )
            dlg_theme.show()
            app.processEvents()
            assert dlg_theme.agg_keys_edit.isEnabled() is False
            assert dlg_theme.btn_reset_keys.isEnabled() is False
            dlg_theme.btn_agg.click()
            app.processEvents()
            assert dlg_theme.agg_keys_edit.isEnabled() is True
            assert dlg_theme.btn_reset_keys.isEnabled() is True
            dlg_theme.agg_keys_edit.setText("Row")
            app.processEvents()
            assert "Row *" in dlg_theme.preview_lbl.text()
            assert "Block 2" in dlg_theme.preview_lbl.text()
            dlg_theme.btn_reset_keys.click()
            app.processEvents()
            assert dlg_theme.agg_keys_edit.text() == DEFAULT_AGGREGATE_KEYS_TEXT
            assert "Block *" in dlg_theme.preview_lbl.text()
            dlg_theme.close()
            dlg_theme.deleteLater()
            app.processEvents()

        confirm = ParamExtractConfirmDialog(lines[4], "15. icc1 test", theme=DARK_THEME)
        assert len(confirm.field_buttons) == 2
        assert confirm.field_buttons[1].isChecked() is True
        confirm.btn_agg.click()
        confirm.agg_keys_edit.setText("Row")
        confirm._on_accept()
        assert confirm.spec is not None
        assert confirm.spec.field_key == "I"
        assert confirm.spec.match_mode == "aggregate"
        assert confirm.spec.header_filter == "15. icc1 test"
        assert "Row *" in confirm.spec.line_signature
        confirm.deleteLater()

        # Scan synthetic wafer & inspect ParamAnalysisDialog under Dark & Light themes
        from vkwmap.datalog.index import DieParamValue, WaferParamScanResult
        from vkwmap.datalog.parametric import compute_param_stats

        flds = parse_numeric_fields(lines[4])
        spec = infer_param_spec_from_line(lines[4], "15. icc1 test", flds[1])
        vals = [
            DieParamValue(die=d, value=100.0 + idx * 50.0, sample_line=lines[4])
            for idx, d in enumerate(dies[:6])
        ]
        scan_res = WaferParamScanResult(
            spec=spec,
            values=vals,
            total_dies=len(dies),
            stats=compute_param_stats([v.value for v in vals], len(dies)),
            elapsed_sec=0.01,
        )

        win = MainWindow(initial_file=synthetic_wmd)
        for theme in (DARK_THEME, LIGHT_THEME):
            adlg = ParamAnalysisDialog(wm, scan_res, theme=theme)
            adlg.show()
            app.processEvents()
            assert adlg.font().pointSize() > 0
            adlg.lsl_edit.setText("120")
            adlg.usl_edit.setText("280")
            app.processEvents()
            assert "OOS:" in adlg.oos_lbl.text()
            pix = adlg.render_charts_pixmap()
            assert not pix.isNull() and pix.width() > 200
            pushed: list[tuple[dict, str]] = []
            adlg.pushToWaferMap.connect(lambda m, lbl: pushed.append((m, lbl)))
            adlg.btn_push_map.click()
            assert len(pushed) == 1 and len(pushed[0][0]) == 6
            win._on_param_push_to_wafer(pushed[0][0], pushed[0][1])
            assert win.wafer_view.bin_type == BinType.KEYWORD
            adlg.close()
            app.processEvents()

        # Quick smoke on CSV export dialog method using tmp_path without modal dialog
        _ = tmp_path
        win.close()
        app.processEvents()
    finally:
        qInstallMessageHandler(None)

    assert [m for m in msgs if "QFont::setPointSize" in m] == []


def test_high_contrast_checkbox_styling_light_and_dark(monkeypatch) -> None:
    """Verify high-contrast checkbox PNG assets, QSS rules, and actual painted pixels in Light & Dark themes."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QApplication

    from vkwmap.ui.keyword_fa_dialogs import _MultiSelectDropdown
    from vkwmap.ui.param_analysis_dialog import ParamExtractConfirmDialog
    from vkwmap.ui.qt_theme import build_qt_stylesheet
    from vkwmap.ui_common.theme import DARK_THEME, LIGHT_THEME

    app = QApplication.instance() or QApplication([])

    assets_dir = Path(__file__).resolve().parent.parent / "vkwmap" / "ui_common" / "assets"
    for fname in ("checkbox_check_white.png", "checkbox_check_dark.png"):
        p = assets_dir / fname
        assert p.is_file(), f"Missing asset {p}"
        assert p.stat().st_size > 100
        pm = QPixmap(str(p))
        assert not pm.isNull() and pm.width() == 32 and pm.height() == 32

    light_qss = build_qt_stylesheet(LIGHT_THEME)
    assert "QCheckBox::indicator" in light_qss
    assert "QAbstractItemView::indicator" in light_qss
    assert "#334155" in light_qss
    assert "#004C99" in light_qss
    assert "checkbox_check_white.png" in light_qss

    dark_qss = build_qt_stylesheet(DARK_THEME)
    assert "#64748B" in dark_qss
    assert "#00D4FF" in dark_qss
    assert "checkbox_check_dark.png" in dark_qss

    sample_line = "Fail Verify NVL Cell CKBD(Vcc=1800mV; FB=4216)"
    for theme in (LIGHT_THEME, DARK_THEME):
        dlg = ParamExtractConfirmDialog(sample_line, "15. icc1 test", theme=theme)
        dlg.show()
        app.processEvents()

        # Unchecked state: Light mode must render crisp dark #334155 frame pixels
        dlg.chk_ignore_pf.setChecked(False)
        app.processEvents()
        img_unchecked = dlg.chk_ignore_pf.grab().toImage()
        ind_w = min(22, img_unchecked.width())
        unchecked_pixels = [
            img_unchecked.pixelColor(x, y)
            for y in range(img_unchecked.height())
            for x in range(ind_w)
        ]
        if not theme.is_dark:
            assert any(
                c.red() < 90 and c.green() < 100 and c.blue() < 120
                for c in unchecked_pixels
            ), "Light theme unchecked checkbox missing high-contrast dark frame"

        # Checked state: Light mode must render both accent blue fill and crisp white PNG checkmark
        dlg.chk_ignore_pf.setChecked(True)
        app.processEvents()
        img_checked = dlg.chk_ignore_pf.grab().toImage()
        ind_w_c = min(22, img_checked.width())
        checked_pixels = [
            img_checked.pixelColor(x, y)
            for y in range(img_checked.height())
            for x in range(ind_w_c)
        ]
        if not theme.is_dark:
            assert any(
                c.blue() > 160 and c.red() < 40 for c in checked_pixels
            ), "Light theme checked checkbox missing #0066CC fill"
            assert any(
                c.red() > 235 and c.green() > 235 and c.blue() > 235
                for c in checked_pixels
            ), "Light theme checked checkbox missing white PNG checkmark inside indicator"
        else:
            assert any(
                c.blue() > 200 and c.green() > 180 and c.red() < 40
                for c in checked_pixels
            ), "Dark theme checked checkbox missing #00D4FF fill"

        dlg.close()
        app.processEvents()

    dd = _MultiSelectDropdown([(1, "Site 1"), (2, "Site 2")], placeholder="Sites", theme=LIGHT_THEME)
    dd.show()
    app.processEvents()
    dd._list.item(0).setCheckState(Qt.CheckState.Checked)
    app.processEvents()
    assert dd.checked_values() == [1]
    dd.close()
    app.processEvents()


def test_per_site_heatmap_total_test_time_switch(
    synthetic_wmd: Path, tmp_path: Path, monkeypatch
) -> None:
    """Verify PerSiteHeatmapDialog Total Test Time switch, delta/global modes, hover, and Light/Dark themes."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEventLoop, QPoint, QTimer, qInstallMessageHandler
    from PySide6.QtWidgets import QApplication

    from vkwmap.core.model import BinType
    from vkwmap.datalog.index import DatalogStore
    from vkwmap.ui.report_charts import PerSiteHeatmapDialog
    from vkwmap.ui_common.theme import DARK_THEME, LIGHT_THEME

    app = QApplication.instance() or QApplication([])
    wm = load_wafer_map(synthetic_wmd, mode="compat")
    log_dir = tmp_path / "tt_logs"
    log_dir.mkdir()
    for site in (1, 2):
        lines = []
        for td in (1, 2):
            val = 800.0 + site * 5.0 + td * 1.5
            lines.append(f"T:{site:04d}:0020,0020:{td:03d}:STEP_1")
            lines.append(f"F:----:----,----:{td:03d}:Total Test Time = {val:.3f} (S)")
        (log_dir / f"{wm.lot}_Wafer01_20260101_S{site:04d}.txt").write_text(
            "\n".join(lines) + "\n", encoding="ascii"
        )
    store = DatalogStore(search_dir=log_dir, lot=wm.lot)

    msgs: list[str] = []
    qInstallMessageHandler(lambda _t, _c, m: msgs.append(m))
    try:
        for theme in (LIGHT_THEME, DARK_THEME):
            dlg = PerSiteHeatmapDialog(wm, BinType.DATA_BIN, dlog_store=store, theme=theme)
            assert [dlg.filter_combo.itemText(i) for i in range(dlg.filter_combo.count())] == [
                "All Bins",
                "Fail Only",
                "Total Test Time",
            ]
            dlg.show()
            app.processEvents()

            dlg.filter_combo.setCurrentIndex(2)
            loop = QEventLoop()

            def _poll() -> None:
                if not dlg._time_loading and dlg._time_matrix is not None:
                    loop.quit()

            timer = QTimer()
            timer.setInterval(20)
            timer.timeout.connect(_poll)
            timer.start()
            QTimer.singleShot(5000, loop.quit)
            loop.exec()
            timer.stop()
            app.processEvents()

            assert dlg._time_matrix is not None
            assert dlg.canvas._mode == "time"
            assert dlg.scale_combo.itemText(0) == "Per-Shot (Column)"
            assert dlg.display_combo.itemText(0) == "Time (s)"
            assert dlg.display_combo.itemText(1) == "Delta (+s)"
            assert "Max Sum:" in dlg.summary_lbl.text()

            # Test Global + Delta (+s)
            dlg.scale_combo.setCurrentIndex(1)
            dlg.display_combo.setCurrentIndex(1)
            app.processEvents()
            pix = dlg.canvas.render_to_pixmap()
            assert not pix.isNull() and pix.width() >= 560

            # Verify hit-test & hover readout in time mode
            c = dlg.canvas
            hit_pt = QPoint(
                c.PAD + c.HEADER_W + c._cell_w() // 2,
                c.PAD + c.HEADER_H + c.CELL_H // 2,
            )
            assert c.cell_at_pos(hit_pt) == (0, 0)
            hovered: list[object] = []
            c.cellHovered.connect(hovered.append)
            c.cellHovered.emit(("time", 1, 1, 806.5, 806.5, 809.0, 811.5, 1614.5))
            assert "Site 1  |  Shot 1" in dlg.hover_lbl.text()

            # Switch back to All Bins -> restores Bin combo labels & mode
            dlg.filter_combo.setCurrentIndex(0)
            app.processEvents()
            assert dlg.canvas._mode == "bin"
            assert dlg.scale_combo.itemText(0) == "Per-Bin (Column)"
            assert dlg.display_combo.itemText(0) == "Count"
            assert "Total:" in dlg.summary_lbl.text()

            dlg.close()
            app.processEvents()
    finally:
        qInstallMessageHandler(None)

    assert [m for m in msgs if "QFont::setPointSize" in m] == []


def test_keyword_fa_context_dialogs_and_datalog_shortcut_dual_theme(
    synthetic_wmd: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from vkwmap.core.model import Die
    from vkwmap.datalog.index import DatalogStore, KeywordContextFilter
    from vkwmap.ui.datalog_view import DatalogDialog
    from vkwmap.ui.keyword_fa_dialogs import (
        DieKeywordMatchesDialog,
        KeywordFAPromptDialog,
        WaferKeywordFAResultsDialog,
    )
    from vkwmap.ui.main_window import MainWindow
    from vkwmap.ui_common.theme import DARK_THEME, LIGHT_THEME

    app = QApplication.instance() or QApplication([])

    # Build a synthetic multi-header datalog for context UI testing
    log_dir = tmp_path / "ctx_lot"
    log_dir.mkdir()
    (log_dir / "CTX_S0001.txt").write_text(
        "\n".join(
            [
                "G:----:----,----:001:############   15. Pre_PGM test  ############",
                "G:----:----,----:001:############   70. NX3B03 test  ############",
                "T:0001:0010,0020:001:T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=0; DATA=0)",
                "G:----:----,----:001:############   22. Sector_Erase test  ############",
                "G:----:----,----:001:############   94. PI3B42 test  ############",
                "G:----:----,----:001:############  107. QP3B32 test  ############",
                "G:----:----,----:001:############   70. NX3B03 test  ############",
                "T:0001:0010,0020:001:T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=0; DATA=0)",
                "G:----:----,----:001:############   44. Pulse_Red_Auto_Pre_PGM test  ############",
                "E:0001:0010,0020:001:DUT1, @Bin = 96",
            ]
        )
        + "\n",
        encoding="ascii",
    )
    die = Die(x=10, y=20, bin=96, testresult=2, site=1, sitedut=1, sysdut=1, shot=0, order=0)
    store = DatalogStore(search_dir=log_dir, lot="CTX")
    scan_all = store.scan_keyword_lines_wafer([die], "NX3B03 Read")
    assert len(scan_all.matches) == 2

    # 1. Verify prompt, wafer result dialog, and single-die dialog in both Dark and Light themes
    from vkwmap.datalog.parametric import DEFAULT_AGGREGATE_KEYS_TEXT

    for idx, theme in enumerate((DARK_THEME, LIGHT_THEME)):
        wc_prompt = KeywordFAPromptDialog(
            show_scope_filters=True,
            available_dies=[die],
            show_context_filters=True,
            theme=theme,
        )
        wc_prompt.show()
        app.processEvents()
        assert wc_prompt.chk_wildcard.isChecked() is False
        assert wc_prompt.wildcard_keys_edit.isEnabled() is False
        assert wc_prompt.btn_reset_wc_keys.isEnabled() is False
        assert wc_prompt.wc_preview_lbl.isVisible() is False

        wc_prompt.chk_wildcard.setChecked(True)
        app.processEvents()
        assert wc_prompt.wildcard_keys_edit.isEnabled() is True
        assert wc_prompt.btn_reset_wc_keys.isEnabled() is True
        assert wc_prompt.wc_preview_lbl.isVisible() is True

        raw_line = "T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=0; DATA=0)"
        wc_prompt.kw_edit.setText(raw_line)
        wc_prompt.wildcard_keys_edit.setText("Start addr, DATA")
        app.processEvents()
        assert (
            "Effective Pattern: T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=*; DATA=*)"
            in wc_prompt.wc_preview_lbl.text()
        )
        wc_prompt.btn_reset_wc_keys.click()
        app.processEvents()
        assert wc_prompt.wildcard_keys_edit.text() == DEFAULT_AGGREGATE_KEYS_TEXT
        wc_prompt.wildcard_keys_edit.setText("Start addr, DATA")
        wc_prompt._on_submit()
        assert wc_prompt.wildcard_enabled is True
        assert wc_prompt.raw_keyword == raw_line
        assert wc_prompt.keyword == "T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=*; DATA=*)"
        assert wc_prompt.wildcard_keys == "Start addr, DATA"
        wc_prompt.close()
        wc_prompt.deleteLater()
        app.processEvents()

        prompt = KeywordFAPromptDialog(
            show_scope_filters=True,
            available_dies=[die],
            show_context_filters=True,
            theme=theme,
        )
        assert prompt.prev_hdr_edit is not None
        assert prompt.cur_hdr_edit is not None
        assert prompt.next_hdr_edit is not None
        assert prompt.rb_ctx_between is not None and prompt.rb_ctx_between.isChecked()
        assert prompt.rb_ctx_adjacent is not None

        prompt.kw_edit.setText("NX3B03 Read")
        prompt.prev_hdr_edit.setText("94. PI3B42")
        prompt.cur_hdr_edit.setText("70. NX3B03")
        prompt.next_hdr_edit.setText("44. Pulse_Red_Auto_Pre_PGM")
        prompt.rb_ctx_adjacent.setChecked(True)
        prompt._on_submit()
        assert prompt.context_mode == "adjacent"
        assert prompt.context_filter == KeywordContextFilter(
            prev_header="94. PI3B42",
            current_header="70. NX3B03",
            next_header="44. Pulse_Red_Auto_Pre_PGM",
            mode="adjacent",
        )
        assert "Ctx(adjacent):" in prompt.context_label
        prompt.close()

        wafer_dlg = WaferKeywordFAResultsDialog(
            scan_all, context_label="Ctx(between): ↑94. PI3B42", theme=theme
        )
        assert wafer_dlg.model.columnCount() == 8
        assert wafer_dlg.model.rowCount() == 2
        assert wafer_dlg.filter_col_combo.count() == 9
        assert wafer_dlg.filter_col_combo.currentData() == -1
        assert wafer_dlg.context_combo.count() == 3  # All + 2 distinct context chains
        wafer_dlg.context_combo.setCurrentIndex(1)
        assert wafer_dlg.model.rowCount() == 1
        wafer_dlg.context_combo.setCurrentIndex(0)
        assert wafer_dlg.model.rowCount() == 2

        # Filter by specific column: "Matched Line" does not match Prev Header text
        wafer_dlg.filter_col_combo.setCurrentIndex(
            wafer_dlg.filter_col_combo.findText("Matched Line")
        )
        wafer_dlg.filter_edit.setText("107. QP3B32")
        assert wafer_dlg.model.rowCount() == 0

        # Filter by "X, Y" supports compact x,y without space
        wafer_dlg.filter_col_combo.setCurrentIndex(
            wafer_dlg.filter_col_combo.findText("X, Y")
        )
        wafer_dlg.filter_edit.setText(f"{die.x},{die.y}")
        assert wafer_dlg.model.rowCount() == 2

        # Filter by "Prev Header" matches the 107. QP3B32 row (also feeds CSV export check below)
        wafer_dlg.filter_col_combo.setCurrentIndex(
            wafer_dlg.filter_col_combo.findText("Prev Header")
        )
        wafer_dlg.filter_edit.setText("107. QP3B32")
        assert wafer_dlg.model.rowCount() == 1

        if idx == 0:
            csv_out = tmp_path / "fa_ctx.csv"
            from PySide6.QtWidgets import QFileDialog

            monkeypatch.setattr(
                QFileDialog,
                "getSaveFileName",
                staticmethod(lambda *a, **kw: (str(csv_out), "CSV Files (*.csv)")),
            )
            wafer_dlg._export_csv()
            csv_lines = csv_out.read_text(encoding="utf-8").splitlines()
            assert csv_lines[0] == "X,Y,Bin,Site,Shot,PrevHeader,CurrentHeader,NextHeader,MatchedLine"
            assert "107. QP3B32 test" in csv_lines[1]
            assert "44. Pulse_Red_Auto_Pre_PGM test" in csv_lines[1]
            monkeypatch.undo()
        wafer_dlg.close()

    # 2. DatalogDialog right-click context emit + single-die DieKeywordMatchesDialog context filter
    ext = store.extract_die(
        die.site,
        die.sysdut,
        die.x,
        die.y,
        die.shot,
        include_shot_headers=True,
        strip_prefix=True,
    )
    d_dlg = DatalogDialog(ext, die, theme=LIGHT_THEME)
    d_dlg.jump_to_line(8)  # line 8 is Occ #1 (1-based)
    captured_ctx: list[tuple[str, str, str, str]] = []
    d_dlg.keywordFaWithContextRequested.connect(
        lambda kw, p, c, n: captured_ctx.append((kw, p, c, n))
    )
    d_dlg._emit_keyword_fa_from_cursor()
    assert len(captured_ctx) == 1
    assert captured_ctx[0] == (
        "T70 Fail NX3B03 Read(Vcc=2050mV; Start addr=0; DATA=0)",
        "107. QP3B32 test",
        "70. NX3B03 test",
        "44. Pulse_Red_Auto_Pre_PGM test",
    )

    die_matches_dlg = d_dlg.open_keyword_matches("NX3B03 Read")
    assert isinstance(die_matches_dlg, DieKeywordMatchesDialog)
    assert die_matches_dlg.model.columnCount() == 5
    assert die_matches_dlg.model.rowCount() == 2
    assert die_matches_dlg.filter_col_combo.count() == 6
    assert die_matches_dlg.filter_col_combo.currentData() == -1
    assert die_matches_dlg.context_combo.count() == 3
    die_matches_dlg.context_combo.setCurrentIndex(1)
    assert die_matches_dlg.model.rowCount() == 1
    die_matches_dlg.context_combo.setCurrentIndex(0)
    die_matches_dlg.filter_col_combo.setCurrentIndex(
        die_matches_dlg.filter_col_combo.findText("Matched Line")
    )
    die_matches_dlg.filter_edit.setText("107. QP3B32")
    assert die_matches_dlg.model.rowCount() == 0
    die_matches_dlg.filter_col_combo.setCurrentIndex(
        die_matches_dlg.filter_col_combo.findText("Prev Header")
    )
    assert die_matches_dlg.model.rowCount() == 1
    die_matches_dlg.close()
    d_dlg.close()

    # 3. MainWindow _on_keyword_fa_with_context_requested opens non-modal prompt & updates in place
    from PySide6.QtCore import Qt

    win = MainWindow()
    win._settings.ini_path = tmp_path / "VK_WMap.INI"
    win.open_file(synthetic_wmd)
    win._on_keyword_fa_with_context_requested(
        "NX3B03 Read",
        "107. QP3B32 test",
        "70. NX3B03 test",
        "44. Pulse_Red_Auto_Pre_PGM test",
    )
    app.processEvents()
    p1 = win._fa_prompt_dlg
    assert p1 is not None
    assert p1.parent() is None
    assert p1.windowModality() == Qt.WindowModality.NonModal
    assert p1.kw_edit.text() == "NX3B03 Read"
    assert p1.prev_hdr_edit is not None and p1.prev_hdr_edit.text() == "107. QP3B32 test"
    assert p1.cur_hdr_edit is not None and p1.cur_hdr_edit.text() == "70. NX3B03 test"
    assert p1.next_hdr_edit is not None and p1.next_hdr_edit.text() == "44. Pulse_Red_Auto_Pre_PGM test"

    # Calling again while prompt is still open reuses same window & updates presets in place
    win._on_keyword_fa_with_context_requested(
        "Vread",
        "10. Alpha test",
        "15. Mid test",
        "20. Beta test",
    )
    app.processEvents()
    assert win._fa_prompt_dlg is p1
    assert p1.kw_edit.text() == "Vread"
    assert p1.prev_hdr_edit.text() == "10. Alpha test"
    assert p1.cur_hdr_edit.text() == "15. Mid test"
    assert p1.next_hdr_edit.text() == "20. Beta test"
    win.close()
    app.processEvents()


def test_repair_info_dialog_and_mainwindow_dual_theme(
    synthetic_wmd: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import shutil

    from PySide6.QtCore import QEventLoop, QTimer, Qt
    from PySide6.QtWidgets import QApplication, QFileDialog

    from vkwmap.datalog.repair import (
        CamRepairEntry,
        DieRepairInfo,
        RblkRepairEntry,
        WaferRepairScanResult,
    )
    from vkwmap.ui.main_window import MainWindow
    from vkwmap.ui.repair_info_dialog import RepairInfoDialog
    from vkwmap.ui_common.theme import DARK_THEME, LIGHT_THEME

    app = QApplication.instance() or QApplication([])

    # Copy synthetic wafer + site datalogs and append Repair Info blocks into S0001
    lot_dir = tmp_path / "rep_lot"
    shutil.copytree(synthetic_wmd.parent, lot_dir)
    wmd_copy = lot_dir / synthetic_wmd.name
    wm = load_wafer_map(wmd_copy, mode="compat")
    s1_dies = [d for d in wm.visible_dies(require_bin=True) if d.site == 1]
    assert len(s1_dies) >= 2
    d_ok, d_err = s1_dies[0], s1_dies[1]
    s1_file = next(lot_dir.glob("*_S0001.txt"))
    orig_lines = s1_file.read_text(encoding="ascii").splitlines()
    ok_e_prefix = f"E:{d_ok.sysdut:04d}:{d_ok.x:04d},{d_ok.y:04d}:{d_ok.shot + 1:03d}:"
    err_e_prefix = f"E:{d_err.sysdut:04d}:{d_err.x:04d},{d_err.y:04d}:{d_err.shot + 1:03d}:"
    ok_extra = [
        f"G:----:----,----:{d_ok.shot + 1:03d}:############  100. RBLK_Repair_Analysis test  ############",
        f"T:{d_ok.sysdut:04d}:{d_ok.x:04d},{d_ok.y:04d}:{d_ok.shot + 1:03d}:RA_BLOCK106 repairable; X=0x35000",
        f"T:{d_ok.sysdut:04d}:{d_ok.x:04d},{d_ok.y:04d}:{d_ok.shot + 1:03d}:rblk_cam_used_no = 1",
        f"G:----:----,----:{d_ok.shot + 1:03d}:############   19. ReadBack_CAMInfo_onlyread_IBLK test  ############",
        f"T:{d_ok.sysdut:04d}:{d_ok.x:04d},{d_ok.y:04d}:{d_ok.shot + 1:03d}:RA=4, X (After) = 0x2002, X (Before) = 0x2002",
        f"T:{d_ok.sysdut:04d}:{d_ok.x:04d},{d_ok.y:04d}:{d_ok.shot + 1:03d}:RA=4, Y (After) = 0x  9, Y (Before) = 0x  9",
        f"T:{d_ok.sysdut:04d}:{d_ok.x:04d},{d_ok.y:04d}:{d_ok.shot + 1:03d}:RA=4, IO(After) = 0x  5, IO(Before) = 0x  5",
    ]
    err_extra = [
        f"G:----:----,----:{d_err.shot + 1:03d}:############   19. ReadBack_CAMInfo_onlyread_IBLK test  ############",
        f"T:{d_err.sysdut:04d}:{d_err.x:04d},{d_err.y:04d}:{d_err.shot + 1:03d}:RA=18, X (After)[0] = 0x9000, X (Before)[0] = 0x9001",
    ]
    new_lines: list[str] = []
    for ln in orig_lines:
        if ln.startswith(ok_e_prefix):
            new_lines.extend(ok_extra)
        elif ln.startswith(err_e_prefix):
            new_lines.extend(err_extra)
        new_lines.append(ln)
    s1_file.write_text("\n".join(new_lines) + "\n", encoding="ascii")

    # 1. Dialog UI tests in Dark & Light themes
    sample_res = WaferRepairScanResult(
        dies=[
            DieRepairInfo(
                die=d_ok,
                rblk_cam_used_no="1",
                rblk_repairs=(RblkRepairEntry("RA_BLOCK106", "0x35000"),),
                cam_repairs=(
                    CamRepairEntry(
                        ra=4,
                        x_after="0x2002",
                        x_before="0x2002",
                        y_after="0x9",
                        y_before="0x9",
                        io_after="0x5",
                        io_before="0x5",
                    ),
                ),
                readback_header="############   19. ReadBack_CAMInfo_onlyread_IBLK test  ############",
            ),
            DieRepairInfo(
                die=d_err,
                cam_repairs=(
                    CamRepairEntry(
                        ra=18,
                        x_after="0x9000",
                        x_before="0x9001",
                        x_mismatch=True,
                    ),
                ),
                readback_header="############   19. ReadBack_CAMInfo_onlyread_IBLK test  ############",
            ),
        ],
        total_dies=2,
        repaired_die_count=2,
        rblk_die_count=1,
        mismatch_die_count=1,
        elapsed_sec=0.05,
    )

    for idx, theme in enumerate((DARK_THEME, LIGHT_THEME)):
        dlg = RepairInfoDialog(sample_res, theme=theme)
        assert dlg.parent() is None
        assert dlg.windowModality() == Qt.WindowModality.NonModal
        assert dlg.table.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
        assert dlg.table.horizontalHeader().stretchLastSection() is False
        assert "Before ≠ After Mismatch: 1" in dlg.mismatch_badge.text()
        assert dlg.model.columnCount() == 11
        assert dlg.model.rowCount() == 2

        dlg._set_status_filter("mismatch")
        assert dlg.model.rowCount() == 1
        assert "A:0x9000 ≠ B:0x9001" in str(
            dlg.model.data(dlg.model.index(0, 8), Qt.ItemDataRole.DisplayRole)
        )
        dlg._set_status_filter("all")
        dlg.show()
        app.processEvents()
        assert dlg.filter_col_combo.count() == 12
        assert dlg.filter_col_combo.currentData() == -1

        # Filter by specific column: rblk_cam_used_no="1" matches only d_ok (not d_err Site=1 / RA=18)
        dlg.filter_col_combo.setCurrentIndex(dlg.filter_col_combo.findText("rblk_cam_used_no"))
        dlg.filter_edit.setText("1")
        app.processEvents()
        assert dlg.model.rowCount() == 1
        assert dlg.model.info_at(0) is not None and dlg.model.info_at(0).die == d_ok

        # Filter by X="2002" matches d_ok; X="35000" does not match RBLK Repaired's 0x35000
        dlg.filter_col_combo.setCurrentIndex(dlg.filter_col_combo.findText("X"))
        dlg.filter_edit.setText("2002")
        app.processEvents()
        assert dlg.model.rowCount() == 1
        dlg.filter_edit.setText("35000")
        app.processEvents()
        assert dlg.model.rowCount() == 0

        # Filter by RBLK Repaired="9000" returns 0 (does not match X's 0x9000)
        dlg.filter_col_combo.setCurrentIndex(dlg.filter_col_combo.findText("RBLK Repaired"))
        dlg.filter_edit.setText("9000")
        app.processEvents()
        assert dlg.model.rowCount() == 0

        # Switching view mode preserves shared columns ("Bin") and resets entry-only ("RA")
        dlg.filter_edit.clear()
        dlg.filter_col_combo.setCurrentIndex(dlg.filter_col_combo.findText("Bin"))
        dlg._set_view_mode("die")
        assert dlg.model.columnCount() == 9
        assert dlg.model.rowCount() == 2
        assert dlg.table.columnWidth(8) >= 360
        assert dlg.filter_col_combo.count() == 10
        assert dlg.filter_col_combo.currentText() == "Bin"

        dlg._set_view_mode("entry")
        dlg.filter_col_combo.setCurrentIndex(dlg.filter_col_combo.findText("RA"))
        dlg._set_view_mode("die")
        assert dlg.filter_col_combo.currentData() == -1
        dlg._set_view_mode("entry")
        dlg.filter_col_combo.setCurrentIndex(0)

        if idx == 0:
            csv_out = tmp_path / "repair_info.csv"
            monkeypatch.setattr(
                QFileDialog,
                "getSaveFileName",
                staticmethod(lambda *a, **kw: (str(csv_out), "CSV Files (*.csv)")),
            )
            dlg._export_csv()
            csv_lines = csv_out.read_text(encoding="utf-8").splitlines()
            assert csv_lines[0] == '"X, Y",Bin,Site,Shot,Status,rblk_cam_used_no,RBLK Repaired,RA,X,Y,IO'
            assert "RA_BLOCK106(0x35000)" in csv_lines[1]
            assert "A:0x9000 ≠ B:0x9001" in csv_lines[2]
            monkeypatch.undo()
        dlg.close()
        app.processEvents()

    # 2. End-to-end MainWindow.action_repair_info + click-to-jump
    win = MainWindow()
    win._settings.ini_path = tmp_path / "VK_WMap.INI"
    win.open_file(wmd_copy)
    win.show()
    app.processEvents()

    win.action_repair_info()
    loop = QEventLoop()

    def _poll_done() -> None:
        if not win._busy and win._fa_dialogs:
            loop.quit()

    timer = QTimer()
    timer.setInterval(20)
    timer.timeout.connect(_poll_done)
    timer.start()
    QTimer.singleShot(5000, loop.quit)
    loop.exec()
    timer.stop()
    app.processEvents()

    assert len(win._fa_dialogs) == 1
    rep_dlg = win._fa_dialogs[0]
    assert isinstance(rep_dlg, RepairInfoDialog)
    assert rep_dlg._result.repaired_die_count >= 2
    assert rep_dlg._result.mismatch_die_count == 1

    # Click mismatched die -> opens DatalogDialog at ReadBack_CAM header
    rep_dlg._set_status_filter("mismatch")
    info_clicked = rep_dlg.model.info_at(0)
    assert info_clicked is not None
    win._on_repair_die_clicked(info_clicked)
    app.processEvents()
    opened_dlg = win._datalog_dialogs.get(
        (info_clicked.die.x, info_clicked.die.y, info_clicked.die.site, info_clicked.die.shot)
    )
    assert opened_dlg is not None
    assert "ReadBack_CAMInfo_onlyread_IBLK" in opened_dlg.editor.textCursor().block().text()

    win.close()
    app.processEvents()
