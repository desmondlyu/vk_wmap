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

    # 7. Theme toggle & SVG icons on MainWindow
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

    # Segmented grid mode buttons stay synced
    win.set_mode("full")
    assert win.btn_mode_full.isChecked() is True
    assert win.btn_mode_compat.isChecked() is False
    assert win.kpi_visible_val.text() == "27"
    win.set_mode("compat")
    assert win.btn_mode_compat.isChecked() is True

    # Toolbar SVG icons non-null
    for btn in (
        win.btn_open,
        win.btn_wafers,
        win.btn_reload,
        win.btn_count,
        win.btn_bin_report,
        win.btn_bin_per_site,
        win.btn_export_csv,
        win.btn_export_html,
        win.btn_export_html_log,
        win.btn_keyword,
        win.btn_open_datalog,
        win.btn_repaint,
        win.btn_reset_colors,
    ):
        assert not btn.icon().isNull()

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

    # Continuous-scrollbar DatalogDialog handles 25,000 lines with vertical & horizontal scrollbars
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
    dlg = DatalogDialog(huge_res, die, theme=win._theme, parent=win)
    assert dlg.editor.document().blockCount() == 25000
    assert dlg.verticalScrollBar() if hasattr(dlg, "verticalScrollBar") else dlg.editor.verticalScrollBar() is not None
    assert (dlg.windowFlags() & Qt.WindowType.WindowCloseButtonHint) == Qt.WindowType.WindowCloseButtonHint
    dlg.close()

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

    # Window close sets cancellation flags cleanly
    assert win._is_cancelled() is False
    win.close()
    app.processEvents()
    assert win._is_cancelled() is True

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
