"""Keyword FA prompt, centered progress indicator, and clickable match-list dialogs."""

from __future__ import annotations

import csv
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Sequence

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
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
    QRadioButton,
    QScrollArea,
    QSplitter,
    QTableView,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from ..core.binspec import parse_bin_spec
from ..core.model import Die
from ..datalog.index import (
    ContextMatchMode,
    DieKeywordLineMatch,
    EfaLineMatch,
    KeywordContextFilter,
    KeywordLineMatch,
    WaferEfaScanResult,
    WaferKeywordScanResult,
    compile_wildcard_bytes,
)
from ..datalog.parametric import DEFAULT_AGGREGATE_KEYS_TEXT, apply_wildcard_keys
from ..ui_common.theme import DARK_THEME, ThemeTokens
from .qt_theme import build_qt_stylesheet, svg_qicon, svg_qpixmap
from .report_charts import _fmt_tick, _nice_ceil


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


def _format_context_combo_label(
    prev_hdr: str, cur_hdr: str, next_hdr: str, count: int
) -> str:
    """Format `(prev, cur, next)` header chain concisely for the result filter combo."""
    p = prev_hdr or "—"
    c = cur_hdr or "—"
    n = next_hdr or "—"
    return f"{p}  →  {c}  →  {n}  ({count:,})"


class KeywordFAPromptDialog(QDialog):
    """Keyword prompt supporting optional Site, Data Bin, and test-header context filters."""

    def __init__(
        self,
        *,
        title: str = "Keyword FA — Search Wafer",
        initial_keyword: str = "",
        show_scope_filters: bool = False,
        available_dies: Sequence[Die] = (),
        initial_site_spec: str = "",
        initial_bin_spec: str = "",
        show_context_filters: bool = True,
        initial_prev_header: str = "",
        initial_current_header: str = "",
        initial_next_header: str = "",
        initial_context_mode: ContextMatchMode = "between",
        initial_wildcard_enabled: bool = False,
        initial_wildcard_keys: str = DEFAULT_AGGREGATE_KEYS_TEXT,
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
        self._show_context_filters = show_context_filters
        self._syncing = False

        self.keyword: str = ""
        self.raw_keyword: str = ""
        self.wildcard_enabled: bool = initial_wildcard_enabled
        self.wildcard_keys: str = initial_wildcard_keys
        self.selected_sites: frozenset[int] | None = None
        self.selected_bins: frozenset[int] | None = None
        self.site_spec: str = ""
        self.bin_spec: str = ""
        self.scope_label: str = ""
        self.prev_header: str = ""
        self.current_header: str = ""
        self.next_header: str = ""
        self.context_mode: ContextMatchMode = initial_context_mode
        self.context_filter: KeywordContextFilter = KeywordContextFilter(mode=initial_context_mode)
        self.context_label: str = ""

        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setWindowTitle(title)
        self.setWindowIcon(svg_qicon("search_fa", theme=theme, size=20))
        if show_scope_filters and show_context_filters:
            self.resize(640, 470)
        elif show_context_filters:
            self.resize(600, 345)
        elif show_scope_filters:
            self.resize(560, 295)
        else:
            self.resize(480, 175)
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        label_w = 108

        row_kw = QHBoxLayout()
        lbl_kw = QLabel("Keyword:", self)
        if label_w:
            lbl_kw.setFixedWidth(label_w)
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

        def _add_wildcard_row() -> None:
            row_wc = QHBoxLayout()
            row_wc.setSpacing(6)
            lbl_wc = QLabel("Wildcard Keys:", self)
            lbl_wc.setFixedWidth(label_w)
            self.chk_wildcard = QCheckBox("Enable", self)
            self.chk_wildcard.setChecked(initial_wildcard_enabled)
            self.chk_wildcard.setToolTip(
                "Replace numeric / hex values after the specified keys with '*' wildcard"
            )
            self.wildcard_keys_edit = QLineEdit(initial_wildcard_keys, self)
            self.wildcard_keys_edit.setPlaceholderText("e.g. Row, Block, Start addr, DATA")
            self.wildcard_keys_edit.setToolTip(
                "Comma, slash, or semicolon separated keys whose following numeric / hex values become '*'"
            )
            self.btn_reset_wc_keys = QPushButton("Reset", self)
            self.btn_reset_wc_keys.setFixedHeight(26)
            self.btn_reset_wc_keys.setToolTip("Restore default wildcard keys")
            row_wc.addWidget(lbl_wc)
            row_wc.addWidget(self.chk_wildcard)
            row_wc.addWidget(self.wildcard_keys_edit, 1)
            row_wc.addWidget(self.btn_reset_wc_keys)
            layout.addLayout(row_wc)

            self.wc_preview_lbl = QLabel("", self)
            self.wc_preview_lbl.setWordWrap(True)
            self.wc_preview_lbl.setStyleSheet(
                f"font-family: Consolas, monospace; font-size: 8.5pt; color: {theme.accent}; "
                f"background: {theme.bg_surface_alt}; padding: 4px 6px; border-radius: 4px; border: none;"
            )
            layout.addWidget(self.wc_preview_lbl)

        if show_scope_filters:
            site_counts = Counter(d.site for d in self._available_dies if d.site > 0)
            bin_counts = Counter(d.bin for d in self._available_dies if d.bin is not None)
            site_items = [(s, f"Site {s} ({site_counts[s]:,} dies)") for s in sorted(site_counts)]
            bin_items = [(b, f"Bin {b} ({bin_counts[b]:,} dies)") for b in sorted(bin_counts)]

            row_site = QHBoxLayout()
            lbl_site = QLabel("Site:", self)
            lbl_site.setFixedWidth(label_w)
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
            lbl_bin.setFixedWidth(label_w)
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

            _add_wildcard_row()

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
        else:
            _add_wildcard_row()

        self.prev_hdr_edit: QLineEdit | None = None
        self.cur_hdr_edit: QLineEdit | None = None
        self.next_hdr_edit: QLineEdit | None = None
        self.rb_ctx_between: QRadioButton | None = None
        self.rb_ctx_adjacent: QRadioButton | None = None

        if show_context_filters:
            sep = QFrame(self)
            sep.setFrameShape(QFrame.Shape.HLine)
            sep.setFrameShadow(QFrame.Shadow.Sunken)
            layout.addWidget(sep)

            ctx_note = QLabel(
                "Test Header Context (Optional — paste #### header or partial test name):",
                self,
            )
            ctx_note.setObjectName("inspectorMeta")
            layout.addWidget(ctx_note)

            def _make_ctx_row(
                label_text: str, initial_val: str, placeholder: str, clear_tip: str
            ) -> QLineEdit:
                row = QHBoxLayout()
                lbl = QLabel(label_text, self)
                lbl.setFixedWidth(label_w)
                edit = QLineEdit(initial_val, self)
                edit.setPlaceholderText(placeholder)
                btn = QPushButton("", self)
                btn.setToolTip(clear_tip)
                btn.setIcon(svg_qicon("clear", theme=theme, size=15))
                btn.setIconSize(QSize(15, 15))
                btn.setFixedWidth(30)
                btn.clicked.connect(edit.clear)
                edit.returnPressed.connect(self._on_submit)
                row.addWidget(lbl)
                row.addWidget(edit, 1)
                row.addWidget(btn)
                layout.addLayout(row)
                return edit

            self.prev_hdr_edit = _make_ctx_row(
                "↑ Prev Header:",
                initial_prev_header,
                "e.g. 94. PI3B42 or ############ 94. PI3B42 test ############",
                "Clear Prev Header filter",
            )
            self.cur_hdr_edit = _make_ctx_row(
                "● Current Header:",
                initial_current_header,
                "e.g. 70. NX3B03 (enclosing test header of target line)",
                "Clear Current Header filter",
            )
            self.next_hdr_edit = _make_ctx_row(
                "↓ Next Header:",
                initial_next_header,
                "e.g. 44. Pulse_Red_Auto_Pre_PGM",
                "Clear Next Header filter",
            )

            mode_row = QHBoxLayout()
            lbl_mode = QLabel("Context Mode:", self)
            lbl_mode.setFixedWidth(label_w)
            self.rb_ctx_between = QRadioButton("Between (Prev … Next)", self)
            self.rb_ctx_between.setToolTip(
                "Match lines inside [Prev ... Next] even if intermediate test headers appear in between"
            )
            self.rb_ctx_adjacent = QRadioButton("Strict Adjacent (±1)", self)
            self.rb_ctx_adjacent.setToolTip(
                "Match only when Prev and Next are the immediately neighboring #### headers"
            )
            mode_grp = QButtonGroup(self)
            mode_grp.setExclusive(True)
            mode_grp.addButton(self.rb_ctx_between)
            mode_grp.addButton(self.rb_ctx_adjacent)
            if initial_context_mode == "adjacent":
                self.rb_ctx_adjacent.setChecked(True)
            else:
                self.rb_ctx_between.setChecked(True)
            mode_row.addWidget(lbl_mode)
            mode_row.addWidget(self.rb_ctx_between)
            mode_row.addWidget(self.rb_ctx_adjacent)
            mode_row.addStretch(1)
            layout.addLayout(mode_row)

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
        self.chk_wildcard.toggled.connect(self._refresh_wildcard_ui)
        self.wildcard_keys_edit.textChanged.connect(self._refresh_wildcard_ui)
        self.wildcard_keys_edit.returnPressed.connect(self._on_submit)
        self.kw_edit.textChanged.connect(self._refresh_wildcard_ui)
        self.btn_reset_wc_keys.clicked.connect(
            lambda: self.wildcard_keys_edit.setText(DEFAULT_AGGREGATE_KEYS_TEXT)
        )
        self._refresh_wildcard_ui()

    def _refresh_wildcard_ui(self) -> None:
        enabled = self.chk_wildcard.isChecked()
        self.wildcard_keys_edit.setEnabled(enabled)
        self.btn_reset_wc_keys.setEnabled(enabled)
        if not enabled:
            self.wc_preview_lbl.setVisible(False)
            return
        raw_kw = self.kw_edit.text().strip()
        wc_keys = self.wildcard_keys_edit.text()
        eff_kw = apply_wildcard_keys(raw_kw, wc_keys) if raw_kw else ""
        if not raw_kw:
            self.wc_preview_lbl.setText("Effective Pattern: (enter Keyword above)")
            self.wc_preview_lbl.setStyleSheet(
                f"font-family: Consolas, monospace; font-size: 8.5pt; color: {self._theme.text_muted}; "
                f"background: {self._theme.bg_surface_alt}; padding: 4px 6px; border-radius: 4px; border: none;"
            )
        elif eff_kw != raw_kw:
            self.wc_preview_lbl.setText(f"Effective Pattern: {eff_kw}")
            self.wc_preview_lbl.setStyleSheet(
                f"font-family: Consolas, monospace; font-size: 8.5pt; color: {self._theme.accent}; "
                f"background: {self._theme.bg_surface_alt}; padding: 4px 6px; border-radius: 4px; border: none;"
            )
        else:
            self.wc_preview_lbl.setText(f"Effective Pattern (no key matched): {eff_kw}")
            self.wc_preview_lbl.setStyleSheet(
                f"font-family: Consolas, monospace; font-size: 8.5pt; color: {self._theme.text_secondary}; "
                f"background: {self._theme.bg_surface_alt}; padding: 4px 6px; border-radius: 4px; border: none;"
            )
        self.wc_preview_lbl.setVisible(True)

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
        raw_kw = self.kw_edit.text().strip()
        if not raw_kw:
            QMessageBox.warning(self, self.windowTitle(), "Keyword cannot be empty.")
            return
        wc_on = self.chk_wildcard.isChecked()
        wc_keys = self.wildcard_keys_edit.text().strip()
        eff_kw = apply_wildcard_keys(raw_kw, wc_keys) if wc_on else raw_kw
        try:
            eff_kw.encode("latin-1")
        except UnicodeEncodeError:
            QMessageBox.warning(
                self,
                self.windowTitle(),
                "Keyword must contain only ASCII / Latin-1 characters.",
            )
            return
        if wc_on and ("*" in eff_kw or "?" in eff_kw):
            try:
                compile_wildcard_bytes(eff_kw, case_sensitive=False)
            except (UnicodeEncodeError, ValueError) as exc:
                QMessageBox.warning(
                    self, self.windowTitle(), f"Invalid Wildcard Pattern:\n{exc}"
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

        if self._show_context_filters:
            prev_hdr = self.prev_hdr_edit.text().strip() if self.prev_hdr_edit is not None else ""
            cur_hdr = self.cur_hdr_edit.text().strip() if self.cur_hdr_edit is not None else ""
            next_hdr = self.next_hdr_edit.text().strip() if self.next_hdr_edit is not None else ""
            for fld_name, val in (
                ("Prev Header", prev_hdr),
                ("Current Header", cur_hdr),
                ("Next Header", next_hdr),
            ):
                if val:
                    try:
                        val.encode("latin-1")
                    except UnicodeEncodeError:
                        QMessageBox.warning(
                            self,
                            self.windowTitle(),
                            f"{fld_name} must contain only ASCII / Latin-1 characters.",
                        )
                        return
            ctx_mode: ContextMatchMode = (
                "adjacent"
                if (self.rb_ctx_adjacent is not None and self.rb_ctx_adjacent.isChecked())
                else "between"
            )
            self.prev_header = prev_hdr
            self.current_header = cur_hdr
            self.next_header = next_hdr
            self.context_mode = ctx_mode
            self.context_filter = KeywordContextFilter(
                prev_header=prev_hdr,
                current_header=cur_hdr,
                next_header=next_hdr,
                mode=ctx_mode,
            )
            self.context_label = self.context_filter.summary_label()

        self.raw_keyword = raw_kw
        self.keyword = eff_kw
        self.wildcard_enabled = wc_on
        self.wildcard_keys = wc_keys
        self.accept()

    def apply_presets(
        self,
        *,
        keyword: str | None = None,
        prev_header: str | None = None,
        current_header: str | None = None,
        next_header: str | None = None,
        context_mode: ContextMatchMode | None = None,
        wildcard_enabled: bool | None = None,
        wildcard_keys: str | None = None,
    ) -> None:
        """Update prompt fields in-place when reusing an open non-modal prompt."""
        if keyword is not None:
            self.kw_edit.setText(keyword)
        if prev_header is not None and self.prev_hdr_edit is not None:
            self.prev_hdr_edit.setText(prev_header)
        if current_header is not None and self.cur_hdr_edit is not None:
            self.cur_hdr_edit.setText(current_header)
        if next_header is not None and self.next_hdr_edit is not None:
            self.next_hdr_edit.setText(next_header)
        if context_mode is not None:
            if context_mode == "adjacent" and self.rb_ctx_adjacent is not None:
                self.rb_ctx_adjacent.setChecked(True)
            elif self.rb_ctx_between is not None:
                self.rb_ctx_between.setChecked(True)
        if wildcard_keys is not None:
            self.wildcard_keys_edit.setText(wildcard_keys)
        if wildcard_enabled is not None:
            self.chk_wildcard.setChecked(wildcard_enabled)
        self._refresh_wildcard_ui()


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

        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setWindowModality(Qt.WindowModality.NonModal)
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


def _populate_context_combo(
    combo: QComboBox, triples: Iterable[tuple[str, str, str]]
) -> None:
    """Populate a context filter QComboBox with `(prev, cur, next)` counts."""
    counts = Counter(triples)
    total = sum(counts.values())
    combo.clear()
    combo.addItem(f"All Contexts ({total:,})", None)
    for (p, c, n), cnt in counts.most_common():
        combo.addItem(_format_context_combo_label(p, c, n, cnt), (p, c, n))


_DIE_MATCH_HEADERS: tuple[str, ...] = (
    "Line #",
    "Prev Header",
    "Current Header",
    "Next Header",
    "Matched Line",
)
_WAFER_MATCH_HEADERS: tuple[str, ...] = (
    "X, Y",
    "Bin",
    "Site",
    "Shot",
    "Prev Header",
    "Current Header",
    "Next Header",
    "Matched Line",
)


def _init_filter_col_combo(combo: QComboBox, headers: Sequence[str]) -> None:
    combo.addItem("All Columns", -1)
    for col_i, name in enumerate(headers):
        combo.addItem(name, col_i)
    combo.setCurrentIndex(0)


def _sync_filter_placeholder(combo: QComboBox, edit: QLineEdit) -> int:
    raw = combo.currentData()
    col_idx = int(raw) if raw is not None else -1
    if col_idx < 0:
        edit.setPlaceholderText("Filter all columns...")
    else:
        edit.setPlaceholderText(f"Filter {combo.currentText()}...")
    return col_idx


class _DieMatchesModel(QAbstractTableModel):
    """Virtual table model for single-die keyword line matches with test-header context."""

    def __init__(
        self,
        rows: Sequence[DieKeywordLineMatch | tuple[int, str]],
        theme: ThemeTokens,
    ) -> None:
        super().__init__()
        normalized: list[DieKeywordLineMatch] = []
        for item in rows:
            if isinstance(item, DieKeywordLineMatch):
                normalized.append(item)
            else:
                normalized.append(DieKeywordLineMatch(line_no=item[0], line_text=item[1]))
        self._all_rows: list[DieKeywordLineMatch] = normalized
        self._rows: list[DieKeywordLineMatch] = normalized
        self._theme = theme
        self._mono = QFont("Consolas", 10)
        self._filter_text: str = ""
        self._filter_ctx: tuple[str, str, str] | None = None
        self._filter_col: int = -1

    def set_filter(self, text: str) -> None:
        self.set_filters(text, self._filter_ctx, filter_col=self._filter_col)

    def _cell_text(self, r: DieKeywordLineMatch, col: int) -> str:
        if col == 0:
            return str(r.line_no)
        if col == 1:
            return r.prev_header
        if col == 2:
            return r.test_header
        if col == 3:
            return r.next_header
        return r.line_text

    def _row_matches_filter(self, r: DieKeywordLineMatch, needle: str) -> bool:
        if not needle:
            return True
        col_count = self.columnCount()
        if self._filter_col >= 0:
            if self._filter_col >= col_count:
                return False
            return needle in self._cell_text(r, self._filter_col).lower()
        return any(needle in self._cell_text(r, c).lower() for c in range(col_count))

    def set_filters(
        self,
        text: str,
        context_key: tuple[str, str, str] | None,
        filter_col: int | None = None,
    ) -> None:
        self._filter_text = text.strip().lower()
        self._filter_ctx = context_key
        if filter_col is not None:
            self._filter_col = filter_col
        needle = self._filter_text
        self.beginResetModel()
        if not needle and context_key is None:
            self._rows = self._all_rows
        else:
            filtered: list[DieKeywordLineMatch] = []
            for r in self._all_rows:
                if context_key is not None and (
                    r.prev_header,
                    r.test_header,
                    r.next_header,
                ) != context_key:
                    continue
                if not self._row_matches_filter(r, needle):
                    continue
                filtered.append(r)
            self._rows = filtered
        self.endResetModel()

    def line_no_at(self, row: int) -> int | None:
        if 0 <= row < len(self._rows):
            return self._rows[row].line_no
        return None

    def all_rows(self) -> list[DieKeywordLineMatch]:
        return self._rows

    def all_unfiltered_rows(self) -> list[DieKeywordLineMatch]:
        return self._all_rows

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(_DIE_MATCH_HEADERS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            if 0 <= section < len(_DIE_MATCH_HEADERS):
                return _DIE_MATCH_HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        r = self._rows[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self._cell_text(r, col)
        if role == Qt.ItemDataRole.ToolTipRole and col in (1, 2, 3, 4):
            val = (r.prev_header, r.test_header, r.next_header, r.line_text)[col - 1]
            return val or None
        if role == Qt.ItemDataRole.FontRole:
            return self._mono
        if role == Qt.ItemDataRole.TextAlignmentRole and col == 0:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == 0:
                return QColor(self._theme.accent)
            if col in (1, 3):
                return QColor(self._theme.text_secondary)
            if col == 2:
                return QColor(self._theme.accent)
        return None


class DieKeywordMatchesDialog(QDialog):
    """Popup listing every keyword-matching line for a single die; click jumps to line."""

    lineSelected = Signal(int)

    def __init__(
        self,
        die: Die,
        keyword: str,
        rows: Sequence[DieKeywordLineMatch | tuple[int, str]],
        *,
        context_label: str = "",
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._die = die
        self._keyword = keyword
        self._context_label = context_label
        self._theme = theme

        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        ctx_tag = f" [{context_label}]" if context_label else ""
        self.setWindowTitle(
            f"Keyword Matches — Die X:{die.x}, Y:{die.y} (Bin {die.bin}){ctx_tag} [{len(rows):,}]"
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowIcon(svg_qicon("search_fa", theme=theme, size=20))
        self.resize(1080, 520)
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        hdr = QHBoxLayout()
        self.summary_lbl = QLabel(
            f"Die ({die.x}, {die.y})  |  Keyword: '{keyword}'{ctx_tag}  |  {len(rows):,} matching line(s) — click any row to jump",
            self,
        )
        self.summary_lbl.setObjectName("inspectorMeta")
        hdr.addWidget(self.summary_lbl, 1)
        layout.addLayout(hdr)

        self.model = _DieMatchesModel(rows, theme)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        lbl_ctx = QLabel("Context:", self)
        self.context_combo = QComboBox(self)
        self.context_combo.setMinimumWidth(280)
        _populate_context_combo(
            self.context_combo,
            (
                (r.prev_header, r.test_header, r.next_header)
                for r in self.model.all_unfiltered_rows()
            ),
        )
        self.filter_col_combo = QComboBox(self)
        self.filter_col_combo.setFixedHeight(26)
        self.filter_col_combo.setMinimumWidth(138)
        self.filter_col_combo.setToolTip("Select which table column the filter text applies to")
        _init_filter_col_combo(self.filter_col_combo, _DIE_MATCH_HEADERS)
        self.filter_edit = QLineEdit(self)
        self.filter_edit.setFixedHeight(26)
        self.filter_edit.setFixedWidth(210)
        self.filter_edit.setClearButtonEnabled(True)
        _sync_filter_placeholder(self.filter_col_combo, self.filter_edit)
        filter_row.addWidget(lbl_ctx)
        filter_row.addWidget(self.context_combo, 1)
        filter_row.addWidget(QLabel("Filter:", self))
        filter_row.addWidget(self.filter_col_combo)
        filter_row.addWidget(self.filter_edit)
        layout.addLayout(filter_row)

        self.table = QTableView(self)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(22)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hh.resizeSection(0, 68)
        for col in (1, 2, 3):
            hh.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            hh.resizeSection(col, 150)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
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

        self.filter_edit.textChanged.connect(lambda _t: self._apply_filters())
        self.filter_col_combo.currentIndexChanged.connect(lambda _i: self._apply_filters())
        self.context_combo.currentIndexChanged.connect(lambda _i: self._apply_filters())
        self.table.clicked.connect(self._on_row_clicked)
        self.table.activated.connect(self._on_row_clicked)
        btn_copy.clicked.connect(self._copy_all)
        btn_save.clicked.connect(self._save_txt)
        btn_close.clicked.connect(self.close)

    def _apply_filters(self) -> None:
        raw_ctx = self.context_combo.currentData()
        ctx_key = raw_ctx if isinstance(raw_ctx, tuple) and len(raw_ctx) == 3 else None
        col_idx = _sync_filter_placeholder(self.filter_col_combo, self.filter_edit)
        self.model.set_filters(self.filter_edit.text(), ctx_key, filter_col=col_idx)
        ctx_tag = f" [{self._context_label}]" if self._context_label else ""
        self.summary_lbl.setText(
            f"Die ({self._die.x}, {self._die.y})  |  Keyword: '{self._keyword}'{ctx_tag}  |  "
            f"{self.model.rowCount():,} shown — click any row to jump"
        )

    def _on_filter_changed(self, text: str) -> None:
        self.filter_edit.setText(text)

    def _on_row_clicked(self, index: QModelIndex) -> None:
        line_no = self.model.line_no_at(index.row())
        if line_no is not None:
            self.lineSelected.emit(line_no)

    def _format_lines(self) -> str:
        out: list[str] = []
        for r in self.model.all_rows():
            if r.prev_header or r.test_header or r.next_header:
                out.append(
                    f"L{r.line_no} [{r.prev_header} | {r.test_header} | {r.next_header}]: {r.line_text}"
                )
            else:
                out.append(f"L{r.line_no}: {r.line_text}")
        return "\n".join(out)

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
    """Virtualized model for wafer-wide Keyword FA match rows with header context."""

    def __init__(self, matches: list[KeywordLineMatch], theme: ThemeTokens) -> None:
        super().__init__()
        self._all_matches = matches
        self._matches = matches
        self._theme = theme
        self._mono = QFont("Consolas", 10)
        self._filter_text: str = ""
        self._filter_ctx: tuple[str, str, str] | None = None
        self._filter_col: int = -1

    def set_filter(self, text: str) -> None:
        self.set_filters(text, self._filter_ctx, filter_col=self._filter_col)

    def _cell_text(self, m: KeywordLineMatch, col: int) -> str:
        d = m.die
        if col == 0:
            return f"{d.x}, {d.y}"
        if col == 1:
            return "" if d.bin is None else str(d.bin)
        if col == 2:
            return str(d.site)
        if col == 3:
            return str(d.shot)
        if col == 4:
            return m.prev_header
        if col == 5:
            return m.test_header
        if col == 6:
            return m.next_header
        return m.line_text

    def _match_passes_filter(self, m: KeywordLineMatch, needle: str) -> bool:
        if not needle:
            return True
        col_count = self.columnCount()
        d = m.die
        if self._filter_col >= 0:
            if self._filter_col >= col_count:
                return False
            if self._filter_col == 0:
                return needle in f"{d.x},{d.y}" or needle in f"{d.x}, {d.y}"
            return needle in self._cell_text(m, self._filter_col).lower()
        if needle in f"{d.x},{d.y}":
            return True
        return any(needle in self._cell_text(m, c).lower() for c in range(col_count))

    def set_filters(
        self,
        text: str,
        context_key: tuple[str, str, str] | None,
        filter_col: int | None = None,
    ) -> None:
        self._filter_text = text.strip().lower()
        self._filter_ctx = context_key
        if filter_col is not None:
            self._filter_col = filter_col
        needle = self._filter_text
        self.beginResetModel()
        if not needle and context_key is None:
            self._matches = self._all_matches
        else:
            filtered: list[KeywordLineMatch] = []
            for m in self._all_matches:
                if context_key is not None and (
                    m.prev_header,
                    m.test_header,
                    m.next_header,
                ) != context_key:
                    continue
                if not self._match_passes_filter(m, needle):
                    continue
                filtered.append(m)
            self._matches = filtered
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
        return 0 if parent.isValid() else len(_WAFER_MATCH_HEADERS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            if 0 <= section < len(_WAFER_MATCH_HEADERS):
                return _WAFER_MATCH_HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        m = self._matches[index.row()]
        d = m.die
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self._cell_text(m, col)
        if role == Qt.ItemDataRole.ToolTipRole and col in (4, 5, 6, 7):
            val = (m.prev_header, m.test_header, m.next_header, m.line_text)[col - 4]
            return val or None
        if role == Qt.ItemDataRole.FontRole:
            return self._mono
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (0, 1, 2, 3):
            return int(Qt.AlignmentFlag.AlignCenter)
        if role == Qt.ItemDataRole.ForegroundRole:
            if col in (0, 5):
                return QColor(self._theme.accent)
            if col == 1:
                return QColor(self._theme.pass_color if d.testresult == 1 else self._theme.fail_color)
            if col in (4, 6):
                return QColor(self._theme.text_secondary)
        return None


class WaferKeywordFAResultsDialog(QDialog):
    """Wafer-wide Keyword FA result window; clicking any row opens that die's datalog line."""

    matchActivated = Signal(object)

    def __init__(
        self,
        result: WaferKeywordScanResult,
        *,
        scope_label: str = "",
        context_label: str = "",
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._result = result
        self._scope_label = scope_label
        self._context_label = context_label
        self._theme = theme

        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        combined_scope = " | ".join(p for p in (scope_label, context_label) if p)
        scope_tag = f" [{combined_scope}]" if combined_scope else ""
        self._scope_tag = scope_tag
        self.setWindowTitle(
            f"Keyword FA — '{result.keyword}'{scope_tag} ({len(result.matches):,} matches in {result.matched_die_count:,} dies)"
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowIcon(svg_qicon("search_fa", theme=theme, size=20))
        self.resize(1220, 600)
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
        hdr.addWidget(self.summary_lbl, 1)
        layout.addLayout(hdr)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        lbl_ctx = QLabel("Context:", self)
        self.context_combo = QComboBox(self)
        self.context_combo.setMinimumWidth(300)
        _populate_context_combo(
            self.context_combo,
            ((m.prev_header, m.test_header, m.next_header) for m in result.matches),
        )
        self.filter_col_combo = QComboBox(self)
        self.filter_col_combo.setFixedHeight(26)
        self.filter_col_combo.setMinimumWidth(142)
        self.filter_col_combo.setToolTip("Select which table column the filter text applies to")
        _init_filter_col_combo(self.filter_col_combo, _WAFER_MATCH_HEADERS)
        self.filter_edit = QLineEdit(self)
        self.filter_edit.setFixedHeight(26)
        self.filter_edit.setFixedWidth(220)
        self.filter_edit.setClearButtonEnabled(True)
        _sync_filter_placeholder(self.filter_col_combo, self.filter_edit)
        filter_row.addWidget(lbl_ctx)
        filter_row.addWidget(self.context_combo, 1)
        filter_row.addWidget(QLabel("Filter:", self))
        filter_row.addWidget(self.filter_col_combo)
        filter_row.addWidget(self.filter_edit)
        layout.addLayout(filter_row)

        self.model = _WaferMatchesModel(result.matches, theme)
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
        for col in (4, 5, 6):
            hh.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            hh.resizeSection(col, 160)
        hh.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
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

        self.filter_edit.textChanged.connect(lambda _t: self._apply_filters())
        self.filter_col_combo.currentIndexChanged.connect(lambda _i: self._apply_filters())
        self.context_combo.currentIndexChanged.connect(lambda _i: self._apply_filters())
        self.table.clicked.connect(self._on_row_clicked)
        self.table.activated.connect(self._on_row_clicked)
        btn_copy.clicked.connect(self._copy_all)
        btn_csv.clicked.connect(self._export_csv)
        btn_save.clicked.connect(self._save_txt)
        btn_close.clicked.connect(self.close)

    def _apply_filters(self) -> None:
        raw_ctx = self.context_combo.currentData()
        ctx_key = raw_ctx if isinstance(raw_ctx, tuple) and len(raw_ctx) == 3 else None
        col_idx = _sync_filter_placeholder(self.filter_col_combo, self.filter_edit)
        self.model.set_filters(self.filter_edit.text(), ctx_key, filter_col=col_idx)
        self.summary_lbl.setText(
            f"Keyword: '{self._result.keyword}'{self._scope_tag}  |  "
            f"Showing {self.model.rowCount():,} / {len(self._result.matches):,} matches — click row to open die datalog"
        )

    def _on_filter_changed(self, text: str) -> None:
        self.filter_edit.setText(text)

    def _on_row_clicked(self, index: QModelIndex) -> None:
        match = self.model.match_at(index.row())
        if match is not None:
            self.matchActivated.emit(match)

    def _format_txt(self) -> str:
        out: list[str] = []
        for m in self.model.current_matches():
            base = f"X={m.die.x},Y={m.die.y},Bin={m.die.bin},Site={m.die.site},Shot={m.die.shot}"
            if m.prev_header or m.test_header or m.next_header:
                out.append(
                    f"{base},Ctx=[{m.prev_header} | {m.test_header} | {m.next_header}]: {m.line_text}"
                )
            else:
                out.append(f"{base}: {m.line_text}")
        return "\n".join(out)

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
            writer.writerow(
                [
                    "X",
                    "Y",
                    "Bin",
                    "Site",
                    "Shot",
                    "PrevHeader",
                    "CurrentHeader",
                    "NextHeader",
                    "MatchedLine",
                ]
            )
            for m in self.model.current_matches():
                writer.writerow(
                    [
                        m.die.x,
                        m.die.y,
                        m.die.bin,
                        m.die.site,
                        m.die.shot,
                        m.prev_header,
                        m.test_header,
                        m.next_header,
                        m.line_text,
                    ]
                )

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


_EFA_HASH_INNER_RE = re.compile(r"#+\s*([^#\r\n]+?)\s*#+")
_WS_RUN_RE = re.compile(r"\s+")
_LEADING_NUM_RE = re.compile(r"^(\d+)\s*\.")


def extract_efa_header_label(raw_header: str) -> str:
    """Extract clean `*. *` text from a `### ... ###` EFA test header (without `#`)."""
    m = _EFA_HASH_INNER_RE.search(raw_header)
    inner = m.group(1) if m else raw_header.strip(" #\t\r\n")
    cleaned = _WS_RUN_RE.sub(" ", inner).strip(" #\t\r\n")
    return cleaned if cleaned else "(No Header)"


def compute_efa_header_counts(
    matches: Sequence[EfaLineMatch],
) -> list[tuple[str, int, float]]:
    """Count clean test headers across `matches`, sorted by frequency descending."""
    total = len(matches)
    if total == 0:
        return []
    counts = Counter(extract_efa_header_label(m.test_header) for m in matches)

    def _sort_key(item: tuple[str, int]) -> tuple[int, int, str]:
        label, cnt = item
        num_m = _LEADING_NUM_RE.match(label)
        num = int(num_m.group(1)) if num_m else 10**9
        return (-cnt, num, label)

    ordered = sorted(counts.items(), key=_sort_key)
    return [(label, cnt, cnt * 100.0 / total) for label, cnt in ordered]


class _EfaHeaderHistogramCanvas(QWidget):
    """QPainter histogram counting EFA Test Headers with vertical X-axis labels."""

    barHovered = Signal(object)
    headerClicked = Signal(str)

    MARGIN_LEFT = 60
    MARGIN_TOP = 26
    MARGIN_RIGHT = 20

    def __init__(
        self,
        *,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._theme = theme
        self._items: list[tuple[str, int, float]] = []
        self._total_hits = 0
        self._margin_bottom = 120
        self._hovered_idx: int | None = None
        self._selected_label: str | None = None
        self.setMouseTracking(True)

    def set_data(self, items: list[tuple[str, int, float]], total_hits: int) -> None:
        self._items = items
        self._total_hits = total_hits
        self._hovered_idx = None
        fm = QFontMetrics(QFont("Consolas", 8))
        max_lbl_w = max((fm.horizontalAdvance(lbl) for lbl, _c, _p in items), default=80)
        self._margin_bottom = max(110, min(220, max_lbl_w + 18))
        min_w = max(640, self.MARGIN_LEFT + self.MARGIN_RIGHT + len(items) * 44)
        min_h = max(240, self.MARGIN_TOP + 110 + self._margin_bottom)
        self.setMinimumSize(min_w, min_h)
        self.updateGeometry()
        self.update()

    def set_selected_header(self, label: str | None) -> None:
        if self._selected_label != label:
            self._selected_label = label
            self.update()

    def _bar_rects(self) -> list[tuple[QRectF, str, int, float]]:
        n = len(self._items)
        if n == 0:
            return []
        plot_w = max(1.0, float(self.width() - self.MARGIN_LEFT - self.MARGIN_RIGHT))
        plot_h = max(1.0, float(self.height() - self.MARGIN_TOP - self._margin_bottom))
        baseline_y = float(self.MARGIN_TOP) + plot_h
        max_cnt = max(cnt for _lbl, cnt, _pct in self._items)
        y_ceil = max(1, _nice_ceil(max_cnt))

        step = plot_w / n
        bar_w = max(12.0, min(52.0, step * 0.60))
        out: list[tuple[QRectF, str, int, float]] = []
        for idx, (label, cnt, pct) in enumerate(self._items):
            frac = cnt / y_ceil if cnt > 0 else 0.0
            h = max(2.0 if cnt > 0 else 0.0, plot_h * min(1.0, frac))
            cx = self.MARGIN_LEFT + step * (idx + 0.5)
            rect = QRectF(cx - bar_w * 0.5, baseline_y - h, bar_w, h)
            out.append((rect, label, cnt, pct))
        return out

    def bar_at_pos(self, pos: QPoint) -> tuple[int, tuple[str, int, float]] | None:
        baseline_y = self.height() - self._margin_bottom
        for idx, (rect, label, cnt, pct) in enumerate(self._bar_rects()):
            hit = QRectF(
                rect.left() - 6.0,
                self.MARGIN_TOP,
                rect.width() + 12.0,
                baseline_y - self.MARGIN_TOP + self._margin_bottom - 6.0,
            )
            if hit.contains(pos.x(), pos.y()):
                return idx, (label, cnt, pct)
        return None

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(event.rect(), QColor(self._theme.bg_surface))

        if not self._items:
            p.setPen(QColor(self._theme.text_muted))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(
                self.rect(), Qt.AlignmentFlag.AlignCenter, "No test headers found."
            )
            p.end()
            return

        plot_w = max(1, self.width() - self.MARGIN_LEFT - self.MARGIN_RIGHT)
        plot_h = max(1, self.height() - self.MARGIN_TOP - self._margin_bottom)
        baseline_y = self.MARGIN_TOP + plot_h
        max_cnt = max(cnt for _lbl, cnt, _pct in self._items)
        y_ceil = max(1, _nice_ceil(max_cnt))

        # Horizontal gridlines & Y ticks
        p.setFont(QFont("Consolas", 9))
        grid_pen = QPen(QColor(self._theme.border))
        grid_pen.setStyle(Qt.PenStyle.DashLine)
        label_color = QColor(self._theme.text_secondary)
        for step_idx in range(5):
            val = round(y_ceil * step_idx / 4)
            y = baseline_y - plot_h * (step_idx / 4)
            p.setPen(grid_pen)
            p.drawLine(self.MARGIN_LEFT, round(y), self.MARGIN_LEFT + plot_w, round(y))
            p.setPen(label_color)
            p.drawText(
                QRectF(4.0, y - 10.0, self.MARGIN_LEFT - 10.0, 20.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                _fmt_tick(val),
            )

        # Axes
        p.setPen(QPen(QColor(self._theme.border), 1.5))
        p.drawLine(self.MARGIN_LEFT, self.MARGIN_TOP, self.MARGIN_LEFT, baseline_y)
        p.drawLine(self.MARGIN_LEFT, baseline_y, self.MARGIN_LEFT + plot_w, baseline_y)

        # Bars + counts + vertical X-axis labels
        val_font = QFont("Consolas", 8, QFont.Weight.DemiBold)
        x_font = QFont("Consolas", 8)
        x_fm = QFontMetrics(x_font)
        max_text_px = max(40.0, float(self._margin_bottom - 12))
        base_fill = QColor(self._theme.warn_color)
        sel_fill = QColor(self._theme.accent)

        for idx, (rect, label, cnt, _pct) in enumerate(self._bar_rects()):
            hovered = idx == self._hovered_idx
            selected = label == self._selected_label
            fill = sel_fill if selected else base_fill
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
                if hovered or selected:
                    p.setPen(QPen(QColor(self._theme.accent), 2.0))
                    p.drawPath(path)
            else:
                p.fillRect(rect, fill)
                if hovered or selected:
                    p.setPen(QPen(QColor(self._theme.accent), 2.0))
                    p.drawRect(rect)

            p.setFont(val_font)
            p.setPen(QColor(self._theme.text_primary))
            p.drawText(
                QRectF(rect.center().x() - 28.0, max(2.0, rect.top() - 18.0), 56.0, 16.0),
                Qt.AlignmentFlag.AlignCenter,
                f"{cnt:,}",
            )

            # Vertical X-axis label rotated +90 deg downward from baseline
            elided = x_fm.elidedText(label, Qt.TextElideMode.ElideRight, int(max_text_px))
            p.save()
            p.translate(rect.center().x(), baseline_y + 6.0)
            p.rotate(90.0)
            p.setFont(x_font)
            p.setPen(
                QColor(
                    self._theme.accent
                    if (hovered or selected)
                    else self._theme.text_primary
                )
            )
            p.drawText(
                QRectF(0.0, -10.0, max_text_px, 20.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                elided,
            )
            p.restore()
        p.end()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        hit = self.bar_at_pos(event.position().toPoint())
        new_idx = hit[0] if hit is not None else None
        if new_idx != self._hovered_idx:
            self._hovered_idx = new_idx
            self.update()
        if hit is not None:
            _idx, payload = hit
            label, cnt, pct = payload
            self.barHovered.emit(payload)
            QToolTip.showText(
                event.globalPosition().toPoint(),
                f"{label}\nCount: {cnt:,} ({pct:.1f}%)",
                self,
            )
        else:
            self.barHovered.emit(None)
            QToolTip.hideText()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            hit = self.bar_at_pos(event.position().toPoint())
            if hit is not None:
                _idx, (label, _cnt, _pct) = hit
                self.headerClicked.emit(label)
        super().mousePressEvent(event)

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
        self._header_counts = compute_efa_header_counts(result.matches)
        self._header_label_set = {lbl for lbl, _c, _p in self._header_counts}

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
        self.resize(1180, 760)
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

        self.splitter = QSplitter(Qt.Orientation.Vertical, self)

        # Top pane: Test Header Histogram (vertical X-axis labels without '#')
        self.histogram_frame = QFrame(self.splitter)
        self.histogram_frame.setObjectName("Card")
        hist_lay = QVBoxLayout(self.histogram_frame)
        hist_lay.setContentsMargins(10, 8, 10, 8)
        hist_lay.setSpacing(6)

        hist_hdr = QHBoxLayout()
        self.hist_title_lbl = QLabel(
            f"Test Header Histogram ({len(self._header_counts):,} unique headers)",
            self.histogram_frame,
        )
        self.hist_title_lbl.setStyleSheet(
            f"font-size: 9.5pt; font-weight: 700; color: {theme.text_primary}; border: none;"
        )
        self._default_hist_hint = "Hover bar for detail; click bar to filter table"
        self.hist_hover_lbl = QLabel(self._default_hist_hint, self.histogram_frame)
        self.hist_hover_lbl.setObjectName("inspectorMeta")
        self.hist_hover_lbl.setStyleSheet(
            f"font-size: 8.5pt; color: {theme.text_secondary}; border: none;"
        )
        self.btn_save_chart = QPushButton("Save Chart .PNG", self.histogram_frame)
        self.btn_save_chart.setIcon(svg_qicon("save", theme=theme, size=15))
        self.btn_save_chart.setIconSize(QSize(15, 15))
        hist_hdr.addWidget(self.hist_title_lbl)
        hist_hdr.addSpacing(10)
        hist_hdr.addWidget(self.hist_hover_lbl, 1)
        hist_hdr.addWidget(self.btn_save_chart)
        hist_lay.addLayout(hist_hdr)

        self.histogram_canvas = _EfaHeaderHistogramCanvas(
            theme=theme, parent=self.histogram_frame
        )
        self.histogram_canvas.set_data(self._header_counts, len(result.matches))
        self.histogram_scroll = QScrollArea(self.histogram_frame)
        self.histogram_scroll.setWidgetResizable(True)
        self.histogram_scroll.setWidget(self.histogram_canvas)
        hist_lay.addWidget(self.histogram_scroll, 1)

        # Bottom pane: Detailed EFA table
        self.model = _EfaMatchesModel(result.matches, theme)
        self.table = QTableView(self.splitter)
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
        self.splitter.setSizes([330, 340])
        layout.addWidget(self.splitter, 1)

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
        self.histogram_canvas.barHovered.connect(self._on_histogram_hovered)
        self.histogram_canvas.headerClicked.connect(self._on_histogram_header_clicked)
        self.btn_save_chart.clicked.connect(self._save_chart_png)
        self.table.clicked.connect(self._on_row_clicked)
        self.table.activated.connect(self._on_row_clicked)
        btn_copy.clicked.connect(self._copy_all)
        btn_csv.clicked.connect(self._export_csv)
        btn_save.clicked.connect(self._save_txt)
        btn_close.clicked.connect(self.close)

    def _on_histogram_hovered(self, payload: object) -> None:
        if payload is None:
            self.hist_hover_lbl.setText(self._default_hist_hint)
            return
        label, cnt, pct = payload  # type: ignore[misc]
        self.hist_hover_lbl.setText(f"{label}  —  {cnt:,} hits ({pct:.1f}%)")

    def _on_histogram_header_clicked(self, label: str) -> None:
        if self.filter_edit.text().strip() == label:
            self.filter_edit.clear()
        else:
            self.filter_edit.setText(label)

    def _save_chart_png(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Test Header Histogram PNG",
            "EFA_TestHeader_Histogram.png",
            "PNG Images (*.png);;All Files (*.*)",
        )
        if not path:
            return
        pix = self.histogram_canvas.render_to_pixmap()
        pix.save(path, "PNG")

    def _on_filter_changed(self, text: str) -> None:
        self.model.set_filter(text)
        needle = text.strip()
        self.histogram_canvas.set_selected_header(
            needle if needle in self._header_label_set else None
        )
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
