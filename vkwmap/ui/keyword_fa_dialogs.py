"""Keyword FA prompt, centered progress indicator, and clickable match-list dialogs."""

from __future__ import annotations

import csv
import time
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Sequence

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSize, Qt, Signal
from PySide6.QtGui import QCloseEvent, QColor, QFont, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from ..core.binspec import parse_bin_spec
from ..core.model import Die
from ..datalog.index import EfaLineMatch, KeywordLineMatch, WaferEfaScanResult, WaferKeywordScanResult
from ..ui_common.theme import DARK_THEME, ThemeTokens
from .qt_theme import build_qt_stylesheet, svg_qicon, svg_qpixmap


def filter_dies_by_site_and_bin(
    dies: Iterable[Die],
    *,
    sites: frozenset[int] | None = None,
    bins: frozenset[int] | None = None,
) -> list[Die]:
    """Filter dies by optional Site and Data Bin allow-sets, preserving order."""
    out: list[Die] = []
    for d in dies:
        if sites is not None and d.site not in sites:
            continue
        if bins is not None and (d.bin is None or d.bin not in bins):
            continue
        out.append(d)
    return out


class _MultiSelectDropdown(QToolButton):
    """Compact checkable dropdown button backed by a searchable QListWidget popup."""

    selectionChanged = Signal(object)  # list[int]

    def __init__(
        self,
        items: Sequence[tuple[int, str]],
        *,
        placeholder: str,
        button_width: int = 138,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._placeholder = placeholder
        self._theme = theme
        self._updating = False

        self.setText(f"{placeholder} ▼")
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setFixedWidth(button_width)
        self.setFixedHeight(28)

        self._menu = QMenu(self)
        popup = QWidget(self._menu)
        popup.setMinimumWidth(240)
        lay = QVBoxLayout(popup)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        self._filter_edit = QLineEdit(popup)
        self._filter_edit.setPlaceholderText("Filter...")
        lay.addWidget(self._filter_edit)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        btn_all = QPushButton("All", popup)
        btn_clear = QPushButton("Clear", popup)
        btn_all.setFixedHeight(24)
        btn_clear.setFixedHeight(24)
        btn_row.addWidget(btn_all, 1)
        btn_row.addWidget(btn_clear, 1)
        lay.addLayout(btn_row)

        self._list = QListWidget(popup)
        self._list.setMaximumHeight(220)
        lay.addWidget(self._list)

        action = QWidgetAction(self._menu)
        action.setDefaultWidget(popup)
        self._menu.addAction(action)
        self.setMenu(self._menu)

        self.apply_theme(theme)
        self.set_items(items, preserve_checked=False)

        self._filter_edit.textChanged.connect(self._apply_filter)
        btn_all.clicked.connect(lambda _c=False: self._set_visible_state(Qt.CheckState.Checked))
        btn_clear.clicked.connect(lambda _c=False: self._set_visible_state(Qt.CheckState.Unchecked))
        self._list.itemChanged.connect(self._on_item_changed)

    def apply_theme(self, theme: ThemeTokens) -> None:
        self._theme = theme
        self.setStyleSheet(
            f"QToolButton {{ background-color: {theme.bg_surface_alt}; color: {theme.text_primary}; "
            f"border: 1px solid {theme.border}; border-radius: 4px; padding: 3px 8px; font-weight: 600; }}"
            f"QToolButton:hover {{ border-color: {theme.accent}; color: {theme.accent}; }}"
            f"QToolButton::menu-indicator {{ image: none; width: 0px; }}"
        )
        self._menu.setStyleSheet(build_qt_stylesheet(theme))

    def set_items(
        self, items: Sequence[tuple[int, str]], *, preserve_checked: bool = True
    ) -> None:
        kept = set(self.checked_values()) if preserve_checked else set()
        self._updating = True
        try:
            self._list.clear()
            for val, label in items:
                it = QListWidgetItem(label, self._list)
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                iv = int(val)
                it.setCheckState(
                    Qt.CheckState.Checked if iv in kept else Qt.CheckState.Unchecked
                )
                it.setData(Qt.ItemDataRole.UserRole, iv)
        finally:
            self._updating = False
        self._refresh_caption()

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().lower()
        for i in range(self._list.count()):
            it = self._list.item(i)
            it.setHidden(bool(needle) and needle not in it.text().lower())

    def _set_visible_state(self, state: Qt.CheckState) -> None:
        self._updating = True
        try:
            for i in range(self._list.count()):
                it = self._list.item(i)
                if not it.isHidden():
                    it.setCheckState(state)
        finally:
            self._updating = False
        self._refresh_caption()
        self.selectionChanged.emit(self.checked_values())

    def _on_item_changed(self, _item: QListWidgetItem) -> None:
        if self._updating:
            return
        self._refresh_caption()
        self.selectionChanged.emit(self.checked_values())

    def _refresh_caption(self) -> None:
        vals = self.checked_values()
        if not vals:
            self.setText(f"{self._placeholder} ▼")
        elif len(vals) == 1:
            self.setText(f"{self._placeholder}: {vals[0]} ▼")
        else:
            self.setText(f"{self._placeholder} ({len(vals)}) ▼")

    def checked_values(self) -> list[int]:
        out: list[int] = []
        for i in range(self._list.count()):
            it = self._list.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                out.append(int(it.data(Qt.ItemDataRole.UserRole)))
        return sorted(out)

    def set_checked_values(self, values: Iterable[int]) -> None:
        target = {int(v) for v in values}
        self._updating = True
        try:
            for i in range(self._list.count()):
                it = self._list.item(i)
                val = int(it.data(Qt.ItemDataRole.UserRole))
                it.setCheckState(
                    Qt.CheckState.Checked if val in target else Qt.CheckState.Unchecked
                )
        finally:
            self._updating = False
        self._refresh_caption()

    def count(self) -> int:
        return self._list.count()


class KeywordFAPromptDialog(QDialog):
    """Keyword prompt supporting optional Site and Data Bin scope filters."""

    def __init__(
        self,
        *,
        title: str = "Keyword FA — Search Wafer",
        initial_keyword: str = "",
        show_scope_filters: bool = False,
        available_dies: Sequence[Die] = (),
        initial_site_spec: str = "",
        initial_bin_spec: str = "",
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._theme = theme
        self._available_dies = list(available_dies)
        self._pair_counts: Counter[tuple[int, int | None]] = Counter(
            (d.site, d.bin) for d in self._available_dies
        )
        self._all_sites_count = len({d.site for d in self._available_dies if d.site > 0})
        self._show_scope_filters = show_scope_filters
        self._syncing = False

        self.keyword: str = ""
        self.selected_sites: frozenset[int] | None = None
        self.selected_bins: frozenset[int] | None = None
        self.site_spec: str = ""
        self.bin_spec: str = ""
        self.scope_label: str = ""

        self.setWindowTitle(title)
        self.setWindowIcon(svg_qicon("search_fa", theme=theme, size=20))
        if show_scope_filters:
            self.resize(540, 235)
        else:
            self.resize(460, 120)
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        row_kw = QHBoxLayout()
        lbl_kw = QLabel("Keyword:", self)
        if show_scope_filters:
            lbl_kw.setFixedWidth(68)
        row_kw.addWidget(lbl_kw)
        self.kw_edit = QLineEdit(initial_keyword, self)
        self.kw_edit.setPlaceholderText("Enter keyword to list all matching lines...")
        btn_clear = QPushButton("", self)
        btn_clear.setToolTip("Clear keyword")
        btn_clear.setIcon(svg_qicon("clear", theme=theme, size=15))
        btn_clear.setIconSize(QSize(15, 15))
        btn_clear.setFixedWidth(30)
        btn_clear.clicked.connect(self.kw_edit.clear)
        row_kw.addWidget(self.kw_edit, 1)
        row_kw.addWidget(btn_clear)
        layout.addLayout(row_kw)

        self.site_dropdown: _MultiSelectDropdown | None = None
        self.site_edit: QLineEdit | None = None
        self.bin_dropdown: _MultiSelectDropdown | None = None
        self.bin_edit: QLineEdit | None = None
        self.scope_lbl: QLabel | None = None

        if show_scope_filters:
            site_counts = Counter(d.site for d in self._available_dies if d.site > 0)
            bin_counts = Counter(d.bin for d in self._available_dies if d.bin is not None)
            site_items = [(s, f"Site {s} ({site_counts[s]:,} dies)") for s in sorted(site_counts)]
            bin_items = [(b, f"Bin {b} ({bin_counts[b]:,} dies)") for b in sorted(bin_counts)]

            row_site = QHBoxLayout()
            lbl_site = QLabel("Site:", self)
            lbl_site.setFixedWidth(68)
            self.site_dropdown = _MultiSelectDropdown(
                site_items, placeholder="Select Site", theme=theme, parent=self
            )
            self.site_edit = QLineEdit(initial_site_spec, self)
            self.site_edit.setPlaceholderText("All sites (e.g. 1-4,22)")
            btn_clr_site = QPushButton("", self)
            btn_clr_site.setToolTip("Clear Site filter")
            btn_clr_site.setIcon(svg_qicon("clear", theme=theme, size=15))
            btn_clr_site.setIconSize(QSize(15, 15))
            btn_clr_site.setFixedWidth(30)
            btn_clr_site.clicked.connect(self.site_edit.clear)
            row_site.addWidget(lbl_site)
            row_site.addWidget(self.site_dropdown)
            row_site.addWidget(self.site_edit, 1)
            row_site.addWidget(btn_clr_site)
            layout.addLayout(row_site)

            row_bin = QHBoxLayout()
            lbl_bin = QLabel("Data Bin:", self)
            lbl_bin.setFixedWidth(68)
            self.bin_dropdown = _MultiSelectDropdown(
                bin_items, placeholder="Select Bin", theme=theme, parent=self
            )
            self.bin_edit = QLineEdit(initial_bin_spec, self)
            self.bin_edit.setPlaceholderText("All bins (e.g. 1,25,96-100)")
            btn_clr_bin = QPushButton("", self)
            btn_clr_bin.setToolTip("Clear Data Bin filter")
            btn_clr_bin.setIcon(svg_qicon("clear", theme=theme, size=15))
            btn_clr_bin.setIconSize(QSize(15, 15))
            btn_clr_bin.setFixedWidth(30)
            btn_clr_bin.clicked.connect(self.bin_edit.clear)
            row_bin.addWidget(lbl_bin)
            row_bin.addWidget(self.bin_dropdown)
            row_bin.addWidget(self.bin_edit, 1)
            row_bin.addWidget(btn_clr_bin)
            layout.addLayout(row_bin)

            self.scope_lbl = QLabel("", self)
            self.scope_lbl.setObjectName("inspectorMeta")
            layout.addWidget(self.scope_lbl)

            self.site_dropdown.selectionChanged.connect(
                lambda vals: self._on_dropdown_changed(self.site_edit, vals)
            )
            self.bin_dropdown.selectionChanged.connect(
                lambda vals: self._on_dropdown_changed(self.bin_edit, vals)
            )
            self.site_edit.textChanged.connect(
                lambda _t: self._sync_from_text(self.site_edit, self.site_dropdown)
            )
            self.bin_edit.textChanged.connect(
                lambda _t: self._sync_from_text(self.bin_edit, self.bin_dropdown)
            )
            self._sync_from_text(self.site_edit, self.site_dropdown)
            self._sync_from_text(self.bin_edit, self.bin_dropdown)
            self._refresh_scope_preview()

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_cancel = QPushButton("Cancel", self)
        btn_cancel.setIcon(svg_qicon("exit", theme=theme, size=16))
        btn_cancel.setIconSize(QSize(16, 16))
        btn_search = QPushButton("Search", self)
        btn_search.setProperty("accent", "true")
        btn_search.setIcon(svg_qicon("search_fa", color=theme.accent, theme=theme, size=16))
        btn_search.setIconSize(QSize(16, 16))
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_search)
        layout.addLayout(btn_row)

        btn_cancel.clicked.connect(self.reject)
        btn_search.clicked.connect(self._on_submit)
        self.kw_edit.returnPressed.connect(self._on_submit)

    def _on_dropdown_changed(self, edit: QLineEdit | None, values: list[int]) -> None:
        if self._syncing or edit is None:
            return
        self._syncing = True
        try:
            edit.setText(",".join(str(v) for v in values))
        finally:
            self._syncing = False
        self._refresh_scope_preview()

    def _sync_from_text(
        self,
        edit: QLineEdit | None,
        dropdown: _MultiSelectDropdown | None,
    ) -> None:
        if edit is None:
            return
        if not self._syncing and dropdown is not None:
            raw = edit.text().strip()
            self._syncing = True
            try:
                if not raw:
                    dropdown.set_checked_values(())
                else:
                    try:
                        dropdown.set_checked_values(parse_bin_spec(raw))
                    except ValueError:
                        pass
            finally:
                self._syncing = False
        self._refresh_scope_preview()

    def _parse_optional_spec(self, edit: QLineEdit | None) -> tuple[str, frozenset[int] | None]:
        if edit is None:
            return "", None
        raw = edit.text().strip()
        if not raw:
            return "", None
        return raw, parse_bin_spec(raw)

    def _refresh_scope_preview(self) -> None:
        if self.scope_lbl is None:
            return
        try:
            s_raw, s_set = self._parse_optional_spec(self.site_edit)
            b_raw, b_set = self._parse_optional_spec(self.bin_edit)
        except ValueError as exc:
            self.scope_lbl.setText(f"Invalid filter spec: {exc}")
            self.scope_lbl.setStyleSheet(f"color: {self._theme.fail_color};")
            return

        if not s_set and not b_set:
            total_matched = len(self._available_dies)
            site_cnt = self._all_sites_count
        else:
            total_matched = 0
            matched_sites: set[int] = set()
            for (d_site, d_bin), cnt in self._pair_counts.items():
                if s_set is not None and d_site not in s_set:
                    continue
                if b_set is not None and (d_bin is None or d_bin not in b_set):
                    continue
                total_matched += cnt
                if d_site > 0:
                    matched_sites.add(d_site)
            site_cnt = len(matched_sites)
        filtered = bool(s_raw or b_raw)
        if total_matched == 0 and self._available_dies:
            self.scope_lbl.setText("Target scope: 0 dies match current Site / Data Bin filter")
            self.scope_lbl.setStyleSheet(f"color: {self._theme.warn_color};")
        elif filtered:
            self.scope_lbl.setText(
                f"Target scope (filtered): {total_matched:,} dies across {site_cnt:,} site(s)"
            )
            self.scope_lbl.setStyleSheet(f"color: {self._theme.accent};")
        else:
            self.scope_lbl.setText(
                f"Target scope: All {total_matched:,} visible dies across {site_cnt:,} site(s)"
            )
            self.scope_lbl.setStyleSheet(f"color: {self._theme.text_secondary};")

    def _on_submit(self) -> None:
        kw = self.kw_edit.text().strip()
        if not kw:
            QMessageBox.warning(self, self.windowTitle(), "Keyword cannot be empty.")
            return
        try:
            kw.encode("latin-1")
        except UnicodeEncodeError:
            QMessageBox.warning(
                self,
                self.windowTitle(),
                "Keyword must contain only ASCII / Latin-1 characters.",
            )
            return

        if self._show_scope_filters:
            try:
                s_raw, s_set = self._parse_optional_spec(self.site_edit)
                b_raw, b_set = self._parse_optional_spec(self.bin_edit)
            except ValueError as exc:
                QMessageBox.warning(self, self.windowTitle(), f"Invalid Site / Data Bin filter:\n{exc}")
                return
            if self._available_dies:
                matched = filter_dies_by_site_and_bin(
                    self._available_dies, sites=s_set, bins=b_set
                )
                if not matched:
                    QMessageBox.warning(
                        self,
                        self.windowTitle(),
                        "No dies match the selected Site / Data Bin filter.",
                    )
                    return
            parts: list[str] = []
            if s_raw:
                parts.append(f"Site: {s_raw}")
            if b_raw:
                parts.append(f"Bin: {b_raw}")
            self.selected_sites = s_set
            self.selected_bins = b_set
            self.site_spec = s_raw
            self.bin_spec = b_raw
            self.scope_label = " | ".join(parts)

        self.keyword = kw
        self.accept()


class CenteredProgressDialog(QDialog):
    """Centered progress overlay displayed over MainWindow during Keyword FA scans."""

    cancelRequested = Signal()

    def __init__(
        self,
        *,
        title: str = "Keyword FA — Scanning Wafer",
        keyword: str = "",
        scope_label: str = "",
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._theme = theme
        self._t0 = time.perf_counter()
        self._active = True
        self._force_close = False

        self.setWindowTitle(title)
        self.setWindowIcon(svg_qicon("search_fa", theme=theme, size=20))
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setFixedSize(460, 175 if scope_label else 165)
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        icon_lbl = QLabel(self)
        icon_lbl.setFixedSize(20, 20)
        icon_lbl.setPixmap(svg_qpixmap("search_fa", color=theme.accent, theme=theme, size=20))
        scope_suffix = f"  [{scope_label}]" if scope_label else ""
        self.title_lbl = QLabel(f"Scanning '{keyword}'{scope_suffix}...", self)
        self.title_lbl.setObjectName("brandTitle")
        self.title_lbl.setStyleSheet("font-size: 10pt; font-weight: 700;")
        hdr.addWidget(icon_lbl)
        hdr.addWidget(self.title_lbl, 1)
        layout.addLayout(hdr)

        self.progress_bar = QProgressBar(self)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFixedHeight(18)
        layout.addWidget(self.progress_bar)

        self.detail_lbl = QLabel("Initializing site scan...", self)
        self.detail_lbl.setObjectName("inspectorMeta")
        layout.addWidget(self.detail_lbl)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.btn_cancel = QPushButton("Cancel", self)
        self.btn_cancel.setIcon(svg_qicon("clear", theme=theme, size=16))
        self.btn_cancel.setIconSize(QSize(16, 16))
        self.btn_cancel.clicked.connect(self._on_cancel_clicked)
        btn_row.addWidget(self.btn_cancel)
        layout.addLayout(btn_row)

        self.center_on_parent()

    def center_on_parent(self) -> None:
        parent = self.parentWidget()
        if parent is not None and parent.isVisible():
            center_pt = parent.frameGeometry().center()
        else:
            screen = QApplication.primaryScreen()
            if screen is None:
                return
            center_pt = screen.availableGeometry().center()
        rect = self.frameGeometry()
        rect.moveCenter(center_pt)
        self.move(rect.topLeft())

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.center_on_parent()

    def update_progress(self, sites_done: int, total_sites: int, matches_found: int) -> None:
        pct = int(sites_done * 100 / max(1, total_sites))
        self.progress_bar.setValue(max(0, min(100, pct)))
        elapsed = time.perf_counter() - self._t0
        self.detail_lbl.setText(
            f"Site {sites_done:,} / {total_sites:,}  |  {matches_found:,} matches  |  {elapsed:.1f}s"
        )

    def mark_finished(self) -> None:
        self._active = False
        self._force_close = True
        if self.isVisible():
            super().accept()

    def _on_cancel_clicked(self) -> None:
        if self._active:
            self.detail_lbl.setText("Cancelling scan...")
            self.btn_cancel.setEnabled(False)
            self.cancelRequested.emit()

    def reject(self) -> None:
        if self._active and not self._force_close:
            self._on_cancel_clicked()
        else:
            super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._active and not self._force_close:
            self._on_cancel_clicked()
            event.ignore()
            return
        event.accept()
        super().closeEvent(event)


class _DieMatchesModel(QAbstractTableModel):
    """Virtual table model for single-die keyword line matches."""

    def __init__(self, rows: list[tuple[int, str]], theme: ThemeTokens) -> None:
        super().__init__()
        self._all_rows = rows
        self._rows = rows
        self._theme = theme
        self._mono = QFont("Consolas", 10)

    def set_filter(self, text: str) -> None:
        needle = text.strip().lower()
        self.beginResetModel()
        if not needle:
            self._rows = self._all_rows
        else:
            self._rows = [
                r for r in self._all_rows if needle in r[1].lower() or needle in str(r[0])
            ]
        self.endResetModel()

    def line_no_at(self, row: int) -> int | None:
        if 0 <= row < len(self._rows):
            return self._rows[row][0]
        return None

    def all_rows(self) -> list[tuple[int, str]]:
        return self._rows

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else 2

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return ("Line #", "Matched Line")[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        line_no, text = self._rows[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return str(line_no) if col == 0 else text
        if role == Qt.ItemDataRole.FontRole:
            return self._mono
        if role == Qt.ItemDataRole.TextAlignmentRole and col == 0:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ForegroundRole and col == 0:
            return QColor(self._theme.accent)
        return None


class DieKeywordMatchesDialog(QDialog):
    """Popup listing every keyword-matching line for a single die; click jumps to line."""

    lineSelected = Signal(int)

    def __init__(
        self,
        die: Die,
        keyword: str,
        rows: list[tuple[int, str]],
        *,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._die = die
        self._keyword = keyword
        self._theme = theme

        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setWindowTitle(
            f"Keyword Matches — Die X:{die.x}, Y:{die.y} (Bin {die.bin}) [{len(rows):,}]"
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowIcon(svg_qicon("search_fa", theme=theme, size=20))
        self.resize(840, 480)
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        hdr = QHBoxLayout()
        self.summary_lbl = QLabel(
            f"Die ({die.x}, {die.y})  |  Keyword: '{keyword}'  |  {len(rows):,} matching line(s) — click any row to jump",
            self,
        )
        self.summary_lbl.setObjectName("inspectorMeta")
        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText("Filter rows...")
        self.filter_edit.setFixedWidth(220)
        hdr.addWidget(self.summary_lbl, 1)
        hdr.addWidget(self.filter_edit)
        layout.addLayout(hdr)

        self.model = _DieMatchesModel(rows, theme)
        self.table = QTableView(self)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(22)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.horizontalHeader().resizeSection(0, 76)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setAlternatingRowColors(False)
        layout.addWidget(self.table, 1)

        btn_row = QHBoxLayout()
        btn_copy = QPushButton("Copy All", self)
        btn_save = QPushButton("Save .TXT", self)
        btn_close = QPushButton("Close", self)
        for b, icon_name in ((btn_copy, "copy"), (btn_save, "save"), (btn_close, "exit")):
            b.setIcon(svg_qicon(icon_name, theme=theme, size=16))
            b.setIconSize(QSize(16, 16))
        btn_row.addWidget(btn_copy)
        btn_row.addWidget(btn_save)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

        self.filter_edit.textChanged.connect(self._on_filter_changed)
        self.table.clicked.connect(self._on_row_clicked)
        self.table.activated.connect(self._on_row_clicked)
        btn_copy.clicked.connect(self._copy_all)
        btn_save.clicked.connect(self._save_txt)
        btn_close.clicked.connect(self.close)

    def _on_filter_changed(self, text: str) -> None:
        self.model.set_filter(text)
        self.summary_lbl.setText(
            f"Die ({self._die.x}, {self._die.y})  |  Keyword: '{self._keyword}'  |  "
            f"{self.model.rowCount():,} shown — click any row to jump"
        )

    def _on_row_clicked(self, index: QModelIndex) -> None:
        line_no = self.model.line_no_at(index.row())
        if line_no is not None:
            self.lineSelected.emit(line_no)

    def _format_lines(self) -> str:
        return "\n".join(f"L{ln}: {txt}" for ln, txt in self.model.all_rows())

    def _copy_all(self) -> None:
        QApplication.clipboard().setText(self._format_lines())

    def _save_txt(self) -> None:
        default_name = f"KEYWORD_X{self._die.x}_Y{self._die.y}.TXT"
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Matches", default_name, "Text Files (*.txt);;All Files (*.*)"
        )
        if path:
            Path(path).write_text(self._format_lines() + "\n", encoding="utf-8")

    def done(self, result: int) -> None:
        super().done(result)
        self.deleteLater()

    def closeEvent(self, event: QCloseEvent) -> None:
        super().closeEvent(event)
        self.deleteLater()


class _WaferMatchesModel(QAbstractTableModel):
    """Virtualized model for wafer-wide Keyword FA match rows."""

    def __init__(self, matches: list[KeywordLineMatch], theme: ThemeTokens) -> None:
        super().__init__()
        self._all_matches = matches
        self._matches = matches
        self._theme = theme
        self._mono = QFont("Consolas", 10)

    def set_filter(self, text: str) -> None:
        needle = text.strip().lower()
        self.beginResetModel()
        if not needle:
            self._matches = self._all_matches
        else:
            self._matches = [
                m
                for m in self._all_matches
                if needle in m.line_text.lower()
                or needle in f"{m.die.x},{m.die.y}"
                or needle in str(m.die.bin if m.die.bin is not None else "")
                or needle in str(m.die.site)
            ]
        self.endResetModel()

    def match_at(self, row: int) -> KeywordLineMatch | None:
        if 0 <= row < len(self._matches):
            return self._matches[row]
        return None

    def current_matches(self) -> list[KeywordLineMatch]:
        return self._matches

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._matches)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else 5

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return ("X, Y", "Bin", "Site", "Shot", "Matched Line")[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        m = self._matches[index.row()]
        d = m.die
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return f"{d.x}, {d.y}"
            if col == 1:
                return "" if d.bin is None else str(d.bin)
            if col == 2:
                return str(d.site)
            if col == 3:
                return str(d.shot)
            return m.line_text
        if role == Qt.ItemDataRole.FontRole:
            return self._mono
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (0, 1, 2, 3):
            return int(Qt.AlignmentFlag.AlignCenter)
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == 0:
                return QColor(self._theme.accent)
            if col == 1:
                return QColor(self._theme.pass_color if d.testresult == 1 else self._theme.fail_color)
        return None


class WaferKeywordFAResultsDialog(QDialog):
    """Wafer-wide Keyword FA result window; clicking any row opens that die's datalog line."""

    matchActivated = Signal(object)

    def __init__(
        self,
        result: WaferKeywordScanResult,
        *,
        scope_label: str = "",
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._result = result
        self._scope_label = scope_label
        self._theme = theme

        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        scope_tag = f" [{scope_label}]" if scope_label else ""
        self.setWindowTitle(
            f"Keyword FA — '{result.keyword}'{scope_tag} ({len(result.matches):,} matches in {result.matched_die_count:,} dies)"
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowIcon(svg_qicon("search_fa", theme=theme, size=20))
        self.resize(980, 560)
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        trunc_note = " [TRUNCATED AT LIMIT]" if result.truncated else ""
        hdr = QHBoxLayout()
        self.summary_lbl = QLabel(
            f"Keyword: '{result.keyword}'{scope_tag}  |  Matches: {len(result.matches):,} lines "
            f"across {result.matched_die_count:,} / {result.total_dies:,} dies "
            f"({result.elapsed_sec:.2f}s){trunc_note} — click row to open die datalog",
            self,
        )
        self.summary_lbl.setObjectName("inspectorMeta")
        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText("Filter X,Y / Bin / Site / text...")
        self.filter_edit.setFixedWidth(240)
        hdr.addWidget(self.summary_lbl, 1)
        hdr.addWidget(self.filter_edit)
        layout.addLayout(hdr)

        self.model = _WaferMatchesModel(result.matches, theme)
        self.table = QTableView(self)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(22)
        hh = self.table.horizontalHeader()
        for col, width in ((0, 80), (1, 56), (2, 54), (3, 54)):
            hh.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            hh.resizeSection(col, width)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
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

        self.filter_edit.textChanged.connect(self._on_filter_changed)
        self.table.clicked.connect(self._on_row_clicked)
        self.table.activated.connect(self._on_row_clicked)
        btn_copy.clicked.connect(self._copy_all)
        btn_csv.clicked.connect(self._export_csv)
        btn_save.clicked.connect(self._save_txt)
        btn_close.clicked.connect(self.close)

    def _on_filter_changed(self, text: str) -> None:
        self.model.set_filter(text)
        self.summary_lbl.setText(
            f"Keyword: '{self._result.keyword}'  |  Showing {self.model.rowCount():,} / "
            f"{len(self._result.matches):,} matches — click row to open die datalog"
        )

    def _on_row_clicked(self, index: QModelIndex) -> None:
        match = self.model.match_at(index.row())
        if match is not None:
            self.matchActivated.emit(match)

    def _format_txt(self) -> str:
        return "\n".join(
            f"X={m.die.x},Y={m.die.y},Bin={m.die.bin},Site={m.die.site},Shot={m.die.shot}: {m.line_text}"
            for m in self.model.current_matches()
        )

    def _copy_all(self) -> None:
        QApplication.clipboard().setText(self._format_txt())

    def _export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Keyword FA CSV", "KeywordFA_Matches.csv", "CSV Files (*.csv);;All Files (*.*)"
        )
        if not path:
            return
        with Path(path).open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["X", "Y", "Bin", "Site", "Shot", "MatchedLine"])
            for m in self.model.current_matches():
                writer.writerow([m.die.x, m.die.y, m.die.bin, m.die.site, m.die.shot, m.line_text])

    def _save_txt(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Keyword FA TXT", "KeywordFA_Matches.TXT", "Text Files (*.txt);;All Files (*.*)"
        )
        if path:
            Path(path).write_text(self._format_txt() + "\n", encoding="utf-8")

    def done(self, result: int) -> None:
        super().done(result)
        self.deleteLater()

    def closeEvent(self, event: QCloseEvent) -> None:
        super().closeEvent(event)
        self.deleteLater()


class _EfaMatchesModel(QAbstractTableModel):
    """Virtualized model for EFA by Cat/Site hits paired with upward #### headers."""

    def __init__(self, matches: list[EfaLineMatch], theme: ThemeTokens) -> None:
        super().__init__()
        self._all_matches = matches
        self._matches = matches
        self._theme = theme
        self._mono = QFont("Consolas", 10)

    def set_filter(self, text: str) -> None:
        needle = text.strip().lower()
        self.beginResetModel()
        if not needle:
            self._matches = self._all_matches
        else:
            self._matches = [
                m
                for m in self._all_matches
                if needle in m.line_text.lower()
                or needle in m.test_header.lower()
                or needle in f"{m.die.x},{m.die.y}"
                or needle in str(m.die.bin if m.die.bin is not None else "")
                or needle in str(m.die.site)
            ]
        self.endResetModel()

    def match_at(self, row: int) -> EfaLineMatch | None:
        if 0 <= row < len(self._matches):
            return self._matches[row]
        return None

    def current_matches(self) -> list[EfaLineMatch]:
        return self._matches

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._matches)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else 6

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return ("X, Y", "Bin", "Site", "Shot", "Test Header (####)", "Matched Line")[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        m = self._matches[index.row()]
        d = m.die
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return f"{d.x}, {d.y}"
            if col == 1:
                return "" if d.bin is None else str(d.bin)
            if col == 2:
                return str(d.site)
            if col == 3:
                return str(d.shot)
            if col == 4:
                return m.test_header
            return m.line_text
        if role == Qt.ItemDataRole.FontRole:
            return self._mono
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (0, 1, 2, 3):
            return int(Qt.AlignmentFlag.AlignCenter)
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == 0:
                return QColor(self._theme.accent)
            if col == 1:
                return QColor(self._theme.pass_color if d.testresult == 1 else self._theme.fail_color)
            if col == 4:
                return QColor(self._theme.warn_color)
        return None


class EfaResultsDialog(QDialog):
    """EFA by Cat/Site result window pairing each keyword hit with its upward #### header."""

    matchActivated = Signal(object)

    def __init__(
        self,
        result: WaferEfaScanResult,
        *,
        scope_label: str = "",
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._result = result
        self._scope_label = scope_label
        self._theme = theme

        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        scope_tag = f" [{scope_label}]" if scope_label else ""
        self.setWindowTitle(
            f"EFA by Cat/Site — '{result.keyword}'{scope_tag} ({len(result.matches):,} hits in {result.matched_die_count:,} dies)"
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowIcon(svg_qicon("search_fa", theme=theme, size=20))
        self.resize(1140, 600)
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        trunc_note = " [TRUNCATED AT LIMIT]" if result.truncated else ""
        hdr = QHBoxLayout()
        self.summary_lbl = QLabel(
            f"Keyword: '{result.keyword}'{scope_tag}  |  Hits: {len(result.matches):,} "
            f"across {result.matched_die_count:,} / {result.total_dies:,} dies "
            f"({result.elapsed_sec:.2f}s){trunc_note} — click row to open die datalog",
            self,
        )
        self.summary_lbl.setObjectName("inspectorMeta")
        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText("Filter X,Y / Bin / Site / Header / Line...")
        self.filter_edit.setFixedWidth(260)
        hdr.addWidget(self.summary_lbl, 1)
        hdr.addWidget(self.filter_edit)
        layout.addLayout(hdr)

        self.model = _EfaMatchesModel(result.matches, theme)
        self.table = QTableView(self)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(22)
        hh = self.table.horizontalHeader()
        for col, width in ((0, 78), (1, 52), (2, 50), (3, 50)):
            hh.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            hh.resizeSection(col, width)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        hh.resizeSection(4, 330)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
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

        self.filter_edit.textChanged.connect(self._on_filter_changed)
        self.table.clicked.connect(self._on_row_clicked)
        self.table.activated.connect(self._on_row_clicked)
        btn_copy.clicked.connect(self._copy_all)
        btn_csv.clicked.connect(self._export_csv)
        btn_save.clicked.connect(self._save_txt)
        btn_close.clicked.connect(self.close)

    def _on_filter_changed(self, text: str) -> None:
        self.model.set_filter(text)
        self.summary_lbl.setText(
            f"Keyword: '{self._result.keyword}'  |  Showing {self.model.rowCount():,} / "
            f"{len(self._result.matches):,} hits — click row to open die datalog"
        )

    def _on_row_clicked(self, index: QModelIndex) -> None:
        match = self.model.match_at(index.row())
        if match is not None:
            self.matchActivated.emit(match)

    def _format_txt(self) -> str:
        return "\n".join(
            f"X={m.die.x},Y={m.die.y},Bin={m.die.bin},Site={m.die.site},Shot={m.die.shot} | "
            f"[{m.test_header}] | {m.line_text}"
            for m in self.model.current_matches()
        )

    def _copy_all(self) -> None:
        QApplication.clipboard().setText(self._format_txt())

    def _export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export EFA CSV", "EFA_CatSite_Matches.csv", "CSV Files (*.csv);;All Files (*.*)"
        )
        if not path:
            return
        with Path(path).open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["X", "Y", "Bin", "Site", "Shot", "TestHeader", "MatchedLine"])
            for m in self.model.current_matches():
                writer.writerow(
                    [m.die.x, m.die.y, m.die.bin, m.die.site, m.die.shot, m.test_header, m.line_text]
                )

    def _save_txt(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save EFA TXT", "EFA_CatSite_Matches.TXT", "Text Files (*.txt);;All Files (*.*)"
        )
        if path:
            Path(path).write_text(self._format_txt() + "\n", encoding="utf-8")

    def done(self, result: int) -> None:
        super().done(result)
        self.deleteLater()

    def closeEvent(self, event: QCloseEvent) -> None:
        super().closeEvent(event)
        self.deleteLater()
