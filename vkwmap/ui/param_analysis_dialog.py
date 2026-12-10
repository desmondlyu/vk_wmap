"""Parameter extraction confirmation dialog and multi-chart wafer parameter studio."""

from __future__ import annotations

import csv
import math
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ..core.binspec import parse_bin_spec
from ..core.model import Die, WaferMap
from ..datalog.parametric import (
    DEFAULT_AGGREGATE_KEYS_TEXT,
    DieParamValue,
    ParamAggregation,
    ParamDieScope,
    ParamExtractionSpec,
    ParamMatchMode,
    ParsedParamField,
    WaferParamScanResult,
    infer_param_spec_from_line,
    parse_numeric_fields,
    suggest_default_field_index,
)
from ..ui_common.theme import DARK_THEME, ThemeTokens
from .qt_theme import build_qt_stylesheet, svg_qicon
from .report_charts import _fmt_tick, _nice_ceil

_HEATMAP_STOPS: tuple[tuple[float, str], ...] = (
    (0.0, "#2563EB"),
    (0.25, "#06B6D4"),
    (0.50, "#22C55E"),
    (0.75, "#EAB308"),
    (1.0, "#EF4444"),
)


def _param_colormap(ratio: float) -> QColor:
    t = max(0.0, min(1.0, ratio))
    for i in range(len(_HEATMAP_STOPS) - 1):
        t0, hex0 = _HEATMAP_STOPS[i]
        t1, hex1 = _HEATMAP_STOPS[i + 1]
        if t <= t1:
            span = max(1e-9, t1 - t0)
            u = (t - t0) / span
            c0, c1 = QColor(hex0), QColor(hex1)
            return QColor(
                round(c0.red() + (c1.red() - c0.red()) * u),
                round(c0.green() + (c1.green() - c0.green()) * u),
                round(c0.blue() + (c1.blue() - c0.blue()) * u),
            )
    return QColor(_HEATMAP_STOPS[-1][1])


def _fmt_num(val: float) -> str:
    av = abs(val)
    if av == 0.0:
        return "0"
    if av >= 1000.0 or av < 0.01:
        return f"{val:.4g}"
    if float(val).is_integer():
        return f"{int(val):,}"
    return f"{val:.3f}"


class ParamExtractConfirmDialog(QDialog):
    """Compact rule confirmation card built from a clicked datalog line."""

    def __init__(
        self,
        line_text: str,
        enclosing_header: str,
        *,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._line_text = line_text
        self._enclosing_header = enclosing_header
        self._theme = theme
        self._fields: list[ParsedParamField] = parse_numeric_fields(line_text)
        self._selected_idx = suggest_default_field_index(self._fields)
        self.spec: ParamExtractionSpec | None = None

        self.setWindowTitle("Extract Parameter Rule — VK_WMap")
        self.setModal(True)
        self.setMinimumWidth(620)
        self.setWindowIcon(svg_qicon("keyword", theme=theme, size=20))
        self.setStyleSheet(build_qt_stylesheet(theme))

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        card = QFrame(self)
        card.setObjectName("Card")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(12, 10, 12, 10)
        c_lay.setSpacing(8)

        lbl_sample = QLabel("Source Line:", card)
        lbl_sample.setStyleSheet(
            f"font-size: 8.5pt; font-weight: 700; color: {theme.text_secondary}; border: none;"
        )
        c_lay.addWidget(lbl_sample)

        self.sample_lbl = QLabel(line_text.strip(), card)
        self.sample_lbl.setWordWrap(True)
        self.sample_lbl.setStyleSheet(
            f"font-family: Consolas, monospace; font-size: 9pt; color: {theme.text_primary}; "
            f"background: {theme.bg_surface_alt}; padding: 6px; border-radius: 4px; border: none;"
        )
        c_lay.addWidget(self.sample_lbl)

        self.chk_header = QCheckBox(
            f"Restrict to Test Header: {enclosing_header or '(None detected)'}", card
        )
        self.chk_header.setChecked(bool(enclosing_header))
        self.chk_header.setEnabled(bool(enclosing_header))
        c_lay.addWidget(self.chk_header)

        # Numeric field chips
        lbl_fields = QLabel("1. Select Numeric Field:", card)
        lbl_fields.setStyleSheet(
            f"font-size: 8.5pt; font-weight: 700; color: {theme.text_secondary}; border: none;"
        )
        c_lay.addWidget(lbl_fields)

        chips_row = QHBoxLayout()
        chips_row.setSpacing(6)
        self._field_group = QButtonGroup(self)
        self._field_group.setExclusive(True)
        self.field_buttons: list[QPushButton] = []
        if self._fields:
            for fld in self._fields:
                unit_txt = f" {fld.unit}" if fld.unit else ""
                btn = QPushButton(f"{fld.key} = {fld.raw_value}{unit_txt}", card)
                btn.setCheckable(True)
                btn.setProperty("segment", "true")
                btn.setFixedHeight(28)
                self._field_group.addButton(btn, fld.field_index)
                self.field_buttons.append(btn)
                chips_row.addWidget(btn)
                btn.clicked.connect(
                    lambda _chk=False, idx=fld.field_index: self._on_field_selected(idx)
                )
            if 0 <= self._selected_idx < len(self.field_buttons):
                self.field_buttons[self._selected_idx].setChecked(True)
        else:
            no_fld = QLabel("No numeric Key=Value fields detected on this line.", card)
            no_fld.setStyleSheet(f"color: {theme.fail_color}; border: none;")
            chips_row.addWidget(no_fld)
        chips_row.addStretch(1)
        c_lay.addLayout(chips_row)

        # Match mode & aggregation
        lbl_mode = QLabel("2. Match Mode & Per-Die Aggregation:", card)
        lbl_mode.setStyleSheet(
            f"font-size: 8.5pt; font-weight: 700; color: {theme.text_secondary}; border: none;"
        )
        c_lay.addWidget(lbl_mode)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(8)
        self.btn_exact = QPushButton("Exact Line Only", card)
        self.btn_agg = QPushButton("Aggregate Repeated Lines", card)
        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        for b in (self.btn_exact, self.btn_agg):
            b.setCheckable(True)
            b.setProperty("segment", "true")
            b.setFixedHeight(28)
            self._mode_group.addButton(b)
            mode_row.addWidget(b)
            b.clicked.connect(self._refresh_preview)
        self.btn_exact.setChecked(True)

        self.agg_combo = QComboBox(card)
        self.agg_combo.addItem("Max", "max")
        self.agg_combo.addItem("Min", "min")
        self.agg_combo.addItem("Avg", "avg")
        self.agg_combo.addItem("First", "first")
        self.agg_combo.currentIndexChanged.connect(self._refresh_preview)
        mode_row.addWidget(QLabel("Agg:", card))
        mode_row.addWidget(self.agg_combo)
        mode_row.addStretch(1)
        c_lay.addLayout(mode_row)

        keys_row = QHBoxLayout()
        keys_row.setSpacing(6)
        self.lbl_agg_keys = QLabel("Wildcard Keys:", card)
        self.lbl_agg_keys.setStyleSheet(
            f"font-size: 8.5pt; color: {theme.text_secondary}; border: none; background: transparent;"
        )
        self.agg_keys_edit = QLineEdit(DEFAULT_AGGREGATE_KEYS_TEXT, card)
        self.agg_keys_edit.setPlaceholderText("e.g. Row, Block, Start addr, DATA")
        self.agg_keys_edit.setToolTip(
            "Comma, slash, or semicolon separated keys (supports multi-word names like 'Start addr') whose following numeric / hex values are replaced with '*' in Aggregate mode."
        )
        self.agg_keys_edit.textChanged.connect(self._refresh_preview)
        self.btn_reset_keys = QPushButton("Reset", card)
        self.btn_reset_keys.setFixedHeight(26)
        self.btn_reset_keys.setToolTip("Restore default wildcard keys")
        self.btn_reset_keys.clicked.connect(
            lambda: self.agg_keys_edit.setText(DEFAULT_AGGREGATE_KEYS_TEXT)
        )
        keys_row.addWidget(self.lbl_agg_keys)
        keys_row.addWidget(self.agg_keys_edit, 1)
        keys_row.addWidget(self.btn_reset_keys)
        c_lay.addLayout(keys_row)

        # Options & Scope
        opt_row = QHBoxLayout()
        opt_row.setSpacing(10)
        self.chk_ignore_pf = QCheckBox("Ignore Pass / Fail prefix", card)
        self.chk_ignore_pf.setChecked(True)
        self.chk_ignore_pf.toggled.connect(self._refresh_preview)
        opt_row.addWidget(self.chk_ignore_pf)

        opt_row.addWidget(QLabel("Scope:", card))
        self.scope_combo = QComboBox(card)
        self.scope_combo.addItem("All Visible Dies", "all")
        self.scope_combo.addItem("Pass Dies Only", "pass_only")
        self.scope_combo.addItem("Fail Dies Only", "fail_only")
        opt_row.addWidget(self.scope_combo)

        opt_row.addWidget(QLabel("Bin:", card))
        self.bin_edit = QLineEdit(card)
        self.bin_edit.setPlaceholderText("All")
        self.bin_edit.setFixedWidth(78)
        opt_row.addWidget(self.bin_edit)

        opt_row.addWidget(QLabel("Site:", card))
        self.site_edit = QLineEdit(card)
        self.site_edit.setPlaceholderText("All")
        self.site_edit.setFixedWidth(78)
        opt_row.addWidget(self.site_edit)
        opt_row.addStretch(1)
        c_lay.addLayout(opt_row)

        self.chk_header.toggled.connect(self._refresh_preview)

        self.preview_lbl = QLabel("", card)
        self.preview_lbl.setWordWrap(True)
        self.preview_lbl.setStyleSheet(
            f"font-family: Consolas, monospace; font-size: 8.5pt; color: {theme.accent}; "
            f"background: {theme.bg_surface_alt}; padding: 6px; border-radius: 4px; border: none;"
        )
        c_lay.addWidget(self.preview_lbl)
        root.addWidget(card)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.btn_cancel = QPushButton("Cancel", self)
        self.btn_cancel.setIcon(svg_qicon("exit", theme=theme))
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_scan = QPushButton("Scan Wafer", self)
        self.btn_scan.setProperty("accent", "true")
        self.btn_scan.setIcon(svg_qicon("search_fa", color=theme.accent, theme=theme))
        self.btn_scan.setDefault(True)
        self.btn_scan.setEnabled(bool(self._fields))
        self.btn_scan.clicked.connect(self._on_accept)
        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_scan)
        root.addLayout(btn_row)

        self._refresh_preview()

    def _on_field_selected(self, idx: int) -> None:
        self._selected_idx = idx
        self._refresh_preview()

    def _build_spec_preview(
        self,
        *,
        bins: frozenset[int] | None = None,
        sites: frozenset[int] | None = None,
    ) -> ParamExtractionSpec | None:
        if not (0 <= self._selected_idx < len(self._fields)):
            return None
        fld = self._fields[self._selected_idx]
        mode: ParamMatchMode = "aggregate" if self.btn_agg.isChecked() else "exact_line"
        agg_raw = self.agg_combo.currentData() or "max"
        agg: ParamAggregation = str(agg_raw)  # type: ignore[assignment]
        scope_raw = self.scope_combo.currentData() or "all"
        scope: ParamDieScope = str(scope_raw)  # type: ignore[assignment]
        hdr_filter = self._enclosing_header if self.chk_header.isChecked() else ""
        return infer_param_spec_from_line(
            self._line_text,
            self._enclosing_header,
            fld,
            match_mode=mode,
            ignore_pass_fail=self.chk_ignore_pf.isChecked(),
            aggregation=agg,
            header_filter=hdr_filter,
            die_scope=scope,
            bins=bins,
            sites=sites,
            aggregate_keys=self.agg_keys_edit.text(),
        )

    def _refresh_preview(self) -> None:
        is_agg = self.btn_agg.isChecked()
        self.lbl_agg_keys.setEnabled(is_agg)
        self.agg_keys_edit.setEnabled(is_agg)
        self.btn_reset_keys.setEnabled(is_agg)

        spec = self._build_spec_preview()
        if spec is None:
            self.preview_lbl.setText("Rule Preview: (No numeric field selected)")
            return
        hdr_txt = spec.header_filter or "*"
        self.preview_lbl.setText(
            f"Rule: {spec.name}\nHeader: {hdr_txt}  |  Pattern: {spec.line_signature}"
        )

    def _on_accept(self) -> None:
        try:
            b_raw = self.bin_edit.text().strip()
            s_raw = self.site_edit.text().strip()
            b_set = parse_bin_spec(b_raw) if b_raw else None
            s_set = parse_bin_spec(s_raw) if s_raw else None
        except ValueError as exc:
            QMessageBox.warning(
                self, "Extract Parameter", f"Invalid Bin / Site filter:\n{exc}"
            )
            return
        spec = self._build_spec_preview(bins=b_set, sites=s_set)
        if spec is None:
            return
        self.spec = spec
        self.accept()


class _ParamWaferHeatmapCanvas(QWidget):
    """Continuous-colormap wafer spatial heatmap with colorbar and LSL/USL OOS rings."""

    dieDoubleClicked = Signal(object)

    MARGIN_L = 16
    MARGIN_T = 16
    MARGIN_B = 16
    CBAR_ZONE = 86

    def __init__(self, *, theme: ThemeTokens = DARK_THEME, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._wm: WaferMap | None = None
        self._die_vals: dict[tuple[int, int], DieParamValue] = {}
        self._cmin = 0.0
        self._cmax = 1.0
        self._lsl: float | None = None
        self._usl: float | None = None
        self._unit = ""
        self._cell_rects: list[tuple[QRectF, Die, DieParamValue | None]] = []
        self._hovered_coord: tuple[int, int] | None = None
        self.setMinimumSize(400, 380)
        self.setMouseTracking(True)

    def set_data(
        self,
        wm: WaferMap,
        values: Iterable[DieParamValue],
        *,
        cmin: float,
        cmax: float,
        lsl: float | None,
        usl: float | None,
        unit: str,
    ) -> None:
        self._wm = wm
        self._die_vals = {(dv.die.x, dv.die.y): dv for dv in values}
        self._cmin = cmin
        self._cmax = cmax if cmax > cmin else cmin + 1.0
        self._lsl = lsl
        self._usl = usl
        self._unit = unit
        self.update()

    def _compute_cells(self) -> list[tuple[QRectF, Die, DieParamValue | None]]:
        if self._wm is None:
            return []
        dies = self._wm.visible_dies(require_bin=True)
        if not dies:
            return []
        xs = [d.x for d in dies]
        ys = [d.y for d in dies]
        xmin, xmax = min(xs), max(xs)
        ymin, ymax = min(ys), max(ys)
        cols = max(1, xmax - xmin + 1)
        rows = max(1, ymax - ymin + 1)
        avail_w = max(40.0, float(self.width() - self.MARGIN_L - self.CBAR_ZONE))
        avail_h = max(40.0, float(self.height() - self.MARGIN_T - self.MARGIN_B))
        cell = max(3.0, min(avail_w / cols, avail_h / rows))
        ox = self.MARGIN_L + (avail_w - cell * cols) * 0.5
        oy = self.MARGIN_T + (avail_h - cell * rows) * 0.5
        gap = 0.8 if cell >= 6.0 else 0.0
        out: list[tuple[QRectF, Die, DieParamValue | None]] = []
        for d in dies:
            rx = ox + (d.x - xmin) * cell
            ry = oy + (d.y - ymin) * cell
            rect = QRectF(rx + gap * 0.5, ry + gap * 0.5, max(2.0, cell - gap), max(2.0, cell - gap))
            out.append((rect, d, self._die_vals.get((d.x, d.y))))
        return out

    def _hit_at(self, pos: QPoint) -> tuple[Die, DieParamValue | None] | None:
        for rect, die, dv in self._cell_rects:
            if rect.contains(pos.x(), pos.y()):
                return die, dv
        return None

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.fillRect(event.rect(), QColor(self._theme.bg_surface))

        self._cell_rects = self._compute_cells()
        if not self._cell_rects:
            p.setPen(QColor(self._theme.text_muted))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No wafer data.")
            p.end()
            return

        span = max(1e-12, self._cmax - self._cmin)
        unmatched_col = QColor(self._theme.bg_surface_alt)
        unmatched_border = QColor(self._theme.border)
        oos_pen = QPen(QColor("#FF2E63"), 1.6)
        hov_pen = QPen(QColor(self._theme.accent), 2.0)

        for rect, die, dv in self._cell_rects:
            if dv is None:
                p.fillRect(rect, unmatched_col)
                if rect.width() >= 5.0:
                    p.setPen(unmatched_border)
                    p.drawRect(rect)
            else:
                ratio = (dv.value - self._cmin) / span
                p.fillRect(rect, _param_colormap(ratio))
                is_oos = (self._lsl is not None and dv.value < self._lsl) or (
                    self._usl is not None and dv.value > self._usl
                )
                if is_oos:
                    p.setPen(oos_pen)
                    p.drawRect(rect)
            if self._hovered_coord == (die.x, die.y):
                p.setPen(hov_pen)
                p.drawRect(rect)

        # Right continuous colorbar
        bar_x = float(self.width() - self.CBAR_ZONE + 12)
        bar_y = float(self.MARGIN_T + 14)
        bar_w = 14.0
        bar_h = max(60.0, float(self.height() - self.MARGIN_T - self.MARGIN_B - 28))
        grad = QLinearGradient(bar_x, bar_y + bar_h, bar_x, bar_y)
        for stop, hx in _HEATMAP_STOPS:
            grad.setColorAt(stop, QColor(hx))
        p.fillRect(QRectF(bar_x, bar_y, bar_w, bar_h), grad)
        p.setPen(QColor(self._theme.border))
        p.drawRect(QRectF(bar_x, bar_y, bar_w, bar_h))

        p.setFont(QFont("Consolas", 8))
        p.setPen(QColor(self._theme.text_secondary))
        mid = 0.5 * (self._cmin + self._cmax)
        for txt, yy in (
            (_fmt_num(self._cmax), bar_y),
            (_fmt_num(mid), bar_y + bar_h * 0.5),
            (_fmt_num(self._cmin), bar_y + bar_h),
        ):
            p.drawText(
                QRectF(bar_x + bar_w + 4.0, yy - 9.0, self.CBAR_ZONE - bar_w - 18.0, 18.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                txt,
            )
        p.end()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        hit = self._hit_at(event.position().toPoint())
        coord = (hit[0].x, hit[0].y) if hit is not None else None
        if coord != self._hovered_coord:
            self._hovered_coord = coord
            self.update()
        if hit is not None:
            die, dv = hit
            val_txt = (
                f"{_fmt_num(dv.value)} {self._unit}".strip()
                if dv is not None
                else "N/A"
            )
            QToolTip.showText(
                event.globalPosition().toPoint(),
                f"X:{die.x}, Y:{die.y} | Bin:{die.bin} | Site:{die.site}\nValue: {val_txt}",
                self,
            )
        else:
            QToolTip.hideText()
        super().mouseMoveEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        hit = self._hit_at(event.position().toPoint())
        if hit is not None:
            self.dieDoubleClicked.emit(hit[0])
        super().mouseDoubleClickEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hovered_coord is not None:
            self._hovered_coord = None
            self.update()
        super().leaveEvent(event)


class _ParamHistogramCanvas(QWidget):
    """Numeric value distribution histogram with Mean and LSL/USL markers."""

    ML = 56
    MT = 22
    MR = 16
    MB = 36

    def __init__(self, *, theme: ThemeTokens = DARK_THEME, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._values: list[float] = []
        self._mean: float | None = None
        self._lsl: float | None = None
        self._usl: float | None = None
        self._bins: list[tuple[float, float, int]] = []
        self.setMinimumSize(360, 170)
        self.setMouseTracking(True)

    def set_data(
        self,
        values: list[float],
        *,
        mean: float | None,
        lsl: float | None,
        usl: float | None,
    ) -> None:
        self._values = values
        self._mean = mean
        self._lsl = lsl
        self._usl = usl
        self._bins = self._build_bins(values)
        self.update()

    def _build_bins(self, values: list[float]) -> list[tuple[float, float, int]]:
        if not values:
            return []
        lo, hi = min(values), max(values)
        if hi <= lo:
            return [(lo - 0.5, hi + 0.5, len(values))]
        nbins = max(8, min(24, round(math.sqrt(len(values)))))
        step = (hi - lo) / nbins
        counts = [0] * nbins
        for v in values:
            idx = min(nbins - 1, max(0, int((v - lo) / step)))
            counts[idx] += 1
        return [(lo + i * step, lo + (i + 1) * step, counts[i]) for i in range(nbins)]

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(event.rect(), QColor(self._theme.bg_surface))

        if not self._bins:
            p.setPen(QColor(self._theme.text_muted))
            p.setFont(QFont("Segoe UI", 9))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No numeric samples.")
            p.end()
            return

        pw = max(1, self.width() - self.ML - self.MR)
        ph = max(1, self.height() - self.MT - self.MB)
        base_y = self.MT + ph
        max_cnt = max(c for _a, _b, c in self._bins)
        y_ceil = max(1, _nice_ceil(max_cnt))

        p.setFont(QFont("Consolas", 8))
        g_pen = QPen(QColor(self._theme.border))
        g_pen.setStyle(Qt.PenStyle.DashLine)
        for s_idx in range(4):
            val = round(y_ceil * s_idx / 3)
            yy = base_y - ph * (s_idx / 3)
            p.setPen(g_pen)
            p.drawLine(self.ML, round(yy), self.ML + pw, round(yy))
            p.setPen(QColor(self._theme.text_secondary))
            p.drawText(
                QRectF(2.0, yy - 9.0, self.ML - 8.0, 18.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                _fmt_tick(val),
            )

        p.setPen(QPen(QColor(self._theme.border), 1.2))
        p.drawLine(self.ML, self.MT, self.ML, base_y)
        p.drawLine(self.ML, base_y, self.ML + pw, base_y)

        lo_all = self._bins[0][0]
        hi_all = self._bins[-1][1]
        span = max(1e-12, hi_all - lo_all)
        bar_step = pw / len(self._bins)
        fill_col = QColor(self._theme.accent)

        for idx, (b0, b1, cnt) in enumerate(self._bins):
            if cnt <= 0:
                continue
            bh = max(2.0, ph * (cnt / y_ceil))
            bx = self.ML + idx * bar_step + 1.0
            bw = max(2.0, bar_step - 2.0)
            p.fillRect(QRectF(bx, base_y - bh, bw, bh), fill_col)

        # Mean / LSL / USL vertical lines
        def _draw_vmarker(val: float, color: str, label: str, dashed: bool) -> None:
            if val < lo_all - span * 0.2 or val > hi_all + span * 0.2:
                return
            frac = max(0.0, min(1.0, (val - lo_all) / span))
            xx = self.ML + frac * pw
            pen = QPen(QColor(color), 1.6)
            if dashed:
                pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawLine(round(xx), self.MT, round(xx), base_y)
            p.drawText(
                QRectF(xx - 26.0, 2.0, 52.0, 16.0),
                Qt.AlignmentFlag.AlignCenter,
                label,
            )

        if self._mean is not None:
            _draw_vmarker(self._mean, self._theme.warn_color, "Mean", True)
        if self._lsl is not None:
            _draw_vmarker(self._lsl, self._theme.fail_color, "LSL", False)
        if self._usl is not None:
            _draw_vmarker(self._usl, self._theme.fail_color, "USL", False)

        # X axis min / mid / max labels
        p.setPen(QColor(self._theme.text_secondary))
        for txt, xx, align in (
            (_fmt_num(lo_all), float(self.ML), Qt.AlignmentFlag.AlignLeft),
            (_fmt_num(0.5 * (lo_all + hi_all)), self.ML + pw * 0.5 - 40.0, Qt.AlignmentFlag.AlignCenter),
            (_fmt_num(hi_all), self.ML + pw - 80.0, Qt.AlignmentFlag.AlignRight),
        ):
            p.drawText(
                QRectF(xx, base_y + 4.0, 80.0, 18.0),
                align | Qt.AlignmentFlag.AlignVCenter,
                txt,
            )
        p.end()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self._bins:
            return
        pw = max(1.0, float(self.width() - self.ML - self.MR))
        px = event.position().x() - self.ML
        if 0.0 <= px <= pw:
            idx = min(len(self._bins) - 1, max(0, int(px / (pw / len(self._bins)))))
            b0, b1, cnt = self._bins[idx]
            QToolTip.showText(
                event.globalPosition().toPoint(),
                f"[{_fmt_num(b0)}, {_fmt_num(b1)}]: {cnt:,} dies",
                self,
            )
        else:
            QToolTip.hideText()
        super().mouseMoveEvent(event)


class _ParamPerSiteCanvas(QWidget):
    """Per-Site Min-Max range + Mean dot comparison chart (detects site/probe skew)."""

    ML = 58
    MT = 22
    MR = 16
    MB = 30

    def __init__(self, *, theme: ThemeTokens = DARK_THEME, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._site_stats: list[tuple[int, int, float, float, float]] = []
        self._global_mean: float | None = None
        self.setMinimumSize(360, 160)
        self.setMouseTracking(True)

    def set_data(
        self, values: list[DieParamValue], global_mean: float | None
    ) -> None:
        by_site: dict[int, list[float]] = defaultdict(list)
        for dv in values:
            by_site[dv.die.site].append(dv.value)
        stats: list[tuple[int, int, float, float, float]] = []
        for s in sorted(by_site):
            arr = by_site[s]
            stats.append((s, len(arr), min(arr), sum(arr) / len(arr), max(arr)))
        self._site_stats = stats
        self._global_mean = global_mean
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(event.rect(), QColor(self._theme.bg_surface))

        if not self._site_stats:
            p.setPen(QColor(self._theme.text_muted))
            p.setFont(QFont("Segoe UI", 9))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No site data.")
            p.end()
            return

        pw = max(1, self.width() - self.ML - self.MR)
        ph = max(1, self.height() - self.MT - self.MB)
        base_y = self.MT + ph
        ymin = min(s[2] for s in self._site_stats)
        ymax = max(s[4] for s in self._site_stats)
        if ymax <= ymin:
            ymin -= 0.5
            ymax += 0.5
        span = ymax - ymin

        p.setFont(QFont("Consolas", 8))
        g_pen = QPen(QColor(self._theme.border))
        g_pen.setStyle(Qt.PenStyle.DashLine)
        for s_idx in range(3):
            frac = s_idx / 2
            val = ymin + span * frac
            yy = base_y - ph * frac
            p.setPen(g_pen)
            p.drawLine(self.ML, round(yy), self.ML + pw, round(yy))
            p.setPen(QColor(self._theme.text_secondary))
            p.drawText(
                QRectF(2.0, yy - 9.0, self.ML - 8.0, 18.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                _fmt_num(val),
            )

        p.setPen(QPen(QColor(self._theme.border), 1.2))
        p.drawLine(self.ML, self.MT, self.ML, base_y)
        p.drawLine(self.ML, base_y, self.ML + pw, base_y)

        if self._global_mean is not None:
            gy = base_y - ph * ((self._global_mean - ymin) / span)
            m_pen = QPen(QColor(self._theme.warn_color), 1.4)
            m_pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(m_pen)
            p.drawLine(self.ML, round(gy), self.ML + pw, round(gy))

        n = len(self._site_stats)
        step = pw / n
        w_pen = QPen(QColor(self._theme.text_secondary), 1.6)
        dot_col = QColor(self._theme.accent)
        label_stride = max(1, math.ceil(n / 16))
        for idx, (site, _cnt, vlo, vmean, vmax) in enumerate(self._site_stats):
            cx = self.ML + step * (idx + 0.5)
            y_lo = base_y - ph * ((vlo - ymin) / span)
            y_hi = base_y - ph * ((vmax - ymin) / span)
            y_mean = base_y - ph * ((vmean - ymin) / span)
            p.setPen(w_pen)
            p.drawLine(round(cx), round(y_hi), round(cx), round(y_lo))
            p.drawLine(round(cx - 4), round(y_hi), round(cx + 4), round(y_hi))
            p.drawLine(round(cx - 4), round(y_lo), round(cx + 4), round(y_lo))
            p.setBrush(dot_col)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QRectF(cx - 3.5, y_mean - 3.5, 7.0, 7.0))
            if idx % label_stride == 0:
                p.setPen(QColor(self._theme.text_secondary))
                p.drawText(
                    QRectF(cx - 18.0, base_y + 4.0, 36.0, 18.0),
                    Qt.AlignmentFlag.AlignCenter,
                    f"S{site}",
                )
        p.end()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self._site_stats:
            return
        pw = max(1.0, float(self.width() - self.ML - self.MR))
        px = event.position().x() - self.ML
        if 0.0 <= px <= pw:
            idx = min(
                len(self._site_stats) - 1,
                max(0, int(px / (pw / len(self._site_stats)))),
            )
            site, cnt, vlo, vmean, vmax = self._site_stats[idx]
            QToolTip.showText(
                event.globalPosition().toPoint(),
                f"Site {site} ({cnt:,} dies)\nMin: {_fmt_num(vlo)} | Mean: {_fmt_num(vmean)} | Max: {_fmt_num(vmax)}",
                self,
            )
        else:
            QToolTip.hideText()
        super().mouseMoveEvent(event)


class ParamAnalysisDialog(QDialog):
    """Independent studio showing Wafer Heatmap, Histogram, and Per-Site Skew."""

    pushToWaferMap = Signal(object, str)
    dieActivated = Signal(object)

    def __init__(
        self,
        wm: WaferMap,
        result: WaferParamScanResult,
        *,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._wm = wm
        self._result = result
        self._theme = theme

        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(
            f"Parametric Analysis — {result.spec.name} ({len(result.values):,} dies)"
        )
        self.setWindowIcon(svg_qicon("bin_report", theme=theme, size=20))
        self.resize(1180, 740)
        self.setStyleSheet(build_qt_stylesheet(theme))

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # Stats summary bar
        self.stats_lbl = QLabel("", self)
        self.stats_lbl.setObjectName("inspectorMeta")
        self.stats_lbl.setStyleSheet(f"font-size: 9pt; color: {theme.accent};")
        root.addWidget(self.stats_lbl)

        # Spec & scale control row
        ctrl = QHBoxLayout()
        ctrl.setSpacing(8)
        ctrl.addWidget(QLabel("Color Scale:", self))
        self.scale_combo = QComboBox(self)
        self.scale_combo.addItem("Auto P1–P99 (Outlier Safe)", "p1_p99")
        self.scale_combo.addItem("Full Min–Max", "minmax")
        self.scale_combo.currentIndexChanged.connect(self._refresh_charts)
        ctrl.addWidget(self.scale_combo)

        ctrl.addWidget(QLabel("LSL:", self))
        self.lsl_edit = QLineEdit(self)
        self.lsl_edit.setPlaceholderText("None")
        self.lsl_edit.setFixedWidth(90)
        self.lsl_edit.textChanged.connect(self._refresh_charts)
        ctrl.addWidget(self.lsl_edit)

        ctrl.addWidget(QLabel("USL:", self))
        self.usl_edit = QLineEdit(self)
        self.usl_edit.setPlaceholderText("None")
        self.usl_edit.setFixedWidth(90)
        self.usl_edit.textChanged.connect(self._refresh_charts)
        ctrl.addWidget(self.usl_edit)

        self.oos_lbl = QLabel("OOS: --", self)
        self.oos_lbl.setStyleSheet(
            f"font-size: 8.5pt; font-weight: 700; color: {theme.text_secondary};"
        )
        ctrl.addWidget(self.oos_lbl)
        ctrl.addStretch(1)
        root.addLayout(ctrl)

        # Charts splitter: Left = Wafer Heatmap, Right = Histogram / Per-Site Skew
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.heatmap_frame = QFrame(self.main_splitter)
        self.heatmap_frame.setObjectName("Card")
        hm_lay = QVBoxLayout(self.heatmap_frame)
        hm_lay.setContentsMargins(8, 8, 8, 8)
        hm_title = QLabel("Wafer Parametric Heatmap (double-click die to view log)", self.heatmap_frame)
        hm_title.setStyleSheet(
            f"font-size: 9pt; font-weight: 700; color: {theme.text_primary}; border: none;"
        )
        hm_lay.addWidget(hm_title)
        self.heatmap_canvas = _ParamWaferHeatmapCanvas(theme=theme, parent=self.heatmap_frame)
        self.heatmap_canvas.dieDoubleClicked.connect(self.dieActivated)
        hm_lay.addWidget(self.heatmap_canvas, 1)

        self.right_splitter = QSplitter(Qt.Orientation.Vertical, self.main_splitter)

        self.hist_frame = QFrame(self.right_splitter)
        self.hist_frame.setObjectName("Card")
        h_lay = QVBoxLayout(self.hist_frame)
        h_lay.setContentsMargins(8, 8, 8, 8)
        h_title = QLabel("Distribution Histogram", self.hist_frame)
        h_title.setStyleSheet(
            f"font-size: 9pt; font-weight: 700; color: {theme.text_primary}; border: none;"
        )
        h_lay.addWidget(h_title)
        self.hist_canvas = _ParamHistogramCanvas(theme=theme, parent=self.hist_frame)
        h_lay.addWidget(self.hist_canvas, 1)

        self.site_frame = QFrame(self.right_splitter)
        self.site_frame.setObjectName("Card")
        s_lay = QVBoxLayout(self.site_frame)
        s_lay.setContentsMargins(8, 8, 8, 8)
        s_title = QLabel("Per-Site Range & Mean (Probe/Site Skew)", self.site_frame)
        s_title.setStyleSheet(
            f"font-size: 9pt; font-weight: 700; color: {theme.text_primary}; border: none;"
        )
        s_lay.addWidget(s_title)
        self.site_canvas = _ParamPerSiteCanvas(theme=theme, parent=self.site_frame)
        s_lay.addWidget(self.site_canvas, 1)

        self.right_splitter.setSizes([280, 260])
        self.main_splitter.setSizes([580, 560])
        root.addWidget(self.main_splitter, 1)

        btn_row = QHBoxLayout()
        self.btn_push_map = QPushButton("Push to Wafer Map", self)
        self.btn_push_map.setProperty("accent", "true")
        self.btn_push_map.setIcon(svg_qicon("keyword", color=theme.accent, theme=theme, size=16))
        self.btn_csv = QPushButton("Export .CSV", self)
        self.btn_csv.setIcon(svg_qicon("export_csv", theme=theme, size=16))
        self.btn_png = QPushButton("Save Chart .PNG", self)
        self.btn_png.setIcon(svg_qicon("save", theme=theme, size=16))
        self.btn_close = QPushButton("Close", self)
        self.btn_close.setIcon(svg_qicon("exit", theme=theme, size=16))

        btn_row.addWidget(self.btn_push_map)
        btn_row.addWidget(self.btn_csv)
        btn_row.addWidget(self.btn_png)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_close)
        root.addLayout(btn_row)

        self.btn_push_map.clicked.connect(self._on_push_to_map)
        self.btn_csv.clicked.connect(self._on_export_csv)
        self.btn_png.clicked.connect(self._on_save_png)
        self.btn_close.clicked.connect(self.close)

        self._refresh_charts()

    def _parse_optional_float(self, edit: QLineEdit) -> float | None:
        raw = edit.text().strip()
        if not raw:
            return None
        try:
            v = float(raw)
            return v if math.isfinite(v) else None
        except ValueError:
            return None

    def _refresh_charts(self) -> None:
        st = self._result.stats
        unit_s = f" {self._result.spec.unit}" if self._result.spec.unit else ""
        if st is None:
            self.stats_lbl.setText(
                f"Matched: 0 / {self._result.total_dies:,} dies ({self._result.elapsed_sec:.2f}s)"
            )
            self.oos_lbl.setText("OOS: 0")
            self.heatmap_canvas.set_data(
                self._wm, [], cmin=0.0, cmax=1.0, lsl=None, usl=None, unit=self._result.spec.unit
            )
            self.hist_canvas.set_data([], mean=None, lsl=None, usl=None)
            self.site_canvas.set_data([], global_mean=None)
            return

        lsl = self._parse_optional_float(self.lsl_edit)
        usl = self._parse_optional_float(self.usl_edit)
        vals = [dv.value for dv in self._result.values]
        oos_cnt = sum(
            1
            for v in vals
            if (lsl is not None and v < lsl) or (usl is not None and v > usl)
        )
        if lsl is None and usl is None:
            self.oos_lbl.setText("OOS: --")
            self.oos_lbl.setStyleSheet(
                f"font-size: 8.5pt; font-weight: 700; color: {self._theme.text_secondary};"
            )
        else:
            col = self._theme.fail_color if oos_cnt > 0 else self._theme.pass_color
            self.oos_lbl.setText(f"OOS: {oos_cnt:,}")
            self.oos_lbl.setStyleSheet(
                f"font-size: 8.5pt; font-weight: 700; color: {col};"
            )

        scale_mode = self.scale_combo.currentData()
        if scale_mode == "p1_p99" and st.p99 > st.p1:
            cmin, cmax = st.p1, st.p99
        else:
            cmin, cmax = st.vmin, st.vmax

        self.stats_lbl.setText(
            f"Matched: {st.count:,} / {self._result.total_dies:,} dies ({self._result.elapsed_sec:.2f}s)  |  "
            f"Mean: {_fmt_num(st.mean)}{unit_s}  |  Median: {_fmt_num(st.median)}{unit_s}  |  "
            f"Std: {_fmt_num(st.std)}  |  Min: {_fmt_num(st.vmin)}  |  P5: {_fmt_num(st.p5)}  |  "
            f"P95: {_fmt_num(st.p95)}  |  Max: {_fmt_num(st.vmax)}{unit_s}"
        )
        self.heatmap_canvas.set_data(
            self._wm,
            self._result.values,
            cmin=cmin,
            cmax=cmax,
            lsl=lsl,
            usl=usl,
            unit=self._result.spec.unit,
        )
        self.hist_canvas.set_data(vals, mean=st.mean, lsl=lsl, usl=usl)
        self.site_canvas.set_data(self._result.values, global_mean=st.mean)

    def render_charts_pixmap(self) -> QPixmap:
        pix = QPixmap(self.main_splitter.size())
        pix.fill(QColor(self._theme.bg_app))
        self.main_splitter.render(pix)
        return pix

    def _on_push_to_map(self) -> None:
        mapping = {
            (dv.die.x, dv.die.y): _fmt_num(dv.value) for dv in self._result.values
        }
        self.pushToWaferMap.emit(mapping, self._result.spec.name)

    def _on_export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Parametric CSV",
            "Parametric_Wafer_Values.csv",
            "CSV Files (*.csv);;All Files (*.*)",
        )
        if not path:
            return
        with Path(path).open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                ["X", "Y", "Bin", "Site", "Shot", "Field", "Unit", "Value", "HitCount", "SampleLine"]
            )
            for dv in self._result.values:
                d = dv.die
                writer.writerow(
                    [
                        d.x,
                        d.y,
                        d.bin,
                        d.site,
                        d.shot,
                        self._result.spec.field_key,
                        self._result.spec.unit,
                        dv.value,
                        dv.raw_count,
                        dv.sample_line,
                    ]
                )

    def _on_save_png(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Parametric Analysis PNG",
            "Parametric_Analysis.png",
            "PNG Images (*.png);;All Files (*.*)",
        )
        if not path:
            return
        self.render_charts_pixmap().save(path, "PNG")
