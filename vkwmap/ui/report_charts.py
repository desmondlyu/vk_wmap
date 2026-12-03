"""PySide6 QPainter chart dialogs: Bin Histogram and Per-Site Heatmap."""

from __future__ import annotations

import math
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ..core.colors import ColorScheme
from ..core.model import BinType, WaferMap
from ..datalog.index import DatalogStore
from ..reports.bin_per_site import (
    PerSiteBinMatrix,
    PerSiteTestTimeMatrix,
    compute_bin_per_site,
    render_bin_per_site,
    render_test_time_per_site,
)
from ..reports.bin_summary import compute_bin_counts, render_bin_summary
from ..ui_common.theme import DARK_THEME, ThemeTokens
from .qt_theme import build_qt_stylesheet, svg_qicon


def _contrast_text(bg: QColor) -> QColor:
    lum = 0.299 * bg.red() + 0.587 * bg.green() + 0.114 * bg.blue()
    return QColor("#090E14") if lum >= 145.0 else QColor("#F8FAFC")


def _lerp_color(c0: QColor, c1: QColor, t: float) -> QColor:
    clamped = max(0.0, min(1.0, t))
    return QColor(
        round(c0.red() + (c1.red() - c0.red()) * clamped),
        round(c0.green() + (c1.green() - c0.green()) * clamped),
        round(c0.blue() + (c1.blue() - c0.blue()) * clamped),
    )


_DARK_HEATMAP_STOPS: tuple[tuple[float, str], ...] = (
    (0.0, "#132B3A"),
    (0.30, "#0E6BA8"),
    (0.60, "#F59E0B"),
    (0.85, "#F97316"),
    (1.0, "#EF4444"),
)
_LIGHT_HEATMAP_STOPS: tuple[tuple[float, str], ...] = (
    (0.0, "#E0F2FE"),
    (0.30, "#7DD3FC"),
    (0.60, "#FDE047"),
    (0.85, "#FB923C"),
    (1.0, "#DC2626"),
)


def _heatmap_color(
    ratio: float, theme: ThemeTokens, *, zero_as_empty: bool = True
) -> QColor:
    if zero_as_empty and ratio <= 0.0:
        return QColor(theme.bg_surface_alt)
    t = max(0.0, min(1.0, ratio))
    stops = _DARK_HEATMAP_STOPS if theme.is_dark else _LIGHT_HEATMAP_STOPS
    for i in range(len(stops) - 1):
        t0, hex0 = stops[i]
        t1, hex1 = stops[i + 1]
        if t <= t1:
            span = max(1e-9, t1 - t0)
            return _lerp_color(QColor(hex0), QColor(hex1), (t - t0) / span)
    return QColor(stops[-1][1])


def _fmt_sec(val: float) -> str:
    av = abs(val)
    if av >= 1000.0:
        return f"{val:,.1f}s"
    if av >= 10.0:
        return f"{val:.1f}s"
    return f"{val:.2f}s"


class _TimeScanSignals(QObject):
    """Cross-thread signals for background Total Test Time scanning."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(str)


def _nice_ceil(val: int) -> int:
    if val <= 0:
        return 1
    if val <= 5:
        return val
    exp = math.floor(math.log10(val))
    base = 10**exp
    for mult in (1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0):
        cand = int(math.ceil(mult * base))
        if cand >= val:
            return cand
    return int(10 * base)


def _fmt_tick(val: int) -> str:
    if val >= 1_000_000:
        return f"{val / 1_000_000:.1f}M"
    if val >= 10_000:
        return f"{val // 1_000}k"
    return f"{val:,}"


class _BinHistogramCanvas(QWidget):
    """Custom QPainter bar-chart canvas with linear/log Y axis and hover tooltips."""

    barHovered = Signal(object)

    MARGIN_LEFT = 68
    MARGIN_TOP = 34
    MARGIN_RIGHT = 24
    MARGIN_BOTTOM = 54

    def __init__(
        self,
        *,
        color_scheme: ColorScheme | None = None,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._color_scheme = color_scheme
        self._theme = theme
        self._items: list[tuple[int, int, float, bool]] = []
        self._total_dies = 0
        self._log_scale = False
        self._hovered_idx: int | None = None
        self.setMouseTracking(True)

    def set_data(
        self,
        items: list[tuple[int, int, float, bool]],
        total_dies: int,
        *,
        log_scale: bool,
    ) -> None:
        self._items = items
        self._total_dies = total_dies
        self._log_scale = log_scale
        self._hovered_idx = None
        min_w = max(680, self.MARGIN_LEFT + self.MARGIN_RIGHT + len(items) * 54)
        self.setMinimumSize(min_w, 380)
        self.updateGeometry()
        self.update()

    def _bar_rects(self) -> list[tuple[QRectF, int, int, float, bool]]:
        n = len(self._items)
        if n == 0:
            return []
        plot_w = max(1.0, float(self.width() - self.MARGIN_LEFT - self.MARGIN_RIGHT))
        plot_h = max(1.0, float(self.height() - self.MARGIN_TOP - self.MARGIN_BOTTOM))
        baseline_y = float(self.MARGIN_TOP) + plot_h
        max_cnt = max(cnt for _b, cnt, _p, _ok in self._items)
        y_ceil = max(1, _nice_ceil(max_cnt))
        log_denom = math.log10(max_cnt + 1) if max_cnt > 0 else 1.0

        step = plot_w / n
        bar_w = max(12.0, min(64.0, step * 0.62))
        out: list[tuple[QRectF, int, int, float, bool]] = []
        for idx, (bin_id, cnt, pct, is_pass) in enumerate(self._items):
            if cnt <= 0:
                frac = 0.0
            elif self._log_scale:
                frac = math.log10(cnt + 1) / max(1e-9, log_denom)
            else:
                frac = cnt / y_ceil
            h = max(2.0 if cnt > 0 else 0.0, plot_h * min(1.0, frac))
            cx = self.MARGIN_LEFT + step * (idx + 0.5)
            rect = QRectF(cx - bar_w * 0.5, baseline_y - h, bar_w, h)
            out.append((rect, bin_id, cnt, pct, is_pass))
        return out

    def bar_at_pos(self, pos: QPoint) -> tuple[int, tuple[int, int, float, bool]] | None:
        baseline_y = self.height() - self.MARGIN_BOTTOM
        for idx, (rect, bin_id, cnt, pct, is_pass) in enumerate(self._bar_rects()):
            hit = QRectF(rect.left() - 4.0, self.MARGIN_TOP, rect.width() + 8.0, baseline_y - self.MARGIN_TOP + 24.0)
            if hit.contains(pos.x(), pos.y()):
                return idx, (bin_id, cnt, pct, is_pass)
        return None

    def _bar_fill(self, bin_id: int, is_pass: bool) -> QColor:
        if self._color_scheme is not None and bin_id in self._color_scheme.bin_bg_overrides:
            return QColor(self._color_scheme.bin_bg_overrides[bin_id])
        return QColor(self._theme.pass_color if is_pass else self._theme.fail_color)

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(event.rect(), QColor(self._theme.bg_surface))

        if not self._items:
            p.setPen(QColor(self._theme.text_muted))
            p.setFont(QFont("Segoe UI", 11))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No bins match the current filter.")
            p.end()
            return

        plot_w = max(1, self.width() - self.MARGIN_LEFT - self.MARGIN_RIGHT)
        plot_h = max(1, self.height() - self.MARGIN_TOP - self.MARGIN_BOTTOM)
        baseline_y = self.MARGIN_TOP + plot_h
        max_cnt = max(cnt for _b, cnt, _p, _ok in self._items)
        y_ceil = max(1, _nice_ceil(max_cnt))

        # Horizontal gridlines & Y ticks
        tick_font = QFont("Consolas", 9)
        p.setFont(tick_font)
        grid_pen = QPen(QColor(self._theme.border))
        grid_pen.setStyle(Qt.PenStyle.DashLine)
        label_color = QColor(self._theme.text_secondary)

        if self._log_scale:
            log_denom = max(1e-9, math.log10(max_cnt + 1))
            tick_vals = [0]
            pow10 = 1
            while pow10 <= max_cnt:
                tick_vals.append(pow10)
                pow10 *= 10
            if max_cnt not in tick_vals:
                tick_vals.append(max_cnt)
            tick_positions = [
                (
                    v,
                    baseline_y - plot_h * (0.0 if v == 0 else math.log10(v + 1) / log_denom),
                )
                for v in tick_vals
            ]
        else:
            tick_positions = []
            for step_idx in range(5):
                val = round(y_ceil * step_idx / 4)
                y = baseline_y - plot_h * (step_idx / 4)
                tick_positions.append((val, y))

        for val, y in tick_positions:
            p.setPen(grid_pen)
            p.drawLine(self.MARGIN_LEFT, round(y), self.MARGIN_LEFT + plot_w, round(y))
            p.setPen(label_color)
            p.drawText(
                QRectF(4.0, y - 10.0, self.MARGIN_LEFT - 12.0, 20.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                _fmt_tick(val),
            )

        # Axes
        axis_pen = QPen(QColor(self._theme.border), 1.5)
        p.setPen(axis_pen)
        p.drawLine(self.MARGIN_LEFT, self.MARGIN_TOP, self.MARGIN_LEFT, baseline_y)
        p.drawLine(self.MARGIN_LEFT, baseline_y, self.MARGIN_LEFT + plot_w, baseline_y)

        # Bars + value labels + X labels
        val_font = QFont("Consolas", 8, QFont.Weight.DemiBold)
        x_font = QFont("Consolas", 9)
        bars = self._bar_rects()
        for idx, (rect, bin_id, cnt, pct, is_pass) in enumerate(bars):
            hovered = idx == self._hovered_idx
            fill = self._bar_fill(bin_id, is_pass)
            if hovered:
                fill = fill.lighter(115) if self._theme.is_dark else fill.darker(108)

            radius = min(4.0, rect.width() * 0.25, rect.height() * 0.5)
            path = QPainterPath()
            if radius > 0.5 and rect.height() >= radius * 2:
                path.moveTo(rect.left(), rect.bottom())
                path.lineTo(rect.left(), rect.top() + radius)
                path.quadTo(rect.left(), rect.top(), rect.left() + radius, rect.top())
                path.lineTo(rect.right() - radius, rect.top())
                path.quadTo(rect.right(), rect.top(), rect.right(), rect.top() + radius)
                path.lineTo(rect.right(), rect.bottom())
                path.closeSubpath()
                p.fillPath(path, fill)
                if hovered:
                    p.setPen(QPen(QColor(self._theme.accent), 2.0))
                    p.drawPath(path)
            else:
                p.fillRect(rect, fill)
                if hovered:
                    p.setPen(QPen(QColor(self._theme.accent), 2.0))
                    p.drawRect(rect)

            # Value above bar
            p.setFont(val_font)
            p.setPen(QColor(self._theme.text_primary))
            top_txt = f"{cnt:,}" if rect.width() < 46 else f"{cnt:,} ({pct:.1f}%)"
            p.drawText(
                QRectF(rect.center().x() - 42.0, max(2.0, rect.top() - 20.0), 84.0, 18.0),
                Qt.AlignmentFlag.AlignCenter,
                top_txt,
            )

            # X tick label
            p.setFont(x_font)
            p.setPen(QColor(self._theme.accent if hovered else self._theme.text_primary))
            p.drawText(
                QRectF(rect.center().x() - 28.0, baseline_y + 6.0, 56.0, 18.0),
                Qt.AlignmentFlag.AlignCenter,
                f"B{bin_id}",
            )
            p.setPen(QColor(self._theme.pass_color if is_pass else self._theme.fail_color))
            p.setFont(QFont("Segoe UI", 7))
            p.drawText(
                QRectF(rect.center().x() - 28.0, baseline_y + 24.0, 56.0, 14.0),
                Qt.AlignmentFlag.AlignCenter,
                "PASS" if is_pass else "FAIL",
            )
        p.end()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        hit = self.bar_at_pos(event.position().toPoint())
        new_idx = hit[0] if hit is not None else None
        if new_idx != self._hovered_idx:
            self._hovered_idx = new_idx
            self.update()
        if hit is not None:
            _idx, payload = hit
            bin_id, cnt, pct, is_pass = payload
            self.barHovered.emit(payload)
            status = "PASS" if is_pass else "FAIL"
            QToolTip.showText(
                event.globalPosition().toPoint(),
                f"Bin {bin_id} ({status}): {cnt:,} dies ({pct:.2f}%)",
                self,
            )
        else:
            self.barHovered.emit(None)
            QToolTip.hideText()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hovered_idx is not None:
            self._hovered_idx = None
            self.update()
        self.barHovered.emit(None)
        super().leaveEvent(event)

    def render_to_pixmap(self) -> QPixmap:
        pix = QPixmap(self.size())
        pix.fill(QColor(self._theme.bg_surface))
        self.render(pix)
        return pix


class BinHistogramDialog(QDialog):
    """Interactive Bin distribution histogram replacing the ASCII BinSummary dialog."""

    def __init__(
        self,
        wm: WaferMap,
        bin_type: BinType = BinType.DATA_BIN,
        *,
        color_scheme: ColorScheme | None = None,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._wm = wm
        self._bin_type = bin_type
        self._color_scheme = color_scheme
        self._theme = theme
        self._counts, self._pass_flags = compute_bin_counts(wm, bin_type)
        self._total = sum(self._counts.values())
        self._label = wm.bin_type_label(bin_type)

        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setWindowTitle(f"{self._label} — Bin Histogram")
        self.setWindowIcon(svg_qicon("bin_report", theme=theme, size=20))
        self.resize(940, 580)
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        pass_cnt = sum(c for b, c in self._counts.items() if self._pass_flags.get(b, False))
        fail_cnt = self._total - pass_cnt
        yield_pct = (pass_cnt * 100.0 / self._total) if self._total > 0 else 0.0

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self.summary_lbl = QLabel(
            f"Total: {self._total:,} dies  |  Bins: {len(self._counts)}  |  "
            f"Pass: {pass_cnt:,} ({yield_pct:.2f}%)  |  Fail: {fail_cnt:,}",
            self,
        )
        self.summary_lbl.setObjectName("inspectorMeta")
        hdr.addWidget(self.summary_lbl, 1)

        self.sort_combo = QComboBox(self)
        self.sort_combo.addItems(["Bin # ↑", "Count ↓ (Pareto)"])
        self.scale_combo = QComboBox(self)
        self.scale_combo.addItems(["Linear", "Log"])
        self.filter_combo = QComboBox(self)
        self.filter_combo.addItems(["All Bins", "Fail Only"])
        for cb in (self.sort_combo, self.scale_combo, self.filter_combo):
            cb.setFixedHeight(28)
            hdr.addWidget(cb)
        layout.addLayout(hdr)

        self.canvas = _BinHistogramCanvas(color_scheme=color_scheme, theme=theme)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.canvas)
        layout.addWidget(self.scroll, 1)

        self.hover_lbl = QLabel("Hover over any bar to inspect exact count & share", self)
        self.hover_lbl.setObjectName("inspectorMeta")
        layout.addWidget(self.hover_lbl)

        btn_row = QHBoxLayout()
        btn_png = QPushButton("Save .PNG", self)
        btn_copy = QPushButton("Copy Table", self)
        btn_save = QPushButton("Save .TXT", self)
        btn_close = QPushButton("Close", self)
        for btn, icon_name in (
            (btn_png, "save"),
            (btn_copy, "copy"),
            (btn_save, "save"),
            (btn_close, "exit"),
        ):
            btn.setIcon(svg_qicon(icon_name, theme=theme, size=16))
            btn.setIconSize(QSize(16, 16))
        btn_row.addWidget(btn_png)
        btn_row.addWidget(btn_copy)
        btn_row.addWidget(btn_save)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

        self.sort_combo.currentIndexChanged.connect(self._refresh)
        self.scale_combo.currentIndexChanged.connect(self._refresh)
        self.filter_combo.currentIndexChanged.connect(self._refresh)
        self.canvas.barHovered.connect(self._on_bar_hovered)
        btn_png.clicked.connect(self._save_png)
        btn_copy.clicked.connect(
            lambda: QApplication.clipboard().setText(render_bin_summary(self._wm, self._bin_type))
        )
        btn_save.clicked.connect(self._save_txt)
        btn_close.clicked.connect(self.close)

        self._refresh()

    def _refresh(self) -> None:
        fail_only = self.filter_combo.currentIndex() == 1
        pareto = self.sort_combo.currentIndex() == 1
        log_scale = self.scale_combo.currentIndex() == 1

        items: list[tuple[int, int, float, bool]] = []
        for bin_id, cnt in self._counts.items():
            is_pass = self._pass_flags.get(bin_id, False)
            if fail_only and is_pass:
                continue
            pct = (cnt * 100.0 / self._total) if self._total > 0 else 0.0
            items.append((bin_id, cnt, pct, is_pass))

        if pareto:
            items.sort(key=lambda it: (-it[1], it[0]))
        else:
            items.sort(key=lambda it: it[0])

        self.canvas.set_data(items, self._total, log_scale=log_scale)

    def _on_bar_hovered(self, payload: object) -> None:
        if payload is None:
            self.hover_lbl.setText("Hover over any bar to inspect exact count & share")
            return
        bin_id, cnt, pct, is_pass = payload
        status = "PASS" if is_pass else "FAIL"
        self.hover_lbl.setText(
            f"Bin {bin_id}  |  Status: {status}  |  Count: {cnt:,} / {self._total:,} ({pct:.2f}%)"
        )

    def _save_png(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Histogram Image", "BinSummary_Histogram.png", "PNG Files (*.png);;All Files (*.*)"
        )
        if path:
            self.canvas.render_to_pixmap().save(path, "PNG")

    def _save_txt(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Bin Summary", "BinSummary.TXT", "Text Files (*.txt);;All Files (*.*)"
        )
        if path:
            Path(path).write_bytes(render_bin_summary(self._wm, self._bin_type).encode("utf-8"))


class _ColorbarLegend(QWidget):
    """Compact gradient colorbar indicator for the Per-Site Heatmap."""

    def __init__(self, *, theme: ThemeTokens = DARK_THEME, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.setFixedSize(176, 24)

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setFont(QFont("Segoe UI", 8))
        p.setPen(QColor(self._theme.text_secondary))
        p.drawText(QRect(0, 0, 26, self.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "Low")
        p.drawText(QRect(144, 0, 32, self.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "High")

        bar_rect = QRectF(30.0, 6.0, 110.0, 12.0)
        grad = QLinearGradient(bar_rect.left(), 0.0, bar_rect.right(), 0.0)
        stops = _DARK_HEATMAP_STOPS if self._theme.is_dark else _LIGHT_HEATMAP_STOPS
        for stop, hex_col in stops:
            grad.setColorAt(stop, QColor(hex_col))
        p.fillRect(bar_rect, grad)
        p.setPen(QPen(QColor(self._theme.border), 1.0))
        p.drawRect(bar_rect)
        p.end()


class _PerSiteHeatmapCanvas(QWidget):
    """Clipped QPainter Site x Bin / Site x Shot Test Time heatmap matrix."""

    cellHovered = Signal(object)

    HEADER_W = 84
    HEADER_H = 40
    CELL_W = 66
    TIME_CELL_W = 78
    CELL_H = 24
    PAD = 10

    def __init__(
        self,
        matrix: PerSiteBinMatrix,
        *,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._matrix = matrix
        self._mode: str = "bin"
        self._bins: list[int] = list(matrix.bins)
        self._time_matrix: PerSiteTestTimeMatrix | None = None
        self._time_status_msg: str = ""
        self._per_bin_norm = True
        self._show_pct = False
        self._show_delta = False
        self._theme = theme
        self._hovered: tuple[int, int] | None = None
        self._col_max: dict[int, int] = {}
        self._global_max = 1
        self.setMouseTracking(True)
        self.set_options(self._bins, per_bin_norm=True, show_pct=False)

    def _cell_w(self) -> int:
        return self.TIME_CELL_W if self._mode == "time" else self.CELL_W

    def set_options(
        self,
        bins: list[int],
        *,
        per_bin_norm: bool,
        show_pct: bool,
    ) -> None:
        self._mode = "bin"
        self._bins = bins
        self._per_bin_norm = per_bin_norm
        self._show_pct = show_pct
        self._hovered = None

        self._col_max = {}
        global_max = 1
        for b in self._bins:
            cmax = 1
            for s in self._matrix.sites:
                cnt = self._matrix.counts.get((s, b), 0)
                if cnt > cmax:
                    cmax = cnt
                if cnt > global_max:
                    global_max = cnt
            self._col_max[b] = cmax
        self._global_max = global_max

        n_cols = len(self._bins) + 1
        n_rows = len(self._matrix.sites) + 1
        w = max(560, self.PAD * 2 + self.HEADER_W + n_cols * self.CELL_W)
        h = max(320, self.PAD * 2 + self.HEADER_H + n_rows * self.CELL_H)
        self.setFixedSize(w, h)
        self.updateGeometry()
        self.update()

    def set_time_mode(
        self,
        matrix: PerSiteTestTimeMatrix | None,
        *,
        per_shot_norm: bool,
        show_delta: bool,
        status_msg: str = "",
    ) -> None:
        self._mode = "time"
        self._time_matrix = matrix
        self._per_bin_norm = per_shot_norm
        self._show_delta = show_delta
        self._time_status_msg = status_msg
        self._hovered = None

        if matrix is not None and matrix.shots and matrix.sites:
            n_cols = len(matrix.shots) + 1
            n_rows = len(matrix.sites) + 1
            w = max(560, self.PAD * 2 + self.HEADER_W + n_cols * self.TIME_CELL_W)
            h = max(320, self.PAD * 2 + self.HEADER_H + n_rows * self.CELL_H)
        else:
            w, h = 560, 320
        self.setFixedSize(w, h)
        self.updateGeometry()
        self.update()

    def cell_at_pos(self, pos: QPoint) -> tuple[int, int] | None:
        cw = self._cell_w()
        gx = pos.x() - (self.PAD + self.HEADER_W)
        gy = pos.y() - (self.PAD + self.HEADER_H)
        if gx < 0 or gy < 0:
            return None
        col = gx // cw
        row = gy // self.CELL_H
        if self._mode == "time":
            m = self._time_matrix
            if m is None or not m.shots or not m.sites:
                return None
            if 0 <= row < len(m.sites) and 0 <= col < len(m.shots):
                return (row, col)
            return None
        if not self._bins or not self._matrix.sites:
            return None
        if 0 <= row < len(self._matrix.sites) and 0 <= col < len(self._bins):
            return (row, col)
        return None

    def paintEvent(self, event: QPaintEvent) -> None:
        if self._mode == "time":
            self._paint_time_mode(event)
            return

        p = QPainter(self)
        p.fillRect(event.rect(), QColor(self._theme.bg_surface))

        if not self._bins or not self._matrix.sites:
            p.setPen(QColor(self._theme.text_muted))
            p.setFont(QFont("Segoe UI", 11))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No bins match the current filter.")
            p.end()
            return

        x0 = self.PAD + self.HEADER_W
        y0 = self.PAD + self.HEADER_H
        n_sites = len(self._matrix.sites)
        n_bins = len(self._bins)
        clip = event.rect()

        border_pen = QPen(QColor(self._theme.border), 1.0)
        hdr_bg = QColor(self._theme.bg_surface_alt)
        hdr_font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
        cell_font = QFont("Consolas", 9)
        total_font = QFont("Consolas", 9, QFont.Weight.Bold)

        # Corner cell
        corner = QRect(self.PAD, self.PAD, self.HEADER_W, self.HEADER_H)
        if corner.intersects(clip):
            p.fillRect(corner, hdr_bg)
            p.setPen(border_pen)
            p.drawRect(corner)
            p.setFont(hdr_font)
            p.setPen(QColor(self._theme.text_secondary))
            p.drawText(corner, Qt.AlignmentFlag.AlignCenter, "Site \\ Bin")

        # Column range overlapping clip rect
        col_start = max(0, (clip.left() - x0) // self.CELL_W)
        col_end = min(n_bins, (clip.right() - x0) // self.CELL_W)
        row_start = max(0, (clip.top() - y0) // self.CELL_H)
        row_end = min(n_sites, (clip.bottom() - y0) // self.CELL_H)

        hovered_row = self._hovered[0] if self._hovered is not None else -1
        hovered_col = self._hovered[1] if self._hovered is not None else -1

        # Top Bin headers + Total header
        for c in range(col_start, col_end + 1):
            rect = QRect(x0 + c * self.CELL_W, self.PAD, self.CELL_W, self.HEADER_H)
            if not rect.intersects(clip):
                continue
            p.fillRect(rect, hdr_bg)
            p.setPen(border_pen)
            p.drawRect(rect)
            p.setFont(hdr_font)
            if c < n_bins:
                bin_id = self._bins[c]
                is_pass = bin_id in self._matrix.pass_bins
                stripe_col = QColor(self._theme.pass_color if is_pass else self._theme.fail_color)
                p.fillRect(QRect(rect.left() + 1, rect.bottom() - 3, rect.width() - 1, 3), stripe_col)
                p.setPen(QColor(self._theme.accent if c == hovered_col else self._theme.text_primary))
                p.drawText(rect.adjusted(2, 0, -2, -3), Qt.AlignmentFlag.AlignCenter, f"Bin {bin_id}")
            else:
                p.setPen(QColor(self._theme.text_secondary))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Total")

        # Left Site headers + Total row header
        for r in range(row_start, row_end + 1):
            rect = QRect(self.PAD, y0 + r * self.CELL_H, self.HEADER_W, self.CELL_H)
            if not rect.intersects(clip):
                continue
            p.fillRect(rect, hdr_bg)
            p.setPen(border_pen)
            p.drawRect(rect)
            p.setFont(hdr_font)
            if r < n_sites:
                site = self._matrix.sites[r]
                p.setPen(QColor(self._theme.accent if r == hovered_row else self._theme.text_primary))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"Site {site}")
            else:
                p.setPen(QColor(self._theme.text_secondary))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Total")

        # Heatmap body cells + row Total column
        for r in range(row_start, min(n_sites, row_end + 1)):
            site = self._matrix.sites[r]
            site_tot = self._matrix.site_totals.get(site, 0)
            cy = y0 + r * self.CELL_H
            for c in range(col_start, col_end + 1):
                rect = QRect(x0 + c * self.CELL_W, cy, self.CELL_W, self.CELL_H)
                if not rect.intersects(clip):
                    continue
                if c < n_bins:
                    bin_id = self._bins[c]
                    cnt = self._matrix.counts.get((site, bin_id), 0)
                    denom = self._col_max[bin_id] if self._per_bin_norm else self._global_max
                    ratio = (cnt / denom) if cnt > 0 and denom > 0 else 0.0
                    bg = _heatmap_color(ratio, self._theme)
                    p.fillRect(rect, bg)
                    p.setPen(border_pen)
                    p.drawRect(rect)
                    p.setFont(cell_font)
                    if cnt == 0:
                        p.setPen(QColor(self._theme.text_muted))
                        txt = "0"
                    else:
                        p.setPen(_contrast_text(bg))
                        if self._show_pct:
                            pct = (cnt * 100.0 / site_tot) if site_tot > 0 else 0.0
                            txt = f"{pct:.1f}%"
                        else:
                            txt = f"{cnt:,}"
                    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, txt)
                else:
                    p.fillRect(rect, hdr_bg)
                    p.setPen(border_pen)
                    p.drawRect(rect)
                    p.setFont(total_font)
                    p.setPen(QColor(self._theme.text_primary))
                    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{site_tot:,}")

        # Bottom Total row
        if row_end >= n_sites:
            ty = y0 + n_sites * self.CELL_H
            for c in range(col_start, col_end + 1):
                rect = QRect(x0 + c * self.CELL_W, ty, self.CELL_W, self.CELL_H)
                if not rect.intersects(clip):
                    continue
                p.fillRect(rect, hdr_bg)
                p.setPen(border_pen)
                p.drawRect(rect)
                p.setFont(total_font)
                val = (
                    self._matrix.bin_totals.get(self._bins[c], 0)
                    if c < n_bins
                    else self._matrix.grand_total
                )
                p.setPen(QColor(self._theme.accent if c == n_bins else self._theme.text_primary))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{val:,}")

        # Hovered cell highlight border
        if self._hovered is not None:
            hr, hc = self._hovered
            if 0 <= hr < n_sites and 0 <= hc < n_bins:
                hrect = QRect(x0 + hc * self.CELL_W, y0 + hr * self.CELL_H, self.CELL_W, self.CELL_H)
                p.setPen(QPen(QColor(self._theme.accent), 2.0))
                p.drawRect(hrect.adjusted(1, 1, -1, -1))
        p.end()

    def _paint_time_mode(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.fillRect(event.rect(), QColor(self._theme.bg_surface))

        m = self._time_matrix
        if m is None or not m.shots or not m.sites:
            p.setPen(QColor(self._theme.text_muted))
            p.setFont(QFont("Segoe UI", 11))
            msg = self._time_status_msg or "No Site datalog Total Test Time records found for this wafer."
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, msg)
            p.end()
            return

        cw = self.TIME_CELL_W
        x0 = self.PAD + self.HEADER_W
        y0 = self.PAD + self.HEADER_H
        n_sites = len(m.sites)
        n_shots = len(m.shots)
        clip = event.rect()

        border_pen = QPen(QColor(self._theme.border), 1.0)
        hdr_bg = QColor(self._theme.bg_surface_alt)
        hdr_font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
        cell_font = QFont("Consolas", 9)
        total_font = QFont("Consolas", 9, QFont.Weight.Bold)

        corner = QRect(self.PAD, self.PAD, self.HEADER_W, self.HEADER_H)
        if corner.intersects(clip):
            p.fillRect(corner, hdr_bg)
            p.setPen(border_pen)
            p.drawRect(corner)
            p.setFont(hdr_font)
            p.setPen(QColor(self._theme.text_secondary))
            p.drawText(corner, Qt.AlignmentFlag.AlignCenter, "Site \\ Shot")

        col_start = max(0, (clip.left() - x0) // cw)
        col_end = min(n_shots, (clip.right() - x0) // cw)
        row_start = max(0, (clip.top() - y0) // self.CELL_H)
        row_end = min(n_sites, (clip.bottom() - y0) // self.CELL_H)

        hovered_row = self._hovered[0] if self._hovered is not None else -1
        hovered_col = self._hovered[1] if self._hovered is not None else -1
        max_site_total = max(m.site_totals.values(), default=0.0)

        for c in range(col_start, col_end + 1):
            rect = QRect(x0 + c * cw, self.PAD, cw, self.HEADER_H)
            if not rect.intersects(clip):
                continue
            p.fillRect(rect, hdr_bg)
            p.setPen(border_pen)
            p.drawRect(rect)
            p.setFont(hdr_font)
            if c < n_shots:
                td = m.shots[c]
                p.fillRect(
                    QRect(rect.left() + 1, rect.bottom() - 3, rect.width() - 1, 3),
                    QColor(self._theme.accent),
                )
                p.setPen(QColor(self._theme.accent if c == hovered_col else self._theme.text_primary))
                p.drawText(rect.adjusted(2, 0, -2, -3), Qt.AlignmentFlag.AlignCenter, f"Shot {td}")
            else:
                p.setPen(QColor(self._theme.text_secondary))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Total")

        for r in range(row_start, row_end + 1):
            rect = QRect(self.PAD, y0 + r * self.CELL_H, self.HEADER_W, self.CELL_H)
            if not rect.intersects(clip):
                continue
            p.fillRect(rect, hdr_bg)
            p.setPen(border_pen)
            p.drawRect(rect)
            p.setFont(hdr_font)
            if r < n_sites:
                site = m.sites[r]
                p.setPen(QColor(self._theme.accent if r == hovered_row else self._theme.text_primary))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"Site {site}")
            else:
                p.setPen(QColor(self._theme.text_secondary))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Max")

        for r in range(row_start, min(n_sites, row_end + 1)):
            site = m.sites[r]
            site_tot = m.site_totals.get(site, 0.0)
            cy = y0 + r * self.CELL_H
            for c in range(col_start, col_end + 1):
                rect = QRect(x0 + c * cw, cy, cw, self.CELL_H)
                if not rect.intersects(clip):
                    continue
                if c < n_shots:
                    td = m.shots[c]
                    val = m.times.get((site, td))
                    if val is None:
                        p.fillRect(rect, QColor(self._theme.bg_surface))
                        p.setPen(border_pen)
                        p.drawRect(rect)
                        p.setFont(cell_font)
                        p.setPen(QColor(self._theme.text_muted))
                        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "-")
                    else:
                        if self._per_bin_norm:
                            lo = m.shot_min.get(td, val)
                            hi = m.shot_max.get(td, val)
                        else:
                            lo = m.global_min
                            hi = m.global_max
                        ratio = ((val - lo) / (hi - lo)) if hi > lo else 0.5
                        bg = _heatmap_color(ratio, self._theme, zero_as_empty=False)
                        p.fillRect(rect, bg)
                        p.setPen(border_pen)
                        p.drawRect(rect)
                        p.setFont(cell_font)
                        p.setPen(_contrast_text(bg))
                        if self._show_delta:
                            delta = val - m.shot_min.get(td, val)
                            txt = f"+{delta:.1f}s"
                        else:
                            txt = _fmt_sec(val)
                        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, txt)
                else:
                    p.fillRect(rect, hdr_bg)
                    p.setPen(border_pen)
                    p.drawRect(rect)
                    p.setFont(total_font)
                    is_max_site = max_site_total > 0.0 and abs(site_tot - max_site_total) < 1e-6
                    p.setPen(QColor(self._theme.fail_color if is_max_site else self._theme.text_primary))
                    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, _fmt_sec(site_tot))

        if row_end >= n_sites:
            ty = y0 + n_sites * self.CELL_H
            for c in range(col_start, col_end + 1):
                rect = QRect(x0 + c * cw, ty, cw, self.CELL_H)
                if not rect.intersects(clip):
                    continue
                p.fillRect(rect, hdr_bg)
                p.setPen(border_pen)
                p.drawRect(rect)
                p.setFont(total_font)
                val = m.shot_max.get(m.shots[c], 0.0) if c < n_shots else m.grand_max_sum
                p.setPen(QColor(self._theme.accent if c == n_shots else self._theme.text_primary))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, _fmt_sec(val))

        if self._hovered is not None:
            hr, hc = self._hovered
            if 0 <= hr < n_sites and 0 <= hc < n_shots:
                hrect = QRect(x0 + hc * cw, y0 + hr * self.CELL_H, cw, self.CELL_H)
                p.setPen(QPen(QColor(self._theme.accent), 2.0))
                p.drawRect(hrect.adjusted(1, 1, -1, -1))
        p.end()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        hit = self.cell_at_pos(event.position().toPoint())
        if hit != self._hovered:
            self._hovered = hit
            self.update()
        if hit is not None:
            r, c = hit
            if self._mode == "time" and self._time_matrix is not None:
                m = self._time_matrix
                site = m.sites[r]
                td = m.shots[c]
                val = m.times.get((site, td))
                if val is not None:
                    s_min = m.shot_min.get(td, val)
                    s_avg = m.shot_avg.get(td, val)
                    s_max = m.shot_max.get(td, val)
                    site_tot = m.site_totals.get(site, 0.0)
                    delta = val - s_min
                    self.cellHovered.emit(("time", site, td, val, s_min, s_avg, s_max, site_tot))
                    QToolTip.showText(
                        event.globalPosition().toPoint(),
                        f"Site {site} / Shot {td}: {val:.2f}s (+{delta:.2f}s vs Shot min {s_min:.2f}s)",
                        self,
                    )
                else:
                    self.cellHovered.emit(("time_empty", site, td))
                    QToolTip.showText(
                        event.globalPosition().toPoint(),
                        f"Site {site} / Shot {td}: No Total Test Time data",
                        self,
                    )
            else:
                site = self._matrix.sites[r]
                bin_id = self._bins[c]
                cnt = self._matrix.counts.get((site, bin_id), 0)
                site_tot = self._matrix.site_totals.get(site, 0)
                bin_tot = self._matrix.bin_totals.get(bin_id, 0)
                is_pass = bin_id in self._matrix.pass_bins
                pct = (cnt * 100.0 / site_tot) if site_tot > 0 else 0.0
                self.cellHovered.emit((site, bin_id, cnt, site_tot, bin_tot, is_pass))
                QToolTip.showText(
                    event.globalPosition().toPoint(),
                    f"Site {site} / Bin {bin_id}: {cnt:,} dies ({pct:.1f}% of Site {site})",
                    self,
                )
        else:
            self.cellHovered.emit(None)
            QToolTip.hideText()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hovered is not None:
            self._hovered = None
            self.update()
        self.cellHovered.emit(None)
        super().leaveEvent(event)

    def render_to_pixmap(self) -> QPixmap:
        pix = QPixmap(self.size())
        pix.fill(QColor(self._theme.bg_surface))
        self.render(pix)
        return pix


class PerSiteHeatmapDialog(QDialog):
    """Interactive Site x Bin & Site x Shot Total Test Time Heatmap dialog."""

    def __init__(
        self,
        wm: WaferMap,
        bin_type: BinType = BinType.DATA_BIN,
        *,
        dlog_store: DatalogStore | None = None,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._wm = wm
        self._bin_type = bin_type
        self._dlog_store = dlog_store
        self._theme = theme
        self._matrix = compute_bin_per_site(wm, bin_type)
        self._time_matrix: PerSiteTestTimeMatrix | None = None
        self._time_loading = False
        self._cancel_event = threading.Event()
        self._time_signals = _TimeScanSignals(self)
        self._time_signals.progress.connect(
            self._on_time_progress, Qt.ConnectionType.QueuedConnection
        )
        self._time_signals.finished.connect(
            self._on_time_finished, Qt.ConnectionType.QueuedConnection
        )
        self._time_signals.failed.connect(
            self._on_time_failed, Qt.ConnectionType.QueuedConnection
        )

        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setWindowTitle(f"{self._matrix.label} - Bin Summary per Site (Heatmap)")
        self.setWindowIcon(svg_qicon("bin_per_site", theme=theme, size=20))
        self.resize(1040, 640)
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self.summary_lbl = QLabel(self._bin_summary_text(), self)
        self.summary_lbl.setObjectName("inspectorMeta")
        hdr.addWidget(self.summary_lbl, 1)

        self.legend = _ColorbarLegend(theme=theme, parent=self)
        hdr.addWidget(self.legend)

        self.scale_combo = QComboBox(self)
        self.scale_combo.addItems(["Per-Bin (Column)", "Global"])
        self.display_combo = QComboBox(self)
        self.display_combo.addItems(["Count", "Site %"])
        self.filter_combo = QComboBox(self)
        self.filter_combo.addItems(["All Bins", "Fail Only", "Total Test Time"])
        for cb in (self.scale_combo, self.display_combo, self.filter_combo):
            cb.setFixedHeight(28)
            hdr.addWidget(cb)
        layout.addLayout(hdr)

        self.canvas = _PerSiteHeatmapCanvas(self._matrix, theme=theme)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(False)
        self.scroll.setWidget(self.canvas)
        layout.addWidget(self.scroll, 1)

        self.hover_lbl = QLabel("Hover over any cell to inspect Site / Bin count & ratio", self)
        self.hover_lbl.setObjectName("inspectorMeta")
        layout.addWidget(self.hover_lbl)

        btn_row = QHBoxLayout()
        btn_png = QPushButton("Save .PNG", self)
        btn_copy = QPushButton("Copy Table", self)
        btn_save = QPushButton("Save .TXT", self)
        btn_close = QPushButton("Close", self)
        for btn, icon_name in (
            (btn_png, "save"),
            (btn_copy, "copy"),
            (btn_save, "save"),
            (btn_close, "exit"),
        ):
            btn.setIcon(svg_qicon(icon_name, theme=theme, size=16))
            btn.setIconSize(QSize(16, 16))
        btn_row.addWidget(btn_png)
        btn_row.addWidget(btn_copy)
        btn_row.addWidget(btn_save)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

        self.scale_combo.currentIndexChanged.connect(self._refresh)
        self.display_combo.currentIndexChanged.connect(self._refresh)
        self.filter_combo.currentIndexChanged.connect(self._refresh)
        self.canvas.cellHovered.connect(self._on_cell_hovered)
        btn_png.clicked.connect(self._save_png)
        btn_copy.clicked.connect(self._copy_table)
        btn_save.clicked.connect(self._save_txt)
        btn_close.clicked.connect(self.close)

    def _bin_summary_text(self) -> str:
        return (
            f"Sites: {len(self._matrix.sites):,}  |  Bins: {len(self._matrix.bins)}  |  "
            f"Total: {self._matrix.grand_total:,} dies"
        )

    def _sync_mode_combos(self, is_time: bool) -> None:
        scale_items = ["Per-Shot (Column)", "Global"] if is_time else ["Per-Bin (Column)", "Global"]
        disp_items = ["Time (s)", "Delta (+s)"] if is_time else ["Count", "Site %"]
        if [self.scale_combo.itemText(i) for i in range(self.scale_combo.count())] != scale_items:
            idx = max(0, self.scale_combo.currentIndex())
            self.scale_combo.blockSignals(True)
            self.scale_combo.clear()
            self.scale_combo.addItems(scale_items)
            self.scale_combo.setCurrentIndex(min(idx, len(scale_items) - 1))
            self.scale_combo.blockSignals(False)
        if [self.display_combo.itemText(i) for i in range(self.display_combo.count())] != disp_items:
            idx = max(0, self.display_combo.currentIndex())
            self.display_combo.blockSignals(True)
            self.display_combo.clear()
            self.display_combo.addItems(disp_items)
            self.display_combo.setCurrentIndex(min(idx, len(disp_items) - 1))
            self.display_combo.blockSignals(False)

    def _refresh(self) -> None:
        per_col_norm = self.scale_combo.currentIndex() == 0
        alt_disp = self.display_combo.currentIndex() == 1
        mode_idx = self.filter_combo.currentIndex()

        if mode_idx == 2:
            self._sync_mode_combos(True)
            self.setWindowTitle(f"{self._matrix.label} - Total Test Time per Site (Heatmap)")
            if self._time_matrix is not None:
                m = self._time_matrix
                if m.shots:
                    self.summary_lbl.setText(
                        f"Sites: {len(m.sites):,}  |  Shots: {len(m.shots)}  |  "
                        f"Max Sum: {m.grand_max_sum:,.1f}s  |  "
                        f"Range: {m.global_min:.1f}–{m.global_max:.1f}s"
                    )
                else:
                    self.summary_lbl.setText("Total Test Time: No site datalog timing records found.")
                self.hover_lbl.setText("Hover over any cell to inspect Site / Shot Total Test Time")
                self.canvas.set_time_mode(m, per_shot_norm=per_col_norm, show_delta=alt_disp)
            elif not self._time_loading:
                self._start_time_scan()
            else:
                self.canvas.set_time_mode(
                    None,
                    per_shot_norm=per_col_norm,
                    show_delta=alt_disp,
                    status_msg="Scanning Site datalogs for Total Test Time...",
                )
            return

        self._sync_mode_combos(False)
        self.setWindowTitle(f"{self._matrix.label} - Bin Summary per Site (Heatmap)")
        self.summary_lbl.setText(self._bin_summary_text())
        self.hover_lbl.setText("Hover over any cell to inspect Site / Bin count & ratio")
        fail_only = mode_idx == 1
        bins = (
            [b for b in self._matrix.bins if b not in self._matrix.pass_bins]
            if fail_only
            else list(self._matrix.bins)
        )
        self.canvas.set_options(bins, per_bin_norm=per_col_norm, show_pct=alt_disp)

    def _start_time_scan(self) -> None:
        store = self._dlog_store
        if store is None:
            store = DatalogStore(search_dir=self._wm.source.parent, lot=self._wm.lot)
            self._dlog_store = store

        req_sites = list(self._matrix.sites)
        with store._lock:
            cached = store._test_time_cache
        if cached is not None and (not req_sites or set(req_sites).issubset(set(cached.sites))):
            self._time_matrix = cached
            self._refresh()
            return

        self._time_loading = True
        self._cancel_event.clear()
        total_n = len(req_sites)
        self.summary_lbl.setText(f"Scanning Site datalogs for Total Test Time... (0/{total_n})")
        self.hover_lbl.setText("Scanning Site datalog files...")
        self.canvas.set_time_mode(
            None,
            per_shot_norm=self.scale_combo.currentIndex() == 0,
            show_delta=self.display_combo.currentIndex() == 1,
            status_msg=f"Scanning Site datalogs for Total Test Time... (0/{total_n})",
        )

        def _worker() -> None:
            try:
                matrix = store.scan_total_test_time_wafer(
                    req_sites,
                    progress_cb=lambda d, tot: self._time_signals.progress.emit(d, tot),
                    cancel_check=self._cancel_event.is_set,
                )
                if not self._cancel_event.is_set():
                    self._time_signals.finished.emit(matrix)
            except Exception as exc:
                if not self._cancel_event.is_set():
                    self._time_signals.failed.emit(str(exc))

        threading.Thread(target=_worker, daemon=True, name="vkwmap-time-scan").start()

    def _on_time_progress(self, done: int, total: int) -> None:
        if self._cancel_event.is_set() or not self._time_loading:
            return
        if self.filter_combo.currentIndex() == 2:
            self.summary_lbl.setText(f"Scanning Site datalogs for Total Test Time... ({done}/{total})")
            self.canvas.set_time_mode(
                None,
                per_shot_norm=self.scale_combo.currentIndex() == 0,
                show_delta=self.display_combo.currentIndex() == 1,
                status_msg=f"Scanning Site datalogs for Total Test Time... ({done}/{total})",
            )

    def _on_time_finished(self, matrix: object) -> None:
        self._time_loading = False
        if self._cancel_event.is_set():
            return
        if isinstance(matrix, PerSiteTestTimeMatrix):
            self._time_matrix = matrix
        if self.filter_combo.currentIndex() == 2:
            self._refresh()

    def _on_time_failed(self, msg: str) -> None:
        self._time_loading = False
        if self._cancel_event.is_set():
            return
        if self.filter_combo.currentIndex() == 2:
            self.summary_lbl.setText(f"Total Test Time scan failed: {msg}")
            self.canvas.set_time_mode(
                None,
                per_shot_norm=self.scale_combo.currentIndex() == 0,
                show_delta=self.display_combo.currentIndex() == 1,
                status_msg=f"Total Test Time scan failed: {msg}",
            )

    def _on_cell_hovered(self, payload: object) -> None:
        if payload is None:
            if self.filter_combo.currentIndex() == 2:
                self.hover_lbl.setText("Hover over any cell to inspect Site / Shot Total Test Time")
            else:
                self.hover_lbl.setText("Hover over any cell to inspect Site / Bin count & ratio")
            return
        if isinstance(payload, tuple) and payload and payload[0] == "time":
            _, site, td, val, s_min, s_avg, s_max, site_tot = payload
            delta = val - s_min
            self.hover_lbl.setText(
                f"Site {site}  |  Shot {td}  |  Time: {val:.2f}s (+{delta:.2f}s vs min)  |  "
                f"Shot Min/Avg/Max: {s_min:.1f}/{s_avg:.1f}/{s_max:.1f}s  |  Site Total: {site_tot:,.1f}s"
            )
            return
        if isinstance(payload, tuple) and payload and payload[0] == "time_empty":
            _, site, td = payload
            self.hover_lbl.setText(f"Site {site}  |  Shot {td}  |  No Total Test Time data")
            return
        site, bin_id, cnt, site_tot, bin_tot, is_pass = payload
        status = "PASS" if is_pass else "FAIL"
        pct = (cnt * 100.0 / site_tot) if site_tot > 0 else 0.0
        self.hover_lbl.setText(
            f"Site {site}  |  Bin {bin_id} ({status})  |  Count: {cnt:,}  |  "
            f"Site %: {pct:.2f}% ({cnt:,}/{site_tot:,})  |  Bin Total: {bin_tot:,}"
        )

    def _table_text(self) -> str:
        if self.filter_combo.currentIndex() == 2 and self._time_matrix is not None:
            return render_test_time_per_site(self._time_matrix)
        return render_bin_per_site(self._wm, self._bin_type)

    def _copy_table(self) -> None:
        QApplication.clipboard().setText(self._table_text())

    def _save_png(self) -> None:
        default_name = (
            "TotalTestTimePerSite_Heatmap.png"
            if self.filter_combo.currentIndex() == 2
            else "BinSummaryPerSite_Heatmap.png"
        )
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Per-Site Heatmap Image",
            default_name,
            "PNG Files (*.png);;All Files (*.*)",
        )
        if path:
            self.canvas.render_to_pixmap().save(path, "PNG")

    def _save_txt(self) -> None:
        is_time = self.filter_combo.currentIndex() == 2 and self._time_matrix is not None
        default_name = "TotalTestTimePerSite.TXT" if is_time else "BinSummaryPerSite.TXT"
        title = "Save Total Test Time per Site" if is_time else "Save Bin Summary per Site"
        path, _ = QFileDialog.getSaveFileName(
            self,
            title,
            default_name,
            "Text Files (*.txt);;All Files (*.*)",
        )
        if path:
            Path(path).write_bytes(self._table_text().encode("utf-8"))

    def reject(self) -> None:
        self._cancel_event.set()
        super().reject()

    def closeEvent(self, event) -> None:
        self._cancel_event.set()
        super().closeEvent(event)
