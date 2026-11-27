"""CLI and headless PySide6 GUI smoke and box-zoom tests."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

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

    win.close()
    app.processEvents()
