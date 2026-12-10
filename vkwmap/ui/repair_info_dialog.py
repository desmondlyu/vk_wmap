"""Non-modal wafer-wide Repair Info results dialog (rblk_cam_used_no, RBLK & ReadBack_CAM)."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSize, Qt, Signal
from PySide6.QtGui import QCloseEvent, QColor, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
)

from ..datalog.repair import CamRepairEntry, DieRepairInfo, WaferRepairScanResult
from ..ui_common.theme import DARK_THEME, ThemeTokens
from .qt_theme import build_qt_stylesheet, svg_qicon

RepairStatusFilter = Literal["all", "repaired", "mismatch"]
RepairViewMode = Literal["entry", "die"]

_ENTRY_HEADERS = (
    "X, Y",
    "Bin",
    "Site",
    "Shot",
    "Status",
    "rblk_cam_used_no",
    "RBLK Repaired",
    "RA",
    "X",
    "Y",
    "IO",
)
_DIE_HEADERS = (
    "X, Y",
    "Bin",
    "Site",
    "Shot",
    "Status",
    "rblk_cam_used_no",
    "RBLK Repaired",
    "CAM #",
    "CAM Repair Summary",
)


@dataclass(slots=True, frozen=True)
class _RepairRow:
    info: DieRepairInfo
    cam: CamRepairEntry | None = None


class _RepairTableModel(QAbstractTableModel):
    """Table model supporting `By Entry` (11 cols) and `By Die` (9 cols) with mismatch highlighting."""

    def __init__(self, dies: list[DieRepairInfo], theme: ThemeTokens) -> None:
        super().__init__()
        self._all_dies = dies
        self._theme = theme
        self._mono = QFont("Consolas", 10)
        self._bold_mono = QFont("Consolas", 10, QFont.Weight.Bold)
        self._status_filter: RepairStatusFilter = "all"
        self._view_mode: RepairViewMode = "entry"
        self._filter_text: str = ""
        self._filter_col: int = -1
        self._rows: list[_RepairRow] = []
        self._rebuild_rows()

    def set_theme(self, theme: ThemeTokens) -> None:
        self._theme = theme
        self.layoutChanged.emit()

    def set_filters(
        self,
        *,
        status_filter: RepairStatusFilter | None = None,
        view_mode: RepairViewMode | None = None,
        text: str | None = None,
        filter_col: int | None = None,
    ) -> None:
        if status_filter is not None:
            self._status_filter = status_filter
        if view_mode is not None:
            self._view_mode = view_mode
        if text is not None:
            self._filter_text = text.strip().lower()
        if filter_col is not None:
            self._filter_col = filter_col
        self.beginResetModel()
        self._rebuild_rows()
        self.endResetModel()

    @property
    def view_mode(self) -> RepairViewMode:
        return self._view_mode

    def _cell_text(self, row: _RepairRow, col: int) -> str:
        return (
            self._entry_cell_text(row, col)
            if self._view_mode == "entry"
            else self._die_cell_text(row, col)
        )

    def _row_matches_filter(self, row: _RepairRow, needle: str) -> bool:
        if not needle:
            return True
        col_count = self.columnCount()
        d = row.info.die
        if self._filter_col >= 0:
            if self._filter_col >= col_count:
                return False
            if self._filter_col == 0:
                return needle in f"{d.x},{d.y}" or needle in f"{d.x}, {d.y}"
            return needle in self._cell_text(row, self._filter_col).lower()

        if needle in f"{d.x},{d.y}":
            return True
        return any(needle in self._cell_text(row, c).lower() for c in range(col_count))

    def _rebuild_rows(self) -> None:
        needle = self._filter_text
        rows: list[_RepairRow] = []
        for info in self._all_dies:
            if self._status_filter == "repaired" and not info.has_repair:
                continue
            if self._status_filter == "mismatch" and not info.has_mismatch:
                continue

            if self._view_mode == "die" or not info.cam_repairs:
                cand = _RepairRow(info=info, cam=None)
                if self._row_matches_filter(cand, needle):
                    rows.append(cand)
                continue

            for cam in info.cam_repairs:
                cand = _RepairRow(info=info, cam=cam)
                if self._row_matches_filter(cand, needle):
                    rows.append(cand)
        self._rows = rows

    def info_at(self, row: int) -> DieRepairInfo | None:
        if 0 <= row < len(self._rows):
            return self._rows[row].info
        return None

    def current_rows(self) -> list[_RepairRow]:
        return self._rows

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(_ENTRY_HEADERS) if self._view_mode == "entry" else len(_DIE_HEADERS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            headers = _ENTRY_HEADERS if self._view_mode == "entry" else _DIE_HEADERS
            if 0 <= section < len(headers):
                return headers[section]
        return None

    def _entry_cell_text(self, row: _RepairRow, col: int) -> str:
        info = row.info
        d = info.die
        cam = row.cam
        if col == 0:
            return f"{d.x}, {d.y}"
        if col == 1:
            return "" if d.bin is None else str(d.bin)
        if col == 2:
            return str(d.site)
        if col == 3:
            return str(d.shot)
        if col == 4:
            return info.status_text
        if col == 5:
            return info.rblk_cam_used_no
        if col == 6:
            return info.rblk_summary()
        if cam is not None:
            if col == 7:
                return str(cam.ra)
            if col == 8:
                return cam.display_x()
            if col == 9:
                return cam.display_y()
            return cam.display_io()
        if info.cam_no_mismatch:
            if col == 7:
                return "CAM_No"
            if col == 8:
                return f"A:{info.cam_no_after} ≠ B:{info.cam_no_before}"
        return ""

    def _die_cell_text(self, row: _RepairRow, col: int) -> str:
        info = row.info
        d = info.die
        if col == 0:
            return f"{d.x}, {d.y}"
        if col == 1:
            return "" if d.bin is None else str(d.bin)
        if col == 2:
            return str(d.site)
        if col == 3:
            return str(d.shot)
        if col == 4:
            return info.status_text
        if col == 5:
            return info.rblk_cam_used_no
        if col == 6:
            return info.rblk_summary()
        if col == 7:
            return str(len(info.cam_repairs)) if info.cam_repairs else ""
        return info.cam_summary()

    def _is_cell_mismatched(self, row: _RepairRow, col: int) -> bool:
        info = row.info
        cam = row.cam
        if col == 4:
            return info.has_mismatch
        if self._view_mode == "die":
            return col == 8 and info.has_mismatch
        if cam is not None:
            if col == 8:
                return cam.x_mismatch
            if col == 9:
                return cam.y_mismatch
            if col == 10:
                return cam.io_mismatch
            if col == 7:
                return cam.has_mismatch
        elif info.cam_no_mismatch and col in (7, 8):
            return True
        return False

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        info = row.info
        d = info.die
        col = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            return self._cell_text(row, col)
        if role == Qt.ItemDataRole.ToolTipRole:
            parts: list[str] = []
            if info.has_mismatch:
                parts.append("Before/After Repair Mismatch Detected")
            if info.rblk_summary():
                parts.append(f"RBLK: {info.rblk_summary()}")
            if info.cam_summary():
                parts.append(f"CAM: {info.cam_summary()}")
            if info.jump_target_header():
                parts.append(f"Header: {info.jump_target_header()}")
            return "\n".join(parts) if parts else None
        if role == Qt.ItemDataRole.FontRole:
            return self._bold_mono if self._is_cell_mismatched(row, col) else self._mono
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if self._view_mode == "entry" and col in (0, 1, 2, 3, 4, 5, 7):
                return int(Qt.AlignmentFlag.AlignCenter)
            if self._view_mode == "die" and col in (0, 1, 2, 3, 4, 5, 7):
                return int(Qt.AlignmentFlag.AlignCenter)
        if role == Qt.ItemDataRole.BackgroundRole and info.has_mismatch:
            return (
                QColor(239, 68, 68, 42)
                if self._theme.is_dark
                else QColor(220, 38, 38, 28)
            )
        if role == Qt.ItemDataRole.ForegroundRole:
            if self._is_cell_mismatched(row, col):
                return QColor(self._theme.fail_color)
            if col == 0:
                return QColor(self._theme.accent)
            if col == 1:
                return QColor(
                    self._theme.pass_color if d.testresult == 1 else self._theme.fail_color
                )
            if col == 4:
                return QColor(
                    self._theme.pass_color if info.has_repair else self._theme.text_secondary
                )
        return None


class RepairInfoDialog(QDialog):
    """Non-modal wafer Repair Info explorer; clicking any row opens that die's datalog."""

    dieRepairActivated = Signal(object)

    def __init__(
        self,
        result: WaferRepairScanResult,
        *,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._result = result
        self._theme = theme
        self._status_filter: RepairStatusFilter = "all"
        self._view_mode: RepairViewMode = "entry"

        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowIcon(svg_qicon("repair_info", theme=theme, size=20))
        self.setWindowTitle(
            f"Repair Info — {result.repaired_die_count:,} repaired / {result.total_dies:,} dies "
            f"(Mismatch: {result.mismatch_die_count:,})"
        )
        self.resize(1240, 620)
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        # Summary KPI row
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(12)
        self.summary_lbl = QLabel("", self)
        self.summary_lbl.setObjectName("inspectorMeta")
        self.mismatch_badge = QLabel("", self)
        kpi_row.addWidget(self.summary_lbl, 1)
        kpi_row.addWidget(self.mismatch_badge)
        layout.addLayout(kpi_row)

        # Control bar (Status filter + View mode + Search filter)
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(6)

        self.btn_status_all = QPushButton(f"All Dies ({result.total_dies:,})", self)
        self.btn_status_repaired = QPushButton(
            f"Repaired Only ({result.repaired_die_count:,})", self
        )
        self.btn_status_mismatch = QPushButton(
            f"⚠ Mismatch Only ({result.mismatch_die_count:,})", self
        )
        self._status_group = QButtonGroup(self)
        self._status_group.setExclusive(True)
        for btn, mode_key in (
            (self.btn_status_all, "all"),
            (self.btn_status_repaired, "repaired"),
            (self.btn_status_mismatch, "mismatch"),
        ):
            btn.setCheckable(True)
            btn.setProperty("segment", "true")
            btn.setFixedHeight(26)
            self._status_group.addButton(btn)
            ctrl_row.addWidget(btn)
            btn.clicked.connect(
                lambda _c=False, m=mode_key: self._set_status_filter(m)  # type: ignore[arg-type]
            )
        self.btn_status_all.setChecked(True)

        ctrl_row.addSpacing(10)
        self.btn_view_entry = QPushButton("By Entry", self)
        self.btn_view_die = QPushButton("By Die", self)
        self._view_group = QButtonGroup(self)
        self._view_group.setExclusive(True)
        for btn, v_key in (
            (self.btn_view_entry, "entry"),
            (self.btn_view_die, "die"),
        ):
            btn.setCheckable(True)
            btn.setProperty("segment", "true")
            btn.setFixedHeight(26)
            self._view_group.addButton(btn)
            ctrl_row.addWidget(btn)
            btn.clicked.connect(
                lambda _c=False, v=v_key: self._set_view_mode(v)  # type: ignore[arg-type]
            )
        self.btn_view_entry.setChecked(True)

        ctrl_row.addStretch(1)
        ctrl_row.addWidget(QLabel("Filter:", self))
        self.filter_col_combo = QComboBox(self)
        self.filter_col_combo.setFixedHeight(26)
        self.filter_col_combo.setMinimumWidth(148)
        self.filter_col_combo.setToolTip("Select which table column the filter text applies to")
        ctrl_row.addWidget(self.filter_col_combo)

        self.filter_edit = QLineEdit(self)
        self.filter_edit.setFixedHeight(26)
        self.filter_edit.setFixedWidth(210)
        self.filter_edit.setClearButtonEnabled(True)
        ctrl_row.addWidget(self.filter_edit)
        layout.addLayout(ctrl_row)

        self._rebuild_filter_columns()

        self.model = _RepairTableModel(result.dies, theme)
        self.table = QTableView(self)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(22)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.horizontalHeader().setStretchLastSection(False)
        layout.addWidget(self.table, 1)

        btn_row = QHBoxLayout()
        btn_copy = QPushButton("Copy All", self)
        btn_csv = QPushButton("Export .CSV", self)
        btn_save = QPushButton("Save .TXT", self)
        btn_close = QPushButton("Close", self)
        for b, icon_name in (
            (btn_copy, "copy"),
            (btn_csv, "export_csv"),
            (btn_save, "save"),
            (btn_close, "exit"),
        ):
            b.setIcon(svg_qicon(icon_name, theme=theme, size=16))
            b.setIconSize(QSize(16, 16))
        btn_row.addWidget(btn_copy)
        btn_row.addWidget(btn_csv)
        btn_row.addWidget(btn_save)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

        self._apply_column_widths()
        self._refresh_summary()

        self.filter_col_combo.currentIndexChanged.connect(self._on_filter_col_changed)
        self.filter_edit.textChanged.connect(self._on_filter_changed)
        self.table.clicked.connect(self._on_row_clicked)
        self.table.activated.connect(self._on_row_clicked)
        btn_copy.clicked.connect(self._copy_all)
        btn_csv.clicked.connect(self._export_csv)
        btn_save.clicked.connect(self._save_txt)
        btn_close.clicked.connect(self.close)

    def _apply_column_widths(self) -> None:
        hh = self.table.horizontalHeader()
        fm = QFontMetrics(self.model._mono)
        rblk_texts = [info.rblk_summary() for info in self._result.dies if info.rblk_repairs]
        longest_rblk = max(rblk_texts, key=len, default="")
        rblk_w = max(180, fm.horizontalAdvance(longest_rblk) + 24)

        base_widths = ((0, 74), (1, 50), (2, 48), (3, 48), (4, 118), (5, 130))
        for col, w in base_widths:
            hh.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            hh.resizeSection(col, w)
        hh.setSectionResizeMode(6, QHeaderView.ResizeMode.Interactive)
        hh.resizeSection(6, rblk_w)

        if self._view_mode == "entry":
            x_texts = [c.display_x() for info in self._result.dies for c in info.cam_repairs]
            for info in self._result.dies:
                if info.cam_no_mismatch:
                    x_texts.append(f"A:{info.cam_no_after} ≠ B:{info.cam_no_before}")
            y_texts = [c.display_y() for info in self._result.dies for c in info.cam_repairs]
            io_texts = [c.display_io() for info in self._result.dies for c in info.cam_repairs]

            x_w = max(110, fm.horizontalAdvance(max(x_texts, key=len, default="")) + 24)
            y_w = max(90, fm.horizontalAdvance(max(y_texts, key=len, default="")) + 24)
            io_w = max(90, fm.horizontalAdvance(max(io_texts, key=len, default="")) + 24)

            for col, w in ((7, 64), (8, x_w), (9, y_w), (10, io_w)):
                hh.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
                hh.resizeSection(col, w)
        else:
            cam_texts = [
                info.cam_summary()
                for info in self._result.dies
                if info.cam_repairs or info.cam_no_mismatch
            ]
            longest_cam = max(cam_texts, key=len, default="")
            cam_sum_w = max(360, fm.horizontalAdvance(longest_cam) + 28)

            hh.setSectionResizeMode(7, QHeaderView.ResizeMode.Interactive)
            hh.resizeSection(7, 64)
            hh.setSectionResizeMode(8, QHeaderView.ResizeMode.Interactive)
            hh.resizeSection(8, cam_sum_w)

    def _refresh_summary(self) -> None:
        r = self._result
        self.summary_lbl.setText(
            f"Scanned {r.total_dies:,} dies  |  Repaired: {r.repaired_die_count:,}  |  "
            f"RBLK Repaired: {r.rblk_die_count:,}  |  Rows shown: {self.model.rowCount():,} "
            f"({r.elapsed_sec:.2f}s) — click row to open die datalog"
        )
        if r.mismatch_die_count > 0:
            self.mismatch_badge.setText(
                f"⚠ Before ≠ After Mismatch: {r.mismatch_die_count:,} die(s)"
            )
            self.mismatch_badge.setStyleSheet(
                f"color: {self._theme.fail_color}; font-weight: 700;"
            )
        else:
            self.mismatch_badge.setText("Before = After: All Matched")
            self.mismatch_badge.setStyleSheet(
                f"color: {self._theme.pass_color}; font-weight: 600;"
            )

    def _current_filter_col(self) -> int:
        raw = self.filter_col_combo.currentData()
        return int(raw) if raw is not None else -1

    def _update_filter_placeholder(self) -> None:
        col_idx = self._current_filter_col()
        if col_idx < 0:
            self.filter_edit.setPlaceholderText("Filter all columns...")
        else:
            col_name = self.filter_col_combo.currentText()
            self.filter_edit.setPlaceholderText(f"Filter {col_name}...")

    def _rebuild_filter_columns(self) -> None:
        prev_name = self.filter_col_combo.currentText() or "All Columns"
        headers = self._table_headers()
        self.filter_col_combo.blockSignals(True)
        try:
            self.filter_col_combo.clear()
            self.filter_col_combo.addItem("All Columns", -1)
            target_idx = 0
            for col_i, name in enumerate(headers):
                self.filter_col_combo.addItem(name, col_i)
                if name == prev_name:
                    target_idx = col_i + 1
            self.filter_col_combo.setCurrentIndex(target_idx)
        finally:
            self.filter_col_combo.blockSignals(False)
        self._update_filter_placeholder()

    def _set_status_filter(self, status_filter: RepairStatusFilter) -> None:
        self._status_filter = status_filter
        self.model.set_filters(status_filter=status_filter)
        self._refresh_summary()

    def _set_view_mode(self, view_mode: RepairViewMode) -> None:
        self._view_mode = view_mode
        self._rebuild_filter_columns()
        self.model.set_filters(
            view_mode=view_mode,
            filter_col=self._current_filter_col(),
        )
        self._apply_column_widths()
        self._refresh_summary()

    def _on_filter_col_changed(self, _index: int) -> None:
        self._update_filter_placeholder()
        self.model.set_filters(filter_col=self._current_filter_col())
        self._refresh_summary()

    def _on_filter_changed(self, text: str) -> None:
        self.model.set_filters(text=text)
        self._refresh_summary()

    def _on_row_clicked(self, index: QModelIndex) -> None:
        info = self.model.info_at(index.row())
        if info is not None:
            self.dieRepairActivated.emit(info)

    def _table_headers(self) -> tuple[str, ...]:
        return _ENTRY_HEADERS if self._view_mode == "entry" else _DIE_HEADERS

    def _export_rows(self) -> list[list[str]]:
        out: list[list[str]] = []
        col_count = len(self._table_headers())
        for row_idx in range(self.model.rowCount()):
            vals: list[str] = []
            for c in range(col_count):
                idx = self.model.index(row_idx, c)
                vals.append(str(self.model.data(idx, Qt.ItemDataRole.DisplayRole) or ""))
            out.append(vals)
        return out

    def _format_txt(self) -> str:
        lines = ["\t".join(self._table_headers())]
        for row_vals in self._export_rows():
            lines.append("\t".join(row_vals))
        return "\n".join(lines)

    def _copy_all(self) -> None:
        QApplication.clipboard().setText(self._format_txt())

    def _export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Repair Info CSV",
            "RepairInfo.csv",
            "CSV Files (*.csv);;All Files (*.*)",
        )
        if not path:
            return
        with Path(path).open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(list(self._table_headers()))
            writer.writerows(self._export_rows())

    def _save_txt(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Repair Info TXT",
            "RepairInfo.TXT",
            "Text Files (*.txt);;All Files (*.*)",
        )
        if path:
            Path(path).write_text(self._format_txt() + "\n", encoding="utf-8")

    def done(self, result: int) -> None:
        super().done(result)
        self.deleteLater()

    def closeEvent(self, event: QCloseEvent) -> None:
        super().closeEvent(event)
        self.deleteLater()
