"""High-performance custom QAbstractScrollArea wafer map renderer."""

from __future__ import annotations

import math
from typing import Iterable

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QFont,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QAbstractScrollArea, QColorDialog, QMenu

from ..core.colors import ColorScheme
from ..core.model import BinType, Die, WaferMap


class WaferMapWidget(QAbstractScrollArea):
    """QPainter-based wafer grid widget replacing 32-bit MSFlexGrid ActiveX."""

    dieHovered = Signal(int, int, object)  # x, y, Die | None
    dieSelected = Signal(int, int, object)  # x, y, Die | None
    dieActivated = Signal(object)  # Die
    binTypeChanged = Signal(object)  # BinType
    requestKeywordScan = Signal()

    HEADER_WIDTH = 36
    HEADER_HEIGHT = 24
    MIN_CELL_W = 1.0
    MIN_CELL_H = 1.0
    MAX_CELL_W = 360.0
    MAX_CELL_H = 240.0
    TEXT_MIN_CELL_W = 8.0
    TEXT_MIN_CELL_H = 8.0

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._wm: WaferMap | None = None
        self._bin_type: BinType = BinType.DATA_BIN
        self._colors = ColorScheme()
        self._highlight_coords: set[tuple[int, int]] = set()
        self._cell_w: float = 6.0
        self._cell_h: float = 4.0
        self._fit_all: bool = True
        self._selected_coord: tuple[int, int] | None = None
        self._drag_start_cell: tuple[int, int] | None = None
        self._drag_current_cell: tuple[int, int] | None = None
        self._drag_start_pos: QPoint | None = None
        self._is_dragging: bool = False
        self._backdrop_color: QColor = QColor("#808080")

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

    def _cancel_drag(self) -> None:
        self._drag_start_cell = None
        self._drag_current_cell = None
        self._drag_start_pos = None
        self._is_dragging = False

    @property
    def wafer_map(self) -> WaferMap | None:
        return self._wm

    @property
    def bin_type(self) -> BinType:
        return self._bin_type

    @property
    def color_scheme(self) -> ColorScheme:
        return self._colors

    @property
    def selected_coord(self) -> tuple[int, int] | None:
        return self._selected_coord

    def set_backdrop_color(self, hex_color: str) -> None:
        self._backdrop_color = QColor(hex_color)
        self.viewport().update()

    def set_wafer_map(self, wm: WaferMap | None, *, keep_zoom: bool = False) -> None:
        self._wm = wm
        self._highlight_coords.clear()
        self._selected_coord = None
        self._cancel_drag()
        if not keep_zoom or self._fit_all:
            self.zoom_all()
        else:
            self._update_scrollbars()
            self.viewport().update()

    def set_bin_type(self, bin_type: BinType) -> None:
        self._bin_type = bin_type
        self.binTypeChanged.emit(bin_type)
        self.viewport().update()

    def set_highlight_dies(self, dies: Iterable[Die]) -> None:
        self._highlight_coords = {(d.x, d.y) for d in dies}
        self.viewport().update()

    def clear_highlight(self) -> None:
        self._highlight_coords.clear()
        self.viewport().update()

    def zoom_all(self) -> None:
        self._fit_all = True
        self._cancel_drag()
        if self._wm is None:
            self._cell_w = 10.0
            self._cell_h = 10.0
        else:
            vw = max(100, self.viewport().width() - self.HEADER_WIDTH - 2)
            vh = max(100, self.viewport().height() - self.HEADER_HEIGHT - 2)
            g = self._wm.grid
            self._cell_w = max(self.MIN_CELL_W, vw / max(1, g.xsize))
            self._cell_h = max(self.MIN_CELL_H, vh / max(1, g.ysize))
        self._update_scrollbars()
        self.viewport().update()

    def zoom_to_cells(self, col0: int, row0: int, col1: int, row1: int) -> None:
        """Zoom and scroll so the inclusive cell rectangle [col0..col1] x [row0..row1] fills the viewport."""
        if self._wm is None:
            return
        g = self._wm.grid
        c0, c1 = sorted((col0, col1))
        r0, r1 = sorted((row0, row1))
        c0 = max(0, min(g.xsize - 1, c0))
        c1 = max(0, min(g.xsize - 1, c1))
        r0 = max(0, min(g.ysize - 1, r0))
        r1 = max(0, min(g.ysize - 1, r1))

        sel_cols = max(1, c1 - c0 + 1)
        sel_rows = max(1, r1 - r0 + 1)
        self._fit_all = False

        # Re-run once if newly shown scrollbars shrink the viewport width/height.
        for _ in range(2):
            vp_w = self.viewport().width()
            vp_h = self.viewport().height()
            avail_w = max(1, vp_w - self.HEADER_WIDTH)
            avail_h = max(1, vp_h - self.HEADER_HEIGHT)
            self._cell_w = max(self.MIN_CELL_W, min(self.MAX_CELL_W, avail_w / sel_cols))
            self._cell_h = max(self.MIN_CELL_H, min(self.MAX_CELL_H, avail_h / sel_rows))
            self._update_scrollbars()
            if self.viewport().width() == vp_w and self.viewport().height() == vp_h:
                break

        sx = int(math.ceil(c0 * self._cell_w - 1e-9))
        sy = int(math.ceil(r0 * self._cell_h - 1e-9))
        hbar = self.horizontalScrollBar()
        vbar = self.verticalScrollBar()
        hbar.setValue(max(0, min(hbar.maximum(), sx)))
        vbar.setValue(max(0, min(vbar.maximum(), sy)))
        self.viewport().update()

    def zoom_to_coords(self, x0: int, y0: int, x1: int, y1: int) -> None:
        """Zoom to inclusive wafer coordinates (x0, y0)..(x1, y1)."""
        if self._wm is None:
            return
        g = self._wm.grid
        self.zoom_to_cells(x0 - g.xorg, y0 - g.yorg, x1 - g.xorg, y1 - g.yorg)

    def _zoom_by(self, factor: float, anchor: QPoint | None = None) -> None:
        self._fit_all = False
        old_cw = self._cell_w
        old_ch = self._cell_h

        if self._wm is None:
            if factor > 1.0:
                self._cell_w = min(self.MAX_CELL_W, max(old_cw * factor, old_cw + 1.5))
                self._cell_h = min(self.MAX_CELL_H, max(old_ch * factor, old_ch + 1.5))
            else:
                self._cell_w = max(self.MIN_CELL_W, min(old_cw * factor, old_cw - 1.0))
                self._cell_h = max(self.MIN_CELL_H, min(old_ch * factor, old_ch - 1.0))
            self._update_scrollbars()
            self.viewport().update()
            return

        vp_w = self.viewport().width()
        vp_h = self.viewport().height()
        if anchor is not None:
            ax = float(max(self.HEADER_WIDTH, min(vp_w, anchor.x())))
            ay = float(max(self.HEADER_HEIGHT, min(vp_h, anchor.y())))
        else:
            ax = self.HEADER_WIDTH + max(1, vp_w - self.HEADER_WIDTH) / 2.0
            ay = self.HEADER_HEIGHT + max(1, vp_h - self.HEADER_HEIGHT) / 2.0

        hbar = self.horizontalScrollBar()
        vbar = self.verticalScrollBar()
        old_sx = hbar.value()
        old_sy = vbar.value()
        col_f = (ax - self.HEADER_WIDTH + old_sx) / max(1e-9, old_cw)
        row_f = (ay - self.HEADER_HEIGHT + old_sy) / max(1e-9, old_ch)

        if factor > 1.0:
            self._cell_w = min(self.MAX_CELL_W, max(old_cw * factor, old_cw + 1.5))
            self._cell_h = min(self.MAX_CELL_H, max(old_ch * factor, old_ch + 1.5))
        else:
            self._cell_w = max(self.MIN_CELL_W, min(old_cw * factor, old_cw - 1.0))
            self._cell_h = max(self.MIN_CELL_H, min(old_ch * factor, old_ch - 1.0))

        self._update_scrollbars()
        new_sx = int(round(col_f * self._cell_w - (ax - self.HEADER_WIDTH)))
        new_sy = int(round(row_f * self._cell_h - (ay - self.HEADER_HEIGHT)))
        hbar.setValue(max(0, min(hbar.maximum(), new_sx)))
        vbar.setValue(max(0, min(vbar.maximum(), new_sy)))
        self.viewport().update()

    def zoom_in(self) -> None:
        self._zoom_by(1.35)

    def zoom_out(self) -> None:
        self._zoom_by(1.0 / 1.35)

    def _update_scrollbars(self) -> None:
        if self._wm is None:
            self.horizontalScrollBar().setRange(0, 0)
            self.verticalScrollBar().setRange(0, 0)
            return
        g = self._wm.grid
        content_w = int(math.ceil(g.xsize * self._cell_w))
        content_h = int(math.ceil(g.ysize * self._cell_h))
        avail_w = max(1, self.viewport().width() - self.HEADER_WIDTH)
        avail_h = max(1, self.viewport().height() - self.HEADER_HEIGHT)

        hmax = max(0, content_w - avail_w)
        vmax = max(0, content_h - avail_h)
        self.horizontalScrollBar().setPageStep(avail_w)
        self.horizontalScrollBar().setSingleStep(max(12, int(self._cell_w * 3)))
        self.horizontalScrollBar().setRange(0, hmax)
        self.verticalScrollBar().setPageStep(avail_h)
        self.verticalScrollBar().setSingleStep(max(12, int(self._cell_h * 3)))
        self.verticalScrollBar().setRange(0, vmax)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._fit_all:
            self.zoom_all()
        else:
            self._update_scrollbars()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            factor = 1.35 if event.angleDelta().y() > 0 else 1.0 / 1.35
            self._zoom_by(factor, anchor=event.position().toPoint())
            event.accept()
            return
        super().wheelEvent(event)

    def _cell_from_pos(self, pos: QPoint, *, clamp: bool = False) -> tuple[int, int] | None:
        if self._wm is None:
            return None
        px = pos.x()
        py = pos.y()
        if not clamp and (px < self.HEADER_WIDTH or py < self.HEADER_HEIGHT):
            return None
        sx = self.horizontalScrollBar().value()
        sy = self.verticalScrollBar().value()
        col = int(math.floor((px - self.HEADER_WIDTH + sx) / self._cell_w))
        row = int(math.floor((py - self.HEADER_HEIGHT + sy) / self._cell_h))
        g = self._wm.grid
        if clamp:
            col = max(0, min(g.xsize - 1, col))
            row = max(0, min(g.ysize - 1, row))
            return (col, row)
        if 0 <= col < g.xsize and 0 <= row < g.ysize:
            return (col, row)
        return None

    def _coord_from_pos(self, pos: QPoint) -> tuple[int, int] | None:
        cell = self._cell_from_pos(pos, clamp=False)
        if cell is None or self._wm is None:
            return None
        g = self._wm.grid
        return (g.xorg + cell[0], g.yorg + cell[1])

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position().toPoint()
        coord = self._coord_from_pos(pos)
        if coord is not None and self._wm is not None:
            x, y = coord
            self.dieHovered.emit(x, y, self._wm.die_at(x, y))

        if self._drag_start_cell is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            cell = self._cell_from_pos(pos, clamp=True)
            if cell is not None:
                if not self._is_dragging:
                    start_pos = self._drag_start_pos or pos
                    if cell != self._drag_start_cell or (pos - start_pos).manhattanLength() >= 4:
                        self._is_dragging = True
                self._drag_current_cell = cell
                self.viewport().update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton and (
            self._is_dragging or self._drag_start_cell is not None
        ):
            self._cancel_drag()
            self.viewport().update()
            event.accept()
            return

        if event.button() == Qt.MouseButton.LeftButton and self._wm is not None:
            pos = event.position().toPoint()
            cell = self._cell_from_pos(pos, clamp=False)
            if cell is not None:
                self._drag_start_cell = cell
                self._drag_current_cell = cell
                self._drag_start_pos = pos
                self._is_dragging = False
                g = self._wm.grid
                x, y = g.xorg + cell[0], g.yorg + cell[1]
                self._selected_coord = (x, y)
                die = self._wm.die_at(x, y)
                self.dieHovered.emit(x, y, die)
                self.dieSelected.emit(x, y, die)
                self.viewport().update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_start_cell is not None:
            pos = event.position().toPoint()
            start = self._drag_start_cell
            end = self._cell_from_pos(pos, clamp=True) or self._drag_current_cell or start
            was_dragging = self._is_dragging
            self._cancel_drag()
            if was_dragging and (start[0] != end[0] or start[1] != end[1]):
                self.zoom_to_cells(start[0], start[1], end[0], end[1])
            else:
                self.viewport().update()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        self._cancel_drag()
        if event.button() == Qt.MouseButton.LeftButton and self._wm is not None:
            coord = self._coord_from_pos(event.position().toPoint())
            if coord is not None:
                die = self._wm.die_at(*coord)
                if die is not None:
                    self.dieActivated.emit(die)
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Escape and (self._is_dragging or self._drag_start_cell is not None):
            self._cancel_drag()
            self.viewport().update()
            event.accept()
            return
        if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom_in()
            event.accept()
            return
        if key == Qt.Key.Key_Minus:
            self.zoom_out()
            event.accept()
            return
        if key in (Qt.Key.Key_Asterisk, Qt.Key.Key_multiply):
            self.zoom_all()
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        act_zoom_all = menu.addAction("Zoom All")
        act_zoom_all.triggered.connect(self.zoom_all)

        sub = menu.addMenu("Select Bin Type")
        group = QActionGroup(sub)
        group.setExclusive(True)
        for bt in BinType:
            act = QAction(bt.menu_label, sub, checkable=True)
            if bt == self._bin_type:
                act.setChecked(True)
            act.triggered.connect(lambda _checked=False, b=bt: self._on_select_bin_type(b))
            group.addAction(act)
            sub.addAction(act)

        menu.addSeparator()
        act_color_repaint = menu.addAction("Color Repaint")
        act_text_repaint = menu.addAction("Text Color Repaint")
        act_back_repaint = menu.addAction("Back Color Repaint")
        act_reset_colors = menu.addAction("Reset Colors")

        coord = self._coord_from_pos(event.pos())
        target_die = self._wm.die_at(*coord) if (self._wm and coord) else None

        act_color_repaint.triggered.connect(lambda: self._repaint_color(target_die, mode="both"))
        act_text_repaint.triggered.connect(lambda: self._repaint_color(target_die, mode="fg"))
        act_back_repaint.triggered.connect(lambda: self._repaint_color(target_die, mode="bg"))
        act_reset_colors.triggered.connect(self._reset_colors)

        menu.exec(event.globalPos())

    def _on_select_bin_type(self, bt: BinType) -> None:
        if bt == BinType.KEYWORD and self._wm is not None and not self._wm.keyword_values:
            self.requestKeywordScan.emit()
        self.set_bin_type(bt)

    def _repaint_color(self, die: Die | None, *, mode: str) -> None:
        if die is None or die.bin is None:
            self.viewport().update()
            return
        if mode in ("bg", "both"):
            c = QColorDialog.getColor(QColor("#00ff00"), self, f"Back Color for Bin {die.bin}")
            if c.isValid():
                self._colors.set_bin_colors(die.bin, bg=c.name())
        if mode in ("fg", "both"):
            c = QColorDialog.getColor(QColor("#000000"), self, f"Text Color for Bin {die.bin}")
            if c.isValid():
                self._colors.set_bin_colors(die.bin, fg=c.name())
        self.viewport().update()

    def _reset_colors(self) -> None:
        self._colors.reset()
        self.viewport().update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self.viewport())
        vp_rect = self.viewport().rect()
        painter.fillRect(vp_rect, self._backdrop_color)

        if self._wm is None:
            painter.setPen(QColor("#ffffff"))
            painter.drawText(vp_rect, Qt.AlignmentFlag.AlignCenter, "Open a .wmd file (File -> Open)")
            return

        wm = self._wm
        g = wm.grid
        hw = self.HEADER_WIDTH
        hh = self.HEADER_HEIGHT
        cw = self._cell_w
        ch = self._cell_h
        sx = self.horizontalScrollBar().value()
        sy = self.verticalScrollBar().value()

        # Visible column & row ranges
        c0 = max(0, int(math.floor(sx / cw)))
        c1 = min(g.xsize - 1, int(math.ceil((sx + vp_rect.width() - hw) / cw)))
        r0 = max(0, int(math.floor(sy / ch)))
        r1 = min(g.ysize - 1, int(math.ceil((sy + vp_rect.height() - hh) / ch)))

        draw_grid_lines = cw >= 4.0 and ch >= 3.0
        draw_cell_text = cw >= self.TEXT_MIN_CELL_W and ch >= self.TEXT_MIN_CELL_H
        kw_vals = wm.keyword_values

        # Pre-cache QColor and QFont objects to avoid per-cell overhead
        color_cache: dict[str, QColor] = {}
        font_cache: dict[int, QFont] = {}
        current_font_px: int | None = None
        base_font_px = max(6, min(15, int(round(ch * 0.56))))

        def qcol(hex_str: str) -> QColor:
            qc = color_cache.get(hex_str)
            if qc is None:
                qc = QColor(hex_str)
                color_cache[hex_str] = qc
            return qc

        # Draw die cells inside viewport clip
        painter.save()
        painter.setClipRect(QRect(hw, hh, vp_rect.width() - hw, vp_rect.height() - hh))
        border_pen = QPen(QColor("#c0c0c0"), 1)
        hl_pen = QPen(QColor("#ff0000"), 2)

        for row in range(r0, r1 + 1):
            y = g.yorg + row
            py = int(round(hh + row * ch - sy))
            py_next = int(round(hh + (row + 1) * ch - sy))
            cell_h_px = max(1, py_next - py)

            for col in range(c0, c1 + 1):
                x = g.xorg + col
                px = int(round(hw + col * cw - sx))
                px_next = int(round(hw + (col + 1) * cw - sx))
                cell_w_px = max(1, px_next - px)

                die = wm.die_at(x, y)
                bg_hex, fg_hex = self._colors.cell_colors(die)
                rect = QRect(px, py, cell_w_px, cell_h_px)
                painter.fillRect(rect, qcol(bg_hex))

                if draw_grid_lines:
                    painter.setPen(border_pen)
                    painter.drawLine(px + cell_w_px - 1, py, px + cell_w_px - 1, py + cell_h_px - 1)
                    painter.drawLine(px, py + cell_h_px - 1, px + cell_w_px - 1, py + cell_h_px - 1)

                if draw_cell_text and die is not None:
                    val = die.value_for_bin_type(self._bin_type, kw_vals)
                    if val:
                        max_w_px = int((cell_w_px - 2) / (max(1, len(val)) * 0.60))
                        px_size = min(base_font_px, max_w_px)
                        if len(val) == 1 and cell_w_px >= 7 and cell_h_px >= 7:
                            px_size = max(5, px_size)
                        min_req = 5 if len(val) == 1 else 6
                        if px_size >= min_req:
                            if px_size != current_font_px:
                                f = font_cache.get(px_size)
                                if f is None:
                                    f = QFont("Tahoma")
                                    f.setPixelSize(px_size)
                                    font_cache[px_size] = f
                                painter.setFont(f)
                                current_font_px = px_size
                            painter.setPen(qcol(fg_hex))
                            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, val)

                if (x, y) in self._highlight_coords:
                    painter.fillRect(rect, QColor(255, 255, 0, 110))
                    painter.setPen(hl_pen)
                    painter.drawRect(rect.adjusted(0, 0, -1, -1))

                if self._selected_coord == (x, y):
                    painter.setPen(QPen(QColor("#0000ff"), 2))
                    painter.drawRect(rect.adjusted(0, 0, -1, -1))

        # Rubber-band drag-selection zoom overlay
        drag_c_range: tuple[int, int] | None = None
        drag_r_range: tuple[int, int] | None = None
        if (
            self._is_dragging
            and self._drag_start_cell is not None
            and self._drag_current_cell is not None
        ):
            sc0, sc1 = sorted((self._drag_start_cell[0], self._drag_current_cell[0]))
            sr0, sr1 = sorted((self._drag_start_cell[1], self._drag_current_cell[1]))
            drag_c_range = (sc0, sc1)
            drag_r_range = (sr0, sr1)
            rx0 = int(round(hw + sc0 * cw - sx))
            ry0 = int(round(hh + sr0 * ch - sy))
            rx1 = int(round(hw + (sc1 + 1) * cw - sx))
            ry1 = int(round(hh + (sr1 + 1) * ch - sy))
            sel_rect = QRect(rx0, ry0, max(1, rx1 - rx0), max(1, ry1 - ry0))
            painter.fillRect(sel_rect, QColor(0, 120, 215, 55))
            painter.setPen(QPen(QColor("#ffffff"), 3))
            painter.drawRect(sel_rect.adjusted(0, 0, -1, -1))
            painter.setPen(QPen(QColor("#0050c8"), 2))
            painter.drawRect(sel_rect.adjusted(0, 0, -1, -1))

            x0_w, x1_w = g.xorg + sc0, g.xorg + sc1
            y0_w, y1_w = g.yorg + sr0, g.yorg + sr1
            badge_txt = f"X:{x0_w}-{x1_w} Y:{y0_w}-{y1_w} ({sc1 - sc0 + 1}x{sr1 - sr0 + 1})"
            badge_font = QFont("Tahoma")
            badge_font.setPixelSize(11)
            painter.setFont(badge_font)
            fm = painter.fontMetrics()
            tw = fm.horizontalAdvance(badge_txt) + 12
            th = fm.height() + 6
            bx = sel_rect.right() - tw if sel_rect.right() - tw >= hw + 2 else sel_rect.left()
            by = sel_rect.top() - th - 4
            if by < hh + 2:
                by = sel_rect.bottom() + 4
            if by + th > vp_rect.height() - 2:
                by = max(hh + 2, sel_rect.top() + 4)
            bx = max(hw + 2, min(vp_rect.width() - tw - 2, bx))
            badge_rect = QRect(bx, by, tw, th)
            painter.fillRect(badge_rect, QColor(24, 24, 24, 215))
            painter.setPen(QColor("#ffffff"))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_txt)

        painter.restore()

        # Draw fixed X header row & Y header column (MSFlexGrid classic look)
        hdr_bg = QColor("#e6e6e6")
        hdr_sel_bg = QColor("#bdd7f5")
        hdr_border = QColor("#707070")
        hdr_font_lg = QFont("Tahoma")
        hdr_font_lg.setPixelSize(12)
        hdr_font_sm = QFont("Tahoma")
        hdr_font_sm.setPixelSize(9)

        # X header
        painter.save()
        painter.setClipRect(QRect(hw, 0, vp_rect.width() - hw, hh))
        col_step = max(1, int(math.ceil(12.0 / max(1.0, cw))))
        for col in range(c0, c1 + 1):
            px = int(round(hw + col * cw - sx))
            px_next = int(round(hw + (col + 1) * cw - sx))
            r = QRect(px, 0, max(1, px_next - px), hh)
            in_sel_col = drag_c_range is not None and drag_c_range[0] <= col <= drag_c_range[1]
            painter.fillRect(r, hdr_sel_bg if in_sel_col else hdr_bg)
            painter.setPen(hdr_border)
            painter.drawRect(r.adjusted(0, 0, -1, -1))
            if col % col_step == 0 and r.width() >= 5:
                painter.setPen(QColor("#000000"))
                label = str(g.xorg + col)
                if r.width() < 22:
                    painter.setFont(hdr_font_sm)
                    painter.save()
                    painter.translate(r.center().x() + 3, r.bottom() - 2)
                    painter.rotate(-90)
                    painter.drawText(0, 0, label)
                    painter.restore()
                else:
                    painter.setFont(hdr_font_lg)
                    painter.drawText(r, Qt.AlignmentFlag.AlignCenter, label)
        painter.restore()

        # Y header
        painter.save()
        painter.setClipRect(QRect(0, hh, hw, vp_rect.height() - hh))
        row_step = max(1, int(math.ceil(12.0 / max(1.0, ch))))
        for row in range(r0, r1 + 1):
            py = int(round(hh + row * ch - sy))
            py_next = int(round(hh + (row + 1) * ch - sy))
            r = QRect(0, py, hw, max(1, py_next - py))
            in_sel_row = drag_r_range is not None and drag_r_range[0] <= row <= drag_r_range[1]
            painter.fillRect(r, hdr_sel_bg if in_sel_row else hdr_bg)
            painter.setPen(hdr_border)
            painter.drawRect(r.adjusted(0, 0, -1, -1))
            if row % row_step == 0 and r.height() >= 8:
                painter.setFont(hdr_font_lg if r.height() >= 16 else hdr_font_sm)
                painter.setPen(QColor("#000000"))
                painter.drawText(r, Qt.AlignmentFlag.AlignCenter, str(g.yorg + row))
        painter.restore()

        # Top-left "Y\X" corner cell
        corner = QRect(0, 0, hw, hh)
        painter.fillRect(corner, hdr_bg)
        painter.setPen(hdr_border)
        painter.drawRect(corner.adjusted(0, 0, -1, -1))
        painter.setFont(hdr_font_lg)
        painter.setPen(QColor("#000000"))
        painter.drawText(corner, Qt.AlignmentFlag.AlignCenter, "Y\\X")
