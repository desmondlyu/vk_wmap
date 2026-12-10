"""Main PySide6 application window with semiconductor ATE UI layout."""

from __future__ import annotations

import os
import sys
import threading
from collections import Counter
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QProcess, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.binspec import parse_bin_spec
from ..core.model import BinType, Die, RangeMode, WaferMap
from ..datalog.index import (
    ContextMatchMode,
    DatalogStore,
    EfaLineMatch,
    KeywordContextFilter,
    KeywordLineMatch,
    WaferEfaScanResult,
    WaferKeywordScanResult,
    compile_wildcard_bytes,
)
from ..datalog.parametric import (
    DEFAULT_AGGREGATE_KEYS_TEXT,
    WaferParamScanResult,
    parse_numeric_fields,
)
from ..datalog.repair import DieRepairInfo, WaferRepairScanResult
from ..parsers.registry import load_wafer_map
from ..reports.csv_export import write_csv_map
from ..reports.naming import default_csv_name
from ..settings import AppSettings
from ..ui_common.theme import DARK_THEME, LIGHT_THEME, ThemeTokens, compute_wafer_kpis
from ..updater import UpdateCheckResult, check_latest_release, is_frozen_build
from .about_dialog import AboutMeDialog
from .bin_filter import BinFilterDialog
from .color_repaint_dialog import ColorRepaintDialog
from .datalog_view import DatalogDialog
from .keyword_dialog import KeywordDialog
from .keyword_fa_dialogs import (
    CenteredProgressDialog,
    EfaResultsDialog,
    KeywordFAPromptDialog,
    WaferKeywordFAResultsDialog,
    _MultiSelectDropdown,
    filter_dies_by_site_and_bin,
)
from .param_analysis_dialog import ParamAnalysisDialog, ParamExtractConfirmDialog
from .qt_theme import build_qt_stylesheet, svg_qicon, svg_qpixmap
from .repair_info_dialog import RepairInfoDialog
from .report_charts import BinHistogramDialog, PerSiteHeatmapDialog
from .update_dialog import UpdateDialog
from .wafer_list import WaferListDialog
from .wafer_view import WaferMapWidget


class _TaskSignals(QObject):
    """Cross-thread signals for non-blocking datalog/export workers."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(str)


class _FATaskSignals(QObject):
    """Cross-thread signals for site-level Keyword FA scanning."""

    progress = Signal(int, int, int)
    finished = Signal(object)
    failed = Signal(str)


class _UpdateCheckSignals(QObject):
    """Cross-thread signal delivering background release-check results."""

    done = Signal(object, bool)


class MainWindow(QMainWindow):
    """Primary VK_WMap PySide6 window with semiconductor ATE styling."""

    def __init__(self, initial_file: Path | None = None, mode: RangeMode = "compat") -> None:
        super().__init__()
        self._settings = AppSettings.load()
        self._mode: RangeMode = mode
        self._wm: WaferMap | None = None
        self._dlog_store: DatalogStore | None = None
        self._theme: ThemeTokens = DARK_THEME
        self._themed_icons: list[tuple[object, str, int]] = []
        self._themed_accent_icons: list[tuple[QPushButton, str, int]] = []
        self._closing = False
        self._shutdown_event = threading.Event()
        self._task_cancel_event = threading.Event()
        self._active_worker: threading.Thread | None = None
        self._update_check_worker: threading.Thread | None = None
        self._busy = False
        self._inspected_coord: tuple[int, int] | None = None
        self._datalog_dialogs: dict[tuple[int, int, int, int], DatalogDialog] = {}
        self._fa_dialogs: list[QDialog] = []
        self._fa_prompt_dlg: KeywordFAPromptDialog | None = None
        self._last_fa_keyword: str = ""
        self._last_fa_site_spec: str = ""
        self._last_fa_bin_spec: str = ""
        self._last_fa_prev_header: str = ""
        self._last_fa_current_header: str = ""
        self._last_fa_next_header: str = ""
        self._last_fa_context_mode: ContextMatchMode = "between"
        self._last_fa_wildcard_enabled: bool = False
        self._last_fa_wildcard_keys: str = DEFAULT_AGGREGATE_KEYS_TEXT
        self._efa_syncing = False
        self._efa_pair_counts: Counter[tuple[int, int | None]] = Counter()
        self._efa_visible_dies: list[Die] = []
        self._progress_dlg: CenteredProgressDialog | None = None

        self.setWindowTitle("VK_WMap — ATE Wafer Analysis")
        self.resize(1180, 720)
        self.setMinimumSize(900, 560)
        self.setAcceptDrops(True)

        self._build_ui()
        self._build_menus()
        self._apply_theme()
        self._update_kpis()
        self._update_inspector(None, None, None)
        self._update_status()

        if initial_file is not None:
            self.open_file(initial_file)
        QTimer.singleShot(1500, self._start_startup_update_check)

    def _is_shutting_down(self) -> bool:
        return self._closing or self._shutdown_event.is_set()

    def _is_cancelled(self) -> bool:
        return self._is_shutting_down() or self._task_cancel_event.is_set()

    def _make_btn(
        self,
        text: str,
        icon_name: str,
        parent: QWidget,
        slot: Callable[[], None],
        *,
        tooltip: str = "",
        accent: bool = False,
        icon_size: int = 16,
    ) -> QPushButton:
        btn = QPushButton(text, parent)
        btn.setIconSize(QSize(icon_size, icon_size))
        if tooltip:
            btn.setToolTip(tooltip)
        if accent:
            btn.setProperty("accent", "true")
            self._themed_accent_icons.append((btn, icon_name, icon_size))
        else:
            self._themed_icons.append((btn, icon_name, icon_size))
        btn.clicked.connect(lambda _checked=False, fn=slot: fn())
        return btn

    def _make_kpi_chip(
        self,
        parent: QWidget,
        label_text: str,
        *,
        clickable: bool = False,
    ) -> tuple[QFrame | QPushButton, QLabel]:
        if clickable:
            container: QFrame | QPushButton = QPushButton("", parent)
            container.setObjectName("kpiCompatBtn")
            container.setCursor(Qt.CursorShape.PointingHandCursor)
            container.setToolTip("Toggle compat / full grid mode")
        else:
            container = QFrame(parent)
            container.setObjectName("kpiChip")
        lay = QVBoxLayout(container)
        lay.setContentsMargins(10, 4, 10, 4)
        lay.setSpacing(1)
        lbl = QLabel(label_text, container)
        lbl.setObjectName("kpiLabel")
        val = QLabel("--", container)
        val.setObjectName("kpiValue")
        lay.addWidget(lbl)
        lay.addWidget(val)
        container.setMinimumWidth(74)
        container.setFixedHeight(44)
        return container, val

    def _make_side_card(self, title: str, parent: QWidget) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame(parent)
        card.setObjectName("sideCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(10, 7, 10, 8)
        lay.setSpacing(5)
        hdr = QLabel(title, card)
        hdr.setObjectName("cardTitle")
        lay.addWidget(hdr)
        return card, lay

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 1. Semiconductor Brand & KPI Header Bar
        header_bar = QFrame(central)
        header_bar.setObjectName("headerBar")
        header_lay = QHBoxLayout(header_bar)
        header_lay.setContentsMargins(14, 8, 14, 8)
        header_lay.setSpacing(12)

        self.brand_icon_lbl = QLabel(header_bar)
        self.brand_icon_lbl.setFixedSize(28, 28)
        self.brand_icon_lbl.setStyleSheet("background: transparent;")
        header_lay.addWidget(self.brand_icon_lbl)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        lbl_title = QLabel("VK_WMap", header_bar)
        lbl_title.setObjectName("brandTitle")
        lbl_badge = QLabel("ATE WAFER ANALYSIS", header_bar)
        lbl_badge.setObjectName("brandBadge")
        title_row.addWidget(lbl_title)
        title_row.addWidget(lbl_badge)
        title_row.addStretch(1)
        self.header_sub_lbl = QLabel(
            "No wafer loaded — Open a .wmd file or drag & drop", header_bar
        )
        self.header_sub_lbl.setObjectName("brandSub")
        title_col.addLayout(title_row)
        title_col.addWidget(self.header_sub_lbl)
        header_lay.addLayout(title_col, 1)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(8)
        chip_vis, self.kpi_visible_val = self._make_kpi_chip(header_bar, "VISIBLE")
        chip_pass, self.kpi_pass_val = self._make_kpi_chip(header_bar, "PASS")
        chip_fail, self.kpi_fail_val = self._make_kpi_chip(header_bar, "FAIL")
        chip_yield, self.kpi_yield_val = self._make_kpi_chip(header_bar, "YIELD")
        self.kpi_compat_btn, self.kpi_compat_val = self._make_kpi_chip(
            header_bar, "COMPAT EXCL.", clickable=True
        )
        assert isinstance(self.kpi_compat_btn, QPushButton)
        self.kpi_compat_btn.setMinimumWidth(88)
        self.kpi_compat_btn.clicked.connect(
            lambda: self.set_mode("full" if self._mode == "compat" else "compat")
        )
        for w in (chip_vis, chip_pass, chip_fail, chip_yield, self.kpi_compat_btn):
            kpi_row.addWidget(w)

        self.btn_theme = QPushButton("Light", header_bar)
        self.btn_theme.setFixedHeight(44)
        self.btn_theme.setIconSize(QSize(16, 16))
        self.btn_theme.setToolTip("Toggle Dark / Light Theme")
        self.btn_theme.clicked.connect(self.toggle_theme)
        kpi_row.addWidget(self.btn_theme)
        header_lay.addLayout(kpi_row)
        root.addWidget(header_bar)

        # 2. SVG Icon Action Toolbar
        toolbar = QFrame(central)
        toolbar.setObjectName("actionToolbar")
        tb_lay = QHBoxLayout(toolbar)
        tb_lay.setContentsMargins(14, 6, 14, 6)
        tb_lay.setSpacing(6)

        self.btn_open = self._make_btn("Open", "open", toolbar, self.action_open, accent=True)
        self.btn_wafers = self._make_btn("Wafers", "wafers", toolbar, self.action_wafers)
        self.btn_reload = self._make_btn("Reload", "reload", toolbar, self.action_reload)

        divider = QFrame(toolbar)
        divider.setObjectName("toolbarDivider")
        divider.setFixedSize(1, 22)

        self.btn_zoom_all = self._make_btn(
            "*",
            "zoom_all",
            toolbar,
            lambda: self.wafer_view.zoom_all(),
            tooltip="Show All (*)",
        )
        self.btn_zoom_in = self._make_btn(
            "+",
            "zoom_in",
            toolbar,
            lambda: self.wafer_view.zoom_in(),
            tooltip="Zoom In (+)",
        )
        self.btn_zoom_out = self._make_btn(
            "-",
            "zoom_out",
            toolbar,
            lambda: self.wafer_view.zoom_out(),
            tooltip="Zoom Out (-)",
        )

        divider2 = QFrame(toolbar)
        divider2.setObjectName("toolbarDivider")
        divider2.setFixedSize(1, 22)

        self.btn_count = self._make_btn("Count", "count", toolbar, self.action_count)
        self.btn_bin_report = self._make_btn(
            "Bin Report",
            "bin_report",
            toolbar,
            self.action_bin_report,
            tooltip="Show Bin Summary Histogram",
        )
        self.btn_bin_per_site = self._make_btn(
            "Per Site",
            "bin_per_site",
            toolbar,
            self.action_bin_report_site,
            tooltip="Show Bin Summary per Site Heatmap",
        )
        self.btn_export_csv = self._make_btn(
            "CSV", "export_csv", toolbar, self.action_export_csv
        )
        self.btn_repair_info = self._make_btn(
            "Repair Info",
            "repair_info",
            toolbar,
            self.action_repair_info,
            tooltip="Scan wafer-wide Die Repair Info (rblk_cam_used_no, RBLK & ReadBack_CAM)",
        )
        self.btn_keyword_fa = self._make_btn(
            "Keyword FA",
            "search_fa",
            toolbar,
            self.action_keyword_fa,
            tooltip="Search keyword across all dies & list matching lines",
        )

        for w in (
            self.btn_open,
            self.btn_wafers,
            self.btn_reload,
            divider,
            self.btn_zoom_all,
            self.btn_zoom_in,
            self.btn_zoom_out,
            divider2,
            self.btn_count,
            self.btn_bin_report,
            self.btn_bin_per_site,
            self.btn_export_csv,
            self.btn_repair_info,
            self.btn_keyword_fa,
        ):
            if isinstance(w, QPushButton):
                w.setFixedHeight(30)
            tb_lay.addWidget(w)
        for zb in (self.btn_zoom_all, self.btn_zoom_in, self.btn_zoom_out):
            zb.setMinimumWidth(0)
            zb.setFixedWidth(44)
        tb_lay.addStretch(1)
        root.addWidget(toolbar)

        # 3. Main Content Split (Wafer Canvas Left + Non-Scrolling Side Panel Right)
        body_row = QHBoxLayout()
        body_row.setContentsMargins(0, 0, 0, 0)
        body_row.setSpacing(0)

        left_wrap = QWidget(central)
        left_lay = QVBoxLayout(left_wrap)
        left_lay.setContentsMargins(8, 8, 8, 8)
        left_lay.setSpacing(0)

        canvas_frame = QFrame(left_wrap)
        canvas_frame.setObjectName("canvasFrame")
        canvas_lay = QVBoxLayout(canvas_frame)
        canvas_lay.setContentsMargins(2, 2, 2, 2)
        self.wafer_view = WaferMapWidget(canvas_frame)
        self.wafer_view.dieHovered.connect(self._on_die_hovered)
        self.wafer_view.dieSelected.connect(self._on_die_selected)
        self.wafer_view.dieActivated.connect(self._on_die_activated)
        self.wafer_view.binTypeChanged.connect(self._on_view_bin_type_changed)
        self.wafer_view.requestKeywordScan.connect(self.action_keyword_in_datalog)
        canvas_lay.addWidget(self.wafer_view)
        left_lay.addWidget(canvas_frame, 1)
        body_row.addWidget(left_wrap, 1)

        right_panel = QFrame(central)
        right_panel.setObjectName("rightPanel")
        right_panel.setFixedWidth(276)
        pv = QVBoxLayout(right_panel)
        pv.setContentsMargins(8, 6, 8, 6)
        pv.setSpacing(6)
        scroll_body = right_panel

        # Card 1: Die Inspector
        insp_card, insp_lay = self._make_side_card("DIE INSPECTOR", scroll_body)

        def _kv_row(key_text: str, val_obj_name: str = "inspectorVal") -> QLabel:
            row = QHBoxLayout()
            k = QLabel(key_text, insp_card)
            k.setObjectName("inspectorKey")
            v = QLabel("--", insp_card)
            v.setObjectName(val_obj_name)
            v.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(k)
            row.addStretch(1)
            row.addWidget(v)
            insp_lay.addLayout(row)
            return v

        self.inspector_xy_lbl = _kv_row("X, Y")
        self.inspector_val_lbl = _kv_row("Value")
        self.inspector_res_lbl = _kv_row("Result")
        self.inspector_site_lbl = QLabel("Site --  |  SysDUT --", insp_card)
        self.inspector_site_lbl.setObjectName("inspectorMeta")
        self.inspector_shot_lbl = QLabel("Shot --  |  Seq --", insp_card)
        self.inspector_shot_lbl.setObjectName("inspectorMeta")
        insp_lay.addWidget(self.inspector_site_lbl)
        insp_lay.addWidget(self.inspector_shot_lbl)

        self.btn_open_datalog = self._make_btn(
            "Open Datalog",
            "export_html_log",
            insp_card,
            self.action_open_selected_datalog,
            tooltip="Open datalog for selected die",
        )
        self.btn_open_datalog.setMinimumWidth(0)
        self.btn_open_datalog.setFixedHeight(30)
        insp_lay.addWidget(self.btn_open_datalog)
        pv.addWidget(insp_card)

        # Card 2.5: EFA by Cat / Site
        efa_card, efa_lay = self._make_side_card("EFA BY CAT / SITE", scroll_body)

        efa_bin_row = QHBoxLayout()
        efa_bin_row.setSpacing(4)
        self.efa_bin_dropdown = _MultiSelectDropdown(
            [], placeholder="Cat/Bin", button_width=90, theme=self._theme, parent=efa_card
        )
        self.efa_bin_edit = QLineEdit("", efa_card)
        self.efa_bin_edit.setPlaceholderText("e.g. 14,96")
        self.efa_bin_edit.setFixedHeight(28)
        btn_clr_efa_bin = QPushButton("", efa_card)
        btn_clr_efa_bin.setIcon(svg_qicon("clear", theme=self._theme, size=14))
        btn_clr_efa_bin.setIconSize(QSize(14, 14))
        btn_clr_efa_bin.setFixedSize(26, 28)
        btn_clr_efa_bin.setToolTip("Clear Cat/Bin filter")
        btn_clr_efa_bin.clicked.connect(self.efa_bin_edit.clear)
        efa_bin_row.addWidget(self.efa_bin_dropdown)
        efa_bin_row.addWidget(self.efa_bin_edit, 1)
        efa_bin_row.addWidget(btn_clr_efa_bin)
        efa_lay.addLayout(efa_bin_row)

        efa_site_row = QHBoxLayout()
        efa_site_row.setSpacing(4)
        self.efa_site_dropdown = _MultiSelectDropdown(
            [], placeholder="Site", button_width=90, theme=self._theme, parent=efa_card
        )
        self.efa_site_edit = QLineEdit("", efa_card)
        self.efa_site_edit.setPlaceholderText("e.g. 1-4")
        self.efa_site_edit.setFixedHeight(28)
        btn_clr_efa_site = QPushButton("", efa_card)
        btn_clr_efa_site.setIcon(svg_qicon("clear", theme=self._theme, size=14))
        btn_clr_efa_site.setIconSize(QSize(14, 14))
        btn_clr_efa_site.setFixedSize(26, 28)
        btn_clr_efa_site.setToolTip("Clear Site filter")
        btn_clr_efa_site.clicked.connect(self.efa_site_edit.clear)
        efa_site_row.addWidget(self.efa_site_dropdown)
        efa_site_row.addWidget(self.efa_site_edit, 1)
        efa_site_row.addWidget(btn_clr_efa_site)
        efa_lay.addLayout(efa_site_row)

        efa_kw_row = QHBoxLayout()
        efa_kw_row.setSpacing(6)
        efa_kw_lbl = QLabel("Key:", efa_card)
        efa_kw_lbl.setObjectName("inspectorKey")
        self.efa_kw_edit = QLineEdit("FAIL *", efa_card)
        self.efa_kw_edit.setPlaceholderText("FAIL *")
        self.efa_kw_edit.setFixedHeight(28)
        self.efa_kw_edit.setToolTip("Default 'FAIL *' (supports * wildcard) + upward #### header")
        self.efa_kw_edit.returnPressed.connect(self.action_efa_by_cat_site)
        efa_kw_row.addWidget(efa_kw_lbl)
        efa_kw_row.addWidget(self.efa_kw_edit, 1)
        efa_lay.addLayout(efa_kw_row)

        self.efa_scope_lbl = QLabel("Load wafer & select Cat/Bin or Site", efa_card)
        self.efa_scope_lbl.setObjectName("inspectorMeta")
        self.efa_scope_lbl.setWordWrap(True)
        efa_lay.addWidget(self.efa_scope_lbl)

        self.btn_efa_run = self._make_btn(
            "Run EFA",
            "search_fa",
            efa_card,
            self.action_efa_by_cat_site,
            accent=True,
            tooltip="Search 'FAIL *' and upward #### test header for selected Cat/Bin or Site",
        )
        self.btn_efa_run.setMinimumWidth(0)
        self.btn_efa_run.setFixedHeight(30)
        efa_lay.addWidget(self.btn_efa_run)
        pv.addWidget(efa_card)

        self.efa_bin_dropdown.selectionChanged.connect(
            lambda vals: self._on_efa_dropdown_changed(self.efa_bin_edit, vals)
        )
        self.efa_site_dropdown.selectionChanged.connect(
            lambda vals: self._on_efa_dropdown_changed(self.efa_site_edit, vals)
        )
        self.efa_bin_edit.textChanged.connect(
            lambda _t: self._sync_efa_from_text(self.efa_bin_edit, self.efa_bin_dropdown)
        )
        self.efa_site_edit.textChanged.connect(
            lambda _t: self._sync_efa_from_text(self.efa_site_edit, self.efa_site_dropdown)
        )

        # Card 3: Display Field & Colors
        disp_card, disp_lay = self._make_side_card("DISPLAY FIELD & COLORS", scroll_body)
        self.bin_combo = QComboBox(disp_card)
        for bt in BinType:
            self.bin_combo.addItem(bt.menu_label, bt)
        self.bin_combo.currentIndexChanged.connect(self._on_bin_combo_changed)
        disp_lay.addWidget(self.bin_combo)

        col_row = QHBoxLayout()
        col_row.setSpacing(6)
        self.btn_repaint = self._make_btn(
            "Repaint", "palette", disp_card, self.action_color_repaint
        )
        self.btn_reset_colors = self._make_btn(
            "Reset", "reset_colors", disp_card, self.action_reset_colors
        )
        for b in (self.btn_repaint, self.btn_reset_colors):
            b.setMinimumWidth(0)
            b.setFixedHeight(28)
            col_row.addWidget(b, 1)
        disp_lay.addLayout(col_row)
        pv.addWidget(disp_card)

        # Progress + Cancel Strip
        self.progress = QProgressBar(scroll_body)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        pv.addWidget(self.progress)

        self.btn_cancel = self._make_btn(
            "Cancel",
            "clear",
            scroll_body,
            self.action_cancel_task,
            tooltip="Cancel running background task",
        )
        self.btn_cancel.setMinimumWidth(0)
        self.btn_cancel.setFixedHeight(28)
        self.btn_cancel.setVisible(False)
        pv.addWidget(self.btn_cancel)

        pv.addStretch(1)
        body_row.addWidget(right_panel)
        root.addLayout(body_row, 1)

    def _build_menus(self) -> None:
        mb = self.menuBar()

        m_file = mb.addMenu("&File")
        self._reg_action(m_file.addAction("&Open", self.action_open), "open")
        self._reg_action(m_file.addAction("&Wafers", self.action_wafers), "wafers")
        self._reg_action(m_file.addAction("&Reload", self.action_reload), "reload")
        m_file.addSeparator()
        self._reg_action(m_file.addAction("E&xit", self.close), "exit")

        m_func = mb.addMenu("&Functions")
        self._reg_action(m_func.addAction("&Count", self.action_count), "count")
        self._reg_action(m_func.addAction("&Bin Report", self.action_bin_report), "bin_report")
        self._reg_action(m_func.addAction("Bin Report/&Site", self.action_bin_report_site), "bin_per_site")
        m_func.addSeparator()
        self._reg_action(m_func.addAction("&Excel .CSV", self.action_export_csv), "export_csv")
        m_func.addSeparator()
        self._reg_action(m_func.addAction("&Keyword in datalog", self.action_keyword_in_datalog), "keyword")
        self._reg_action(m_func.addAction("Keyword &FA", self.action_keyword_fa), "search_fa")
        self._reg_action(m_func.addAction("&Repair Info", self.action_repair_info), "repair_info")

        m_zoom = mb.addMenu("&Zoom")
        self._reg_action(m_zoom.addAction("Show &All", self.wafer_view.zoom_all), "zoom_all")
        self._reg_action(m_zoom.addAction("Zoom &In", self.wafer_view.zoom_in), "zoom_in")
        self._reg_action(m_zoom.addAction("Zoom &Out", self.wafer_view.zoom_out), "zoom_out")

        m_mode = mb.addMenu("&Mode")
        grp = QActionGroup(self)
        grp.setExclusive(True)
        self.act_mode_compat = QAction("Compat (Original Grid)", self, checkable=True)
        self.act_mode_full = QAction("Full (All Dies)", self, checkable=True)
        self.act_mode_compat.setChecked(self._mode == "compat")
        self.act_mode_full.setChecked(self._mode == "full")
        grp.addAction(self.act_mode_compat)
        grp.addAction(self.act_mode_full)
        m_mode.addAction(self.act_mode_compat)
        m_mode.addAction(self.act_mode_full)
        self.act_mode_compat.triggered.connect(lambda: self.set_mode("compat"))
        self.act_mode_full.triggered.connect(lambda: self.set_mode("full"))

        m_view = mb.addMenu("&View")
        self.act_toggle_theme = m_view.addAction("Toggle Dark / Light Theme", self.toggle_theme)

        self.act_about_me = mb.addAction("About Me", self.action_about_me)

    def _reg_action(self, action: QAction, icon_name: str) -> QAction:
        self._themed_icons.append((action, icon_name, 16))
        return action

    def _apply_theme(self) -> None:
        t = self._theme
        self.setStyleSheet(build_qt_stylesheet(t))
        self.setWindowIcon(svg_qicon("wafer_brand", theme=t, size=24))
        self.brand_icon_lbl.setPixmap(svg_qpixmap("wafer_brand", theme=t, size=26))
        self.wafer_view.set_backdrop_color(t.canvas_backdrop)

        for target, icon_name, sz in self._themed_icons:
            target.setIcon(svg_qicon(icon_name, theme=t, size=sz))  # type: ignore[attr-defined]
        for btn, icon_name, sz in self._themed_accent_icons:
            btn.setIcon(svg_qicon(icon_name, color=t.accent, theme=t, size=sz))

        theme_icon = "theme_light" if t.is_dark else "theme_dark"
        self.btn_theme.setIcon(svg_qicon(theme_icon, theme=t, size=16))
        self.btn_theme.setText("Light" if t.is_dark else "Dark")
        self.act_toggle_theme.setIcon(svg_qicon(theme_icon, theme=t, size=16))
        self.efa_bin_dropdown.apply_theme(t)
        self.efa_site_dropdown.apply_theme(t)
        self._update_kpis()
        self._refresh_efa_scope_preview()

    def _update_kpis(self) -> None:
        t = self._theme
        kpis = compute_wafer_kpis(self._wm)
        self.kpi_visible_val.setText(f"{kpis.total_visible:,}")
        self.kpi_visible_val.setStyleSheet(f"color: {t.text_primary};")
        self.kpi_pass_val.setText(f"{kpis.pass_count:,}")
        self.kpi_pass_val.setStyleSheet(f"color: {t.pass_color};")
        self.kpi_fail_val.setText(f"{kpis.fail_count:,}")
        self.kpi_fail_val.setStyleSheet(f"color: {t.fail_color};")
        self.kpi_yield_val.setText(f"{kpis.yield_pct:.2f}%")
        self.kpi_yield_val.setStyleSheet(f"color: {t.accent};")
        self.kpi_compat_val.setText(f"{kpis.compat_excluded:,}")
        compat_col = t.warn_color if kpis.compat_excluded > 0 else t.text_secondary
        self.kpi_compat_val.setStyleSheet(f"color: {compat_col};")

        if self._wm is not None:
            wm = self._wm
            self.header_sub_lbl.setText(
                f"Lot: {wm.lot}  |  Wafer: {wm.wafer}  |  Prog: {wm.program}"
            )
        else:
            self.header_sub_lbl.setText(
                "No wafer loaded — Open a .wmd file or drag & drop"
            )

    def _update_inspector(self, x: int | None, y: int | None, die: Die | None) -> None:
        t = self._theme
        if x is None or y is None:
            self.inspector_xy_lbl.setText("--, --")
            self.inspector_val_lbl.setText("--")
            self.inspector_res_lbl.setText("EMPTY")
            self.inspector_res_lbl.setStyleSheet(f"color: {t.text_muted};")
            self.inspector_site_lbl.setText("Site --  |  SysDUT --")
            self.inspector_shot_lbl.setText("Shot --  |  Seq --")
            return

        self.inspector_xy_lbl.setText(f"{x}, {y}")
        if die is None:
            self.inspector_val_lbl.setText("--")
            self.inspector_val_lbl.setStyleSheet(f"color: {t.text_secondary};")
            self.inspector_res_lbl.setText("EMPTY")
            self.inspector_res_lbl.setStyleSheet(f"color: {t.text_muted};")
            self.inspector_site_lbl.setText("Site --  |  SysDUT --")
            self.inspector_shot_lbl.setText("Shot --  |  Seq --")
            return

        kw_vals = self._wm.keyword_values if self._wm is not None else None
        disp = die.value_for_bin_type(self.wafer_view.bin_type, kw_vals) or "--"
        self.inspector_val_lbl.setText(disp)
        self.inspector_val_lbl.setStyleSheet(f"color: {t.accent};")
        if die.testresult == 1:
            self.inspector_res_lbl.setText("PASS")
            self.inspector_res_lbl.setStyleSheet(f"color: {t.pass_color};")
        elif die.testresult == 0:
            self.inspector_res_lbl.setText("UNTESTED")
            self.inspector_res_lbl.setStyleSheet(f"color: {t.text_muted};")
        else:
            self.inspector_res_lbl.setText("FAIL")
            self.inspector_res_lbl.setStyleSheet(f"color: {t.fail_color};")
        self.inspector_site_lbl.setText(f"Site {die.site}  |  SysDUT {die.sysdut}")
        self.inspector_shot_lbl.setText(f"Shot {die.shot}  |  Seq #{die.sort}")

    def toggle_theme(self) -> None:
        self._theme = LIGHT_THEME if self._theme.is_dark else DARK_THEME
        self._apply_theme()
        if self._inspected_coord is not None and self._wm is not None:
            x, y = self._inspected_coord
            self._update_inspector(x, y, self._wm.die_at(x, y))

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            fp = Path(url.toLocalFile())
            if fp.is_file():
                self.open_file(fp)
                break

    def open_file(self, path: str | Path) -> None:
        p = Path(path)
        self.progress.setValue(20)
        QApplication.processEvents()
        try:
            wm = load_wafer_map(p, mode=self._mode)
        except Exception as exc:
            self.progress.setValue(0)
            QMessageBox.critical(self, "Error", f"Failed to load {p}:\n{exc}")
            return

        self._wm = wm
        self._dlog_store = DatalogStore(search_dir=p.parent, lot=wm.lot)
        self._close_fa_prompt()
        self._settings.wafer_path = str(p.parent)
        self._settings.save()
        self._inspected_coord = None

        self.setWindowTitle(wm.window_title())
        self.wafer_view.set_wafer_map(wm, keep_zoom=False)
        self.progress.setValue(100)
        self._update_kpis()
        self._refresh_efa_card_options()
        self._update_inspector(None, None, None)
        self._update_status()

    def set_mode(self, mode: RangeMode) -> None:
        if mode == self._mode:
            return
        self._mode = mode
        self.act_mode_compat.setChecked(mode == "compat")
        self.act_mode_full.setChecked(mode == "full")

        if self._wm is not None:
            self._wm = self._wm.with_mode(mode)
            self.wafer_view.set_wafer_map(self._wm, keep_zoom=False)
        self._update_kpis()
        self._refresh_efa_card_options()
        self._update_status()

    def _on_bin_combo_changed(self, idx: int) -> None:
        raw = self.bin_combo.itemData(idx)
        if not raw:
            return
        try:
            bt = raw if isinstance(raw, BinType) else BinType(str(raw))
        except ValueError:
            return
        if bt == BinType.KEYWORD and self._wm is not None and not self._wm.keyword_values:
            self.action_keyword_in_datalog()
            return
        self.wafer_view.set_bin_type(bt)

    def _on_view_bin_type_changed(self, bt: BinType) -> None:
        self.bin_combo.blockSignals(True)
        for i in range(self.bin_combo.count()):
            if self.bin_combo.itemData(i) == bt:
                self.bin_combo.setCurrentIndex(i)
                break
        self.bin_combo.blockSignals(False)

    def _update_status(self) -> None:
        if self._wm is None:
            self.statusBar().showMessage("Ready")
            return
        wm = self._wm
        g = wm.grid
        vis_binned = len(wm.visible_dies(require_bin=True))
        all_binned = sum(1 for d in wm.dies if d.bin is not None)
        excluded = wm.compat_excluded_count()
        if wm.mode == "compat":
            warn = (
                f"注意：有 {excluded} 顆 die 在原版 grid 外"
                if excluded > 0
                else "無被排除的 die"
            )
        else:
            warn = f"原版 compat 模式會排除 {excluded} 顆 die"
        self.statusBar().showMessage(
            f"Mode: {wm.mode} | Grid: x{g.xmin}-{g.xmax}, y{g.ymin}-{g.ymax} "
            f"| Visible: {vis_binned:,} / {all_binned:,} | {warn}"
        )

    def _on_die_hovered(self, x: int, y: int, die: Die | None) -> None:
        self._inspected_coord = (x, y)
        self._update_inspector(x, y, die)

    def _on_die_selected(self, x: int, y: int, die: Die | None) -> None:
        self._inspected_coord = (x, y)
        self._update_inspector(x, y, die)

    def open_datalog_for_die(
        self,
        die: Die,
        *,
        jump_line: int | None = None,
        match: KeywordLineMatch | None = None,
        jump_last_text: str | None = None,
    ) -> DatalogDialog | None:
        if self._wm is None or self._dlog_store is None:
            return None
        if die.site <= 0:
            QMessageBox.information(self, "Datalog", "Selected die has no site/shot metadata.")
            return None

        key = (die.x, die.y, die.site, die.shot)
        existing = self._datalog_dialogs.get(key)
        if existing is not None:
            if existing.isMinimized():
                existing.setWindowState(
                    existing.windowState() & ~Qt.WindowState.WindowMinimized
                )
            existing.show()
            existing.raise_()
            existing.activateWindow()
            target_line = jump_line
            if target_line is None and match is not None:
                target_line = existing.locate_match_line(
                    match.line_text, match.occ_index, target_kind=match.kind
                )
            elif target_line is None and jump_last_text:
                target_line = existing.locate_match_line(jump_last_text, find_last=True)
            if target_line is not None:
                existing.jump_to_line(target_line)
            return existing

        target_line = jump_line
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            if match is not None:
                res, located = self._dlog_store.extract_die_and_locate_line(
                    die.site,
                    die.sysdut,
                    die.x,
                    die.y,
                    die.shot,
                    target_text=match.line_text,
                    target_kind=match.kind,
                    occ_index=match.occ_index,
                    cancel_check=self._is_shutting_down,
                )
                if target_line is None:
                    target_line = located
            elif jump_last_text:
                res, located = self._dlog_store.extract_die_and_locate_line(
                    die.site,
                    die.sysdut,
                    die.x,
                    die.y,
                    die.shot,
                    target_text=jump_last_text,
                    find_last=True,
                    cancel_check=self._is_shutting_down,
                )
                if target_line is None:
                    target_line = located
            else:
                res = self._dlog_store.extract_die(
                    die.site,
                    die.sysdut,
                    die.x,
                    die.y,
                    die.shot,
                    include_shot_headers=True,
                    strip_prefix=True,
                    cancel_check=self._is_shutting_down,
                )
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Datalog Error", str(exc))
            return None
        finally:
            if QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()

        dlg = DatalogDialog(res, die, theme=self._theme, parent=None)
        dlg.closed.connect(lambda _w, k=key: self._datalog_dialogs.pop(k, None))
        dlg.extractParamRequested.connect(self._on_extract_param_requested)
        dlg.keywordFaWithContextRequested.connect(self._on_keyword_fa_with_context_requested)
        self._datalog_dialogs[key] = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        if target_line is not None:
            dlg.jump_to_line(target_line)
        return dlg

    def _on_die_activated(self, die: Die) -> None:
        self.open_datalog_for_die(die)

    def action_open_selected_datalog(self) -> None:
        wm = self._require_map()
        if wm is None:
            return
        coord = self.wafer_view.selected_coord
        if coord is None:
            QMessageBox.information(self, "Datalog", "Click a die on the wafer map first.")
            return
        die = wm.die_at(*coord)
        if die is None:
            QMessageBox.information(self, "Datalog", "Selected cell has no die record.")
            return
        self._on_die_activated(die)

    def _require_map(self) -> WaferMap | None:
        if self._wm is None:
            QMessageBox.information(self, "VK_WMap", "Please open a wafer map file first.")
            return None
        return self._wm

    def _valid_start_dir(self) -> str:
        raw = (self._settings.wafer_path or "").strip()
        if raw:
            p = Path(raw)
            if p.is_dir():
                return str(p)
        if self._wm is not None and self._wm.source.parent.is_dir():
            return str(self._wm.source.parent)
        return str(Path.cwd())

    def action_open(self) -> None:
        start_dir = self._valid_start_dir()
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open WaferMap file",
            start_dir,
            "T5830 WaferMap (*.wmd);;All Files (*.*)",
        )
        if path:
            self.open_file(path)

    def action_wafers(self) -> None:
        start_dir = Path(self._valid_start_dir())
        dlg = WaferListDialog(start_dir, theme=self._theme, parent=self)
        if dlg.exec() and dlg.selected_path is not None:
            self.open_file(dlg.selected_path)

    def action_reload(self) -> None:
        if self._wm is not None:
            self.open_file(self._wm.source)

    def action_count(self) -> None:
        wm = self._require_map()
        if wm is None:
            return
        dlg = BinFilterDialog(self.wafer_view.bin_type.menu_label, theme=self._theme, parent=self)
        if dlg.exec() and dlg.bin_filter is not None:
            bf = dlg.bin_filter
            matched = [
                d
                for d in wm.visible_dies(require_bin=True)
                if bf.matches(d.bin)  # type: ignore[arg-type]
            ]
            self.wafer_view.set_highlight_dies(matched)
            self.statusBar().showMessage(
                f"Count ({'match' if bf.match else 'not match'} '{bf.spec}'): {len(matched):,} dies"
            )

    def action_bin_report(self) -> None:
        wm = self._require_map()
        if wm is None:
            return
        dlg = BinHistogramDialog(
            wm,
            self.wafer_view.bin_type,
            color_scheme=self.wafer_view.color_scheme,
            theme=self._theme,
            parent=self,
        )
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    def action_bin_report_site(self) -> None:
        wm = self._require_map()
        if wm is None:
            return
        dlg = PerSiteHeatmapDialog(
            wm,
            self.wafer_view.bin_type,
            dlog_store=self._dlog_store,
            theme=self._theme,
            parent=self,
        )
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    def action_export_csv(self) -> None:
        wm = self._require_map()
        if wm is None:
            return
        bt = self.wafer_view.bin_type
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Excel .CSV",
            default_csv_name(wm, bt),
            "CSV Files (*.CSV *.csv);;All Files (*.*)",
        )
        if not path:
            return
        write_csv_map(wm, path, bin_type=bt)
        QMessageBox.information(self, "Excel .CSV", f"Saved:\n{path}")

    def _set_busy(self, busy: bool, status_msg: str | None = None, progress_pct: int | None = None) -> None:
        self._busy = busy
        self.btn_cancel.setVisible(busy)
        if progress_pct is not None:
            self.progress.setValue(progress_pct)
        if status_msg is not None:
            self.statusBar().showMessage(status_msg)

    def action_cancel_task(self) -> None:
        self._task_cancel_event.set()
        self.statusBar().showMessage("Cancelling background task...")

    def _start_background_task(
        self,
        *,
        name: str,
        initial_status: str,
        work_fn: Callable[[_TaskSignals], object],
        on_done: Callable[[object], None],
        on_error: Callable[[str], None],
        progress_prefix: str,
    ) -> None:
        if self._busy:
            QMessageBox.information(self, "VK_WMap", "Another background task is already running.")
            return
        self._task_cancel_event.clear()
        self._set_busy(True, initial_status, 0)
        signals = _TaskSignals(self)

        def _on_progress(done: int, total: int) -> None:
            if self._is_cancelled() or total <= 0:
                return
            pct = max(0, min(100, int(done * 100 / total)))
            self.progress.setValue(pct)
            self.statusBar().showMessage(f"{progress_prefix} ({done:,}/{total:,})...")

        def _on_finished(result: object) -> None:
            self._active_worker = None
            signals.deleteLater()
            if self._closing or self._shutdown_event.is_set():
                return
            try:
                on_done(result)
            finally:
                if not self._is_shutting_down():
                    self._task_cancel_event.clear()

        def _on_failed(err: str) -> None:
            self._active_worker = None
            signals.deleteLater()
            if self._closing or self._shutdown_event.is_set():
                return
            self._task_cancel_event.clear()
            self._set_busy(False, f"{progress_prefix} failed", 0)
            on_error(err)

        signals.progress.connect(_on_progress, Qt.ConnectionType.QueuedConnection)
        signals.finished.connect(_on_finished, Qt.ConnectionType.QueuedConnection)
        signals.failed.connect(_on_failed, Qt.ConnectionType.QueuedConnection)

        def _runner() -> None:
            try:
                res = work_fn(signals)
            except Exception as exc:
                if not (self._closing or self._shutdown_event.is_set()):
                    try:
                        signals.failed.emit(str(exc))
                    except RuntimeError:
                        pass
                return
            if not (self._closing or self._shutdown_event.is_set()):
                try:
                    signals.finished.emit(res)
                except RuntimeError:
                    pass

        worker = threading.Thread(target=_runner, daemon=True, name=name)
        self._active_worker = worker
        worker.start()

    def action_keyword_in_datalog(self) -> None:
        wm = self._require_map()
        if wm is None or self._dlog_store is None:
            return
        if self._busy:
            QMessageBox.information(self, "Keyword in datalog", "Another background task is already running.")
            return
        dlg = KeywordDialog(self._settings, theme=self._theme, parent=self)
        if not dlg.exec() or dlg.query is None:
            return
        query = dlg.query
        store = self._dlog_store
        dies = wm.visible_dies(require_bin=True)
        total = len(dies)

        def _work(sig: _TaskSignals) -> dict[tuple[int, int], str]:
            return store.scan_keyword_wafer(
                dies,
                query,
                include_shot_headers=True,
                strip_prefix=True,
                cancel_check=self._is_cancelled,
                progress_cb=lambda i, tot: sig.progress.emit(i, tot),
            )

        def _done(values: object) -> None:
            if self._task_cancel_event.is_set() or not isinstance(values, dict):
                self._set_busy(False, "Keyword scan cancelled.", 0)
                return
            wm.keyword_values.clear()
            wm.keyword_values.update(values)
            found = len(values)
            self._set_busy(
                False,
                f"Keyword '{query.keyword}': {found:,} / {total:,} dies",
                100,
            )
            self.wafer_view.set_bin_type(BinType.KEYWORD)
            QMessageBox.information(
                self,
                "Keyword in datalog",
                f"Keyword '{query.keyword}' extracted for {found} / {total} dies.",
            )

        self._start_background_task(
            name="vkwmap-keyword-scan",
            initial_status=f"Scanning keyword '{query.keyword}'...",
            work_fn=_work,
            on_done=_done,
            on_error=lambda err: QMessageBox.warning(self, "Keyword Error", err),
            progress_prefix=f"Scanning '{query.keyword}'",
        )

    def _refresh_efa_card_options(self) -> None:
        if self._wm is None:
            self._efa_visible_dies = []
            self._efa_pair_counts = Counter()
            self.efa_bin_dropdown.set_items([], preserve_checked=False)
            self.efa_site_dropdown.set_items([], preserve_checked=False)
            self._refresh_efa_scope_preview()
            return
        vis = self._wm.visible_dies(require_bin=True)
        self._efa_visible_dies = vis
        self._efa_pair_counts = Counter((d.site, d.bin) for d in vis)
        bin_counts = Counter(d.bin for d in vis if d.bin is not None)
        site_counts = Counter(d.site for d in vis if d.site > 0)
        bin_items = [(b, f"Bin {b} ({bin_counts[b]:,} dies)") for b in sorted(bin_counts)]
        site_items = [(s, f"Site {s} ({site_counts[s]:,} dies)") for s in sorted(site_counts)]
        self.efa_bin_dropdown.set_items(bin_items, preserve_checked=True)
        self.efa_site_dropdown.set_items(site_items, preserve_checked=True)
        self._sync_efa_from_text(self.efa_bin_edit, self.efa_bin_dropdown)
        self._sync_efa_from_text(self.efa_site_edit, self.efa_site_dropdown)
        self._refresh_efa_scope_preview()

    def _on_efa_dropdown_changed(self, edit: QLineEdit, values: list[int]) -> None:
        if self._efa_syncing:
            return
        self._efa_syncing = True
        try:
            edit.setText(",".join(str(v) for v in values))
        finally:
            self._efa_syncing = False
        self._refresh_efa_scope_preview()

    def _sync_efa_from_text(
        self, edit: QLineEdit, dropdown: _MultiSelectDropdown
    ) -> None:
        if not self._efa_syncing:
            raw = edit.text().strip()
            self._efa_syncing = True
            try:
                if not raw:
                    dropdown.set_checked_values(())
                else:
                    try:
                        dropdown.set_checked_values(parse_bin_spec(raw))
                    except ValueError:
                        pass
            finally:
                self._efa_syncing = False
        self._refresh_efa_scope_preview()

    def _refresh_efa_scope_preview(self) -> None:
        t = self._theme
        if self._wm is None:
            self.efa_scope_lbl.setText("Load wafer & select Cat/Bin or Site")
            self.efa_scope_lbl.setStyleSheet(f"color: {t.text_muted};")
            return
        b_raw = self.efa_bin_edit.text().strip()
        s_raw = self.efa_site_edit.text().strip()
        try:
            b_set = parse_bin_spec(b_raw) if b_raw else None
            s_set = parse_bin_spec(s_raw) if s_raw else None
        except ValueError as exc:
            self.efa_scope_lbl.setText(f"Invalid spec: {exc}")
            self.efa_scope_lbl.setStyleSheet(f"color: {t.fail_color};")
            return
        if b_set is None and s_set is None:
            self.efa_scope_lbl.setText("Select Cat/Bin or Site to enable EFA")
            self.efa_scope_lbl.setStyleSheet(f"color: {t.text_secondary};")
            return
        total_matched = 0
        matched_sites: set[int] = set()
        for (d_site, d_bin), cnt in self._efa_pair_counts.items():
            if s_set is not None and d_site not in s_set:
                continue
            if b_set is not None and (d_bin is None or d_bin not in b_set):
                continue
            total_matched += cnt
            if d_site > 0:
                matched_sites.add(d_site)
        if total_matched == 0:
            self.efa_scope_lbl.setText("Target: 0 dies match Cat/Bin / Site")
            self.efa_scope_lbl.setStyleSheet(f"color: {t.warn_color};")
        else:
            self.efa_scope_lbl.setText(
                f"Target: {total_matched:,} dies across {len(matched_sites):,} site(s)"
            )
            self.efa_scope_lbl.setStyleSheet(f"color: {t.accent};")

    def _run_site_progress_task(
        self,
        *,
        name: str,
        prog_title: str,
        keyword: str,
        scope_label: str,
        status_prefix: str,
        scan_fn: Callable[[Callable[[int, int, int], None]], object],
        on_done: Callable[[object, bool], None],
        error_title: str,
    ) -> None:
        self._task_cancel_event.clear()
        self._set_busy(True, f"{status_prefix} scanning '{keyword}'...", 0)

        prog_dlg = CenteredProgressDialog(
            title=prog_title,
            keyword=keyword,
            scope_label=scope_label,
            theme=self._theme,
            parent=self,
        )
        prog_dlg.cancelRequested.connect(self.action_cancel_task)
        self._progress_dlg = prog_dlg
        prog_dlg.show()

        signals = _FATaskSignals(self)

        def _on_progress(sites_done: int, total_sites: int, matches_found: int) -> None:
            if self._closing or self._shutdown_event.is_set():
                return
            pct = int(sites_done * 100 / max(1, total_sites))
            self.progress.setValue(max(0, min(100, pct)))
            self.statusBar().showMessage(
                f"{status_prefix} '{keyword}': site {sites_done:,}/{total_sites:,} ({matches_found:,} matches)"
            )
            if self._progress_dlg is prog_dlg:
                prog_dlg.update_progress(sites_done, total_sites, matches_found)

        def _close_prog() -> None:
            if self._progress_dlg is prog_dlg:
                self._progress_dlg = None
                prog_dlg.mark_finished()
                prog_dlg.close()
                prog_dlg.deleteLater()

        def _on_finished(result_obj: object) -> None:
            self._active_worker = None
            signals.deleteLater()
            _close_prog()
            was_cancelled = self._task_cancel_event.is_set()
            if not self._is_shutting_down():
                self._task_cancel_event.clear()
            if self._closing or self._shutdown_event.is_set():
                return
            on_done(result_obj, was_cancelled)

        def _on_failed(err: str) -> None:
            self._active_worker = None
            signals.deleteLater()
            _close_prog()
            if not self._is_shutting_down():
                self._task_cancel_event.clear()
            if self._closing or self._shutdown_event.is_set():
                return
            self._set_busy(False, f"{status_prefix} failed.", 0)
            QMessageBox.warning(self, error_title, err)

        signals.progress.connect(_on_progress, Qt.ConnectionType.QueuedConnection)
        signals.finished.connect(_on_finished, Qt.ConnectionType.QueuedConnection)
        signals.failed.connect(_on_failed, Qt.ConnectionType.QueuedConnection)

        def _emit_prog(s_done: int, s_tot: int, found: int) -> None:
            try:
                signals.progress.emit(s_done, s_tot, found)
            except RuntimeError:
                pass

        def _runner() -> None:
            try:
                res = scan_fn(_emit_prog)
            except Exception as exc:
                if not (self._closing or self._shutdown_event.is_set()):
                    try:
                        signals.failed.emit(str(exc))
                    except RuntimeError:
                        pass
                return
            if not (self._closing or self._shutdown_event.is_set()):
                try:
                    signals.finished.emit(res)
                except RuntimeError:
                    pass

        worker = threading.Thread(target=_runner, daemon=True, name=name)
        self._active_worker = worker
        worker.start()

    def _on_keyword_fa_with_context_requested(
        self, keyword: str, prev_hdr: str, cur_hdr: str, next_hdr: str
    ) -> None:
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.raise_()
        self.activateWindow()
        self.action_keyword_fa(
            preset_keyword=keyword,
            preset_prev_header=prev_hdr,
            preset_current_header=cur_hdr,
            preset_next_header=next_hdr,
            preset_context_mode="between",
        )

    def _close_fa_prompt(self) -> None:
        dlg = self._fa_prompt_dlg
        if dlg is not None:
            self._fa_prompt_dlg = None
            dlg.close()
            dlg.deleteLater()

    def _on_fa_prompt_finished(self, prompt: KeywordFAPromptDialog) -> None:
        if self._fa_prompt_dlg is prompt:
            self._fa_prompt_dlg = None
        prompt.deleteLater()

    def action_keyword_fa(
        self,
        _checked: bool = False,
        *,
        preset_keyword: str | None = None,
        preset_prev_header: str | None = None,
        preset_current_header: str | None = None,
        preset_next_header: str | None = None,
        preset_context_mode: ContextMatchMode | None = None,
    ) -> None:
        wm = self._require_map()
        if wm is None or self._dlog_store is None:
            return
        if self._busy:
            QMessageBox.information(self, "Keyword FA", "Another background task is already running.")
            return

        existing = self._fa_prompt_dlg
        if existing is not None:
            if any(
                v is not None
                for v in (
                    preset_keyword,
                    preset_prev_header,
                    preset_current_header,
                    preset_next_header,
                    preset_context_mode,
                )
            ):
                existing.apply_presets(
                    keyword=preset_keyword,
                    prev_header=preset_prev_header,
                    current_header=preset_current_header,
                    next_header=preset_next_header,
                    context_mode=preset_context_mode,
                )
            if existing.isMinimized():
                existing.setWindowState(
                    existing.windowState() & ~Qt.WindowState.WindowMinimized
                )
            existing.show()
            existing.raise_()
            existing.activateWindow()
            return

        all_dies = wm.visible_dies(require_bin=True)
        init_kw = (
            preset_keyword
            if preset_keyword is not None
            else (self._last_fa_keyword or self._settings.keyword)
        )
        init_prev = (
            preset_prev_header
            if preset_prev_header is not None
            else self._last_fa_prev_header
        )
        init_cur = (
            preset_current_header
            if preset_current_header is not None
            else self._last_fa_current_header
        )
        init_next = (
            preset_next_header
            if preset_next_header is not None
            else self._last_fa_next_header
        )
        init_mode: ContextMatchMode = (
            preset_context_mode
            if preset_context_mode is not None
            else self._last_fa_context_mode
        )
        prompt = KeywordFAPromptDialog(
            title="Keyword FA — Search Wafer",
            initial_keyword=init_kw,
            show_scope_filters=True,
            available_dies=all_dies,
            initial_site_spec=self._last_fa_site_spec,
            initial_bin_spec=self._last_fa_bin_spec,
            show_context_filters=True,
            initial_prev_header=init_prev,
            initial_current_header=init_cur,
            initial_next_header=init_next,
            initial_context_mode=init_mode,
            initial_wildcard_enabled=self._last_fa_wildcard_enabled,
            initial_wildcard_keys=self._last_fa_wildcard_keys,
            theme=self._theme,
            parent=None,
        )
        self._fa_prompt_dlg = prompt
        prompt.accepted.connect(lambda p=prompt: self._run_keyword_fa_from_prompt(p))
        prompt.finished.connect(lambda _r, p=prompt: self._on_fa_prompt_finished(p))
        prompt.show()
        prompt.raise_()
        prompt.activateWindow()

    def _run_keyword_fa_from_prompt(self, prompt: KeywordFAPromptDialog) -> None:
        wm = self._wm
        store = self._dlog_store
        if wm is None or store is None or not prompt.keyword:
            return
        if self._busy:
            QMessageBox.information(self, "Keyword FA", "Another background task is already running.")
            return

        all_dies = wm.visible_dies(require_bin=True)
        keyword = prompt.keyword
        wc_enabled = bool(getattr(prompt, "wildcard_enabled", False))
        wc_keys = getattr(prompt, "wildcard_keys", DEFAULT_AGGREGATE_KEYS_TEXT)
        ctx_filter = getattr(prompt, "context_filter", KeywordContextFilter())
        ctx_label = getattr(prompt, "context_label", "")
        self._last_fa_keyword = getattr(prompt, "raw_keyword", "") or keyword
        self._last_fa_site_spec = prompt.site_spec
        self._last_fa_bin_spec = prompt.bin_spec
        self._last_fa_prev_header = getattr(prompt, "prev_header", "")
        self._last_fa_current_header = getattr(prompt, "current_header", "")
        self._last_fa_next_header = getattr(prompt, "next_header", "")
        self._last_fa_context_mode = getattr(prompt, "context_mode", "between")
        self._last_fa_wildcard_enabled = wc_enabled
        self._last_fa_wildcard_keys = wc_keys
        scope_label = prompt.scope_label
        prog_scope = " | ".join(p for p in (scope_label, ctx_label) if p)
        dies = filter_dies_by_site_and_bin(
            all_dies,
            sites=prompt.selected_sites,
            bins=prompt.selected_bins,
        )

        def _done(result_obj: object, was_cancelled: bool) -> None:
            if not isinstance(result_obj, WaferKeywordScanResult):
                self._set_busy(False, "Keyword FA failed.", 0)
                return
            if result_obj.cancelled or was_cancelled:
                self._set_busy(False, "Keyword FA cancelled.", 0)
                return
            self._set_busy(
                False,
                f"Keyword FA '{keyword}': {len(result_obj.matches):,} matches across {result_obj.matched_die_count:,} dies ({result_obj.elapsed_sec:.2f}s)",
                100,
            )
            if not result_obj.matches:
                ctx_msg = f" [{prog_scope}]" if prog_scope else ""
                QMessageBox.information(
                    self,
                    "Keyword FA",
                    f"No matching lines found for '{keyword}'{ctx_msg} across {result_obj.total_dies:,} dies.",
                )
                return
            res_dlg = WaferKeywordFAResultsDialog(
                result_obj,
                scope_label=scope_label,
                context_label=ctx_label,
                theme=self._theme,
                parent=None,
            )
            res_dlg.matchActivated.connect(self._on_fa_match_clicked)
            res_dlg.finished.connect(
                lambda _r, ref=res_dlg: self._fa_dialogs.remove(ref)
                if ref in self._fa_dialogs
                else None
            )
            self._fa_dialogs.append(res_dlg)
            res_dlg.show()
            res_dlg.raise_()

        self._run_site_progress_task(
            name="vkwmap-keyword-fa",
            prog_title="Keyword FA — Scanning Wafer",
            keyword=keyword,
            scope_label=prog_scope,
            status_prefix="Keyword FA",
            scan_fn=lambda emit_cb: store.scan_keyword_lines_wafer(
                dies,
                keyword,
                case_sensitive=False,
                wildcard=wc_enabled,
                include_shot_headers=False,
                context_filter=ctx_filter,
                cancel_check=self._is_cancelled,
                progress_cb=emit_cb,
            ),
            on_done=_done,
            error_title="Keyword FA Error",
        )

    def action_efa_by_cat_site(self) -> None:
        wm = self._require_map()
        if wm is None or self._dlog_store is None:
            return
        if self._busy:
            QMessageBox.information(self, "EFA by Cat/Site", "Another background task is already running.")
            return

        keyword = self.efa_kw_edit.text().strip() or "FAIL *"
        try:
            compile_wildcard_bytes(keyword, case_sensitive=False)
        except (UnicodeEncodeError, ValueError) as exc:
            QMessageBox.warning(self, "EFA by Cat/Site", f"Invalid keyword '{keyword}':\n{exc}")
            return

        b_raw = self.efa_bin_edit.text().strip()
        s_raw = self.efa_site_edit.text().strip()
        if not b_raw and not s_raw:
            QMessageBox.information(
                self,
                "EFA by Cat/Site",
                "Please select or enter at least one Cat/Bin or Site.",
            )
            return
        try:
            b_set = parse_bin_spec(b_raw) if b_raw else None
            s_set = parse_bin_spec(s_raw) if s_raw else None
        except ValueError as exc:
            QMessageBox.warning(self, "EFA by Cat/Site", f"Invalid Cat/Bin or Site filter:\n{exc}")
            return

        all_dies = wm.visible_dies(require_bin=True)
        dies = filter_dies_by_site_and_bin(all_dies, sites=s_set, bins=b_set)
        if not dies:
            QMessageBox.warning(
                self, "EFA by Cat/Site", "No dies match the selected Cat/Bin or Site."
            )
            return

        parts: list[str] = []
        if b_raw:
            parts.append(f"Cat/Bin: {b_raw}")
        if s_raw:
            parts.append(f"Site: {s_raw}")
        scope_label = " | ".join(parts)
        store = self._dlog_store

        def _done(result_obj: object, was_cancelled: bool) -> None:
            if not isinstance(result_obj, WaferEfaScanResult):
                self._set_busy(False, "EFA scan failed.", 0)
                return
            if result_obj.cancelled or was_cancelled:
                self._set_busy(False, "EFA scan cancelled.", 0)
                return
            self._set_busy(
                False,
                f"EFA '{keyword}': {len(result_obj.matches):,} hits across {result_obj.matched_die_count:,} dies ({result_obj.elapsed_sec:.2f}s)",
                100,
            )
            if not result_obj.matches:
                QMessageBox.information(
                    self,
                    "EFA by Cat/Site",
                    f"No lines matched '{keyword}' across {result_obj.total_dies:,} dies ({scope_label}).",
                )
                return
            res_dlg = EfaResultsDialog(
                result_obj, scope_label=scope_label, theme=self._theme, parent=None
            )
            res_dlg.matchActivated.connect(self._on_fa_match_clicked)
            res_dlg.finished.connect(
                lambda _r, ref=res_dlg: self._fa_dialogs.remove(ref)
                if ref in self._fa_dialogs
                else None
            )
            self._fa_dialogs.append(res_dlg)
            res_dlg.show()
            res_dlg.raise_()

        self._run_site_progress_task(
            name="vkwmap-efa-scan",
            prog_title="EFA by Cat/Site — Scanning Wafer",
            keyword=keyword,
            scope_label=scope_label,
            status_prefix="EFA",
            scan_fn=lambda emit_cb: store.scan_efa_wafer(
                dies,
                keyword,
                case_sensitive=False,
                cancel_check=self._is_cancelled,
                progress_cb=emit_cb,
            ),
            on_done=_done,
            error_title="EFA Error",
        )

    def _on_fa_match_clicked(self, match_obj: object) -> None:
        if isinstance(match_obj, EfaLineMatch):
            match_obj = KeywordLineMatch(
                die=match_obj.die,
                kind=match_obj.kind,
                line_text=match_obj.line_text,
                occ_index=match_obj.occ_index,
                file_offset=match_obj.file_offset,
            )
        elif not isinstance(match_obj, KeywordLineMatch):
            return
        d = match_obj.die
        self._inspected_coord = (d.x, d.y)
        self._update_inspector(d.x, d.y, d)
        self.open_datalog_for_die(d, match=match_obj)

    def action_repair_info(self, _checked: bool = False) -> None:
        wm = self._require_map()
        if wm is None or self._dlog_store is None:
            return
        if self._busy:
            QMessageBox.information(
                self, "Repair Info", "Another background task is already running."
            )
            return

        all_dies = wm.visible_dies(require_bin=True)
        store = self._dlog_store

        def _done(result_obj: object, was_cancelled: bool) -> None:
            if not isinstance(result_obj, WaferRepairScanResult):
                self._set_busy(False, "Repair Info scan failed.", 0)
                return
            if result_obj.cancelled or was_cancelled:
                self._set_busy(False, "Repair Info scan cancelled.", 0)
                return
            self._set_busy(
                False,
                f"Repair Info: {result_obj.repaired_die_count:,} repaired / {result_obj.total_dies:,} dies, "
                f"Mismatch: {result_obj.mismatch_die_count:,} ({result_obj.elapsed_sec:.2f}s)",
                100,
            )
            res_dlg = RepairInfoDialog(result_obj, theme=self._theme, parent=None)
            res_dlg.dieRepairActivated.connect(self._on_repair_die_clicked)
            res_dlg.finished.connect(
                lambda _r, ref=res_dlg: self._fa_dialogs.remove(ref)
                if ref in self._fa_dialogs
                else None
            )
            self._fa_dialogs.append(res_dlg)
            res_dlg.show()
            res_dlg.raise_()

        self._run_site_progress_task(
            name="vkwmap-repair-info",
            prog_title="Repair Info — Scanning Wafer",
            keyword="ReadBack_CAM / RBLK",
            scope_label=f"{len(all_dies):,} dies",
            status_prefix="Repair Info",
            scan_fn=lambda emit_cb: store.scan_repair_info_wafer(
                all_dies,
                cancel_check=self._is_cancelled,
                progress_cb=emit_cb,
            ),
            on_done=_done,
            error_title="Repair Info Error",
        )

    def _on_repair_die_clicked(self, info_obj: object) -> None:
        if not isinstance(info_obj, DieRepairInfo):
            return
        d = info_obj.die
        self._inspected_coord = (d.x, d.y)
        self._update_inspector(d.x, d.y, d)
        hdr = info_obj.jump_target_header()
        self.open_datalog_for_die(d, jump_last_text=hdr or None)

    def _on_extract_param_requested(self, line_text: str, header_label: str) -> None:
        wm = self._wm
        store = self._dlog_store
        if wm is None or store is None:
            return
        if self._busy:
            QMessageBox.information(
                self, "Extract Parameter", "Another background task is already running."
            )
            return
        if not parse_numeric_fields(line_text):
            QMessageBox.information(
                self,
                "Extract Parameter",
                "Selected line does not contain numeric Key=Value fields.",
            )
            return

        confirm = ParamExtractConfirmDialog(
            line_text, header_label, theme=self._theme, parent=self
        )
        try:
            if not confirm.exec() or confirm.spec is None:
                return
            spec = confirm.spec
        finally:
            confirm.deleteLater()

        dies = wm.visible_dies(require_bin=True)

        def _done(result_obj: object, was_cancelled: bool) -> None:
            if not isinstance(result_obj, WaferParamScanResult):
                self._set_busy(False, "Parametric scan failed.", 0)
                return
            if result_obj.cancelled or was_cancelled:
                self._set_busy(False, "Parametric scan cancelled.", 0)
                return
            self._set_busy(
                False,
                f"Param '{spec.field_key}': {len(result_obj.values):,} dies ({result_obj.elapsed_sec:.2f}s)",
                100,
            )
            if not result_obj.values:
                QMessageBox.information(
                    self,
                    "Parametric Analysis",
                    f"No dies matched '{spec.field_key}' under the selected rule.",
                )
                return
            adlg = ParamAnalysisDialog(wm, result_obj, theme=self._theme, parent=None)
            adlg.pushToWaferMap.connect(self._on_param_push_to_wafer)
            adlg.dieActivated.connect(
                lambda d: self.open_datalog_for_die(d) if isinstance(d, Die) else None
            )
            adlg.finished.connect(
                lambda _r, ref=adlg: self._fa_dialogs.remove(ref)
                if ref in self._fa_dialogs
                else None
            )
            self._fa_dialogs.append(adlg)
            adlg.show()
            adlg.raise_()

        self._run_site_progress_task(
            name="vkwmap-param-scan",
            prog_title="Parametric Scan — Extracting Wafer Values",
            keyword=spec.field_key,
            scope_label=spec.header_filter or "All Headers",
            status_prefix="Param",
            scan_fn=lambda emit_cb: store.scan_param_wafer(
                dies,
                spec,
                cancel_check=self._is_cancelled,
                progress_cb=emit_cb,
            ),
            on_done=_done,
            error_title="Parametric Scan Error",
        )

    def _on_param_push_to_wafer(self, values_obj: object, label: str) -> None:
        if self._wm is None or not isinstance(values_obj, dict):
            return
        self._wm.keyword_values.clear()
        self._wm.keyword_values.update(values_obj)
        self.wafer_view.set_bin_type(BinType.KEYWORD)
        self.statusBar().showMessage(
            f"Pushed '{label}' ({len(values_obj):,} dies) to Wafer Map."
        )

    def action_color_repaint(self) -> None:
        default_bin: int | None = None
        if self._wm is not None:
            coord = self.wafer_view.selected_coord or self._inspected_coord
            if coord is not None:
                d = self._wm.die_at(*coord)
                if d is not None:
                    default_bin = d.bin
        dlg = ColorRepaintDialog(default_bin, theme=self._theme, parent=self)
        if dlg.exec() and dlg.result_bin is not None:
            self.wafer_view.color_scheme.set_bin_colors(
                dlg.result_bin, bg=dlg.result_bg, fg=dlg.result_fg
            )
            self.wafer_view.viewport().update()

    def action_reset_colors(self) -> None:
        self.wafer_view.color_scheme.reset()
        self.wafer_view.viewport().update()

    def action_about_me(self) -> None:
        dlg = AboutMeDialog(
            self,
            theme=self._theme,
            on_check_updates=lambda: QTimer.singleShot(
                0, lambda: self._start_update_check(manual=True)
            ),
        )
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    def _start_startup_update_check(self) -> None:
        if self._is_shutting_down():
            return
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return
        if os.environ.get("VKWMAP_DISABLE_UPDATE_CHECK") == "1":
            return
        self._start_update_check(manual=False)

    def _start_update_check(self, *, manual: bool = False) -> None:
        if self._is_shutting_down():
            return
        if self._update_check_worker is not None and self._update_check_worker.is_alive():
            return
        signals = _UpdateCheckSignals(self)
        self._update_check_signals = signals
        signals.done.connect(
            self._on_update_check_done, Qt.ConnectionType.QueuedConnection
        )

        def _worker() -> None:
            res = check_latest_release()
            if not self._is_shutting_down():
                signals.done.emit(res, manual)

        self._update_check_worker = threading.Thread(
            target=_worker, name="vkwmap-update-check", daemon=True
        )
        self._update_check_worker.start()

    def _on_update_check_done(self, result_obj: object, manual: bool) -> None:
        if self._is_shutting_down() or not isinstance(result_obj, UpdateCheckResult):
            return
        if result_obj.status == "update_available" and result_obj.release is not None:
            rel = result_obj.release
            if not manual and rel.tag_name == self._settings.skipped_version:
                return
            dlg = UpdateDialog(
                rel,
                result_obj.current_version,
                theme=self._theme,
                parent=self,
            )
            try:
                dlg.exec()
                if dlg.skipped:
                    self._settings.skipped_version = rel.tag_name
                    self._settings.save()
                elif dlg.restart_requested:
                    self._restart_after_update()
            finally:
                dlg.deleteLater()
            return

        if not manual:
            return
        if result_obj.status == "up_to_date":
            QMessageBox.information(
                self,
                "Software Update",
                f"目前已經是最新版本（v{result_obj.current_version}）。",
            )
        elif result_obj.status == "no_release":
            QMessageBox.information(
                self,
                "Software Update",
                f"目前版本：v{result_obj.current_version}\nGitHub 尚未發佈任何 Release。",
            )
        else:
            QMessageBox.information(
                self,
                "Software Update",
                f"無法檢查更新：\n{result_obj.error}",
            )

    def _restart_after_update(self) -> None:
        if not is_frozen_build():
            QProcess.startDetached(sys.executable, ["-m", "vkwmap", *sys.argv[1:]])
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._closing = True
        self._shutdown_event.set()
        self._task_cancel_event.set()
        if self._progress_dlg is not None:
            pd = self._progress_dlg
            self._progress_dlg = None
            pd.mark_finished()
            pd.close()
            pd.deleteLater()
        self._close_fa_prompt()
        for dlg in list(self._datalog_dialogs.values()):
            dlg.close()
            dlg.deleteLater()
        self._datalog_dialogs.clear()
        for fa_dlg in list(self._fa_dialogs):
            fa_dlg.close()
            fa_dlg.deleteLater()
        self._fa_dialogs.clear()
        worker = self._active_worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=0.5)
        upd_worker = self._update_check_worker
        if upd_worker is not None and upd_worker.is_alive():
            upd_worker.join(timeout=0.3)
        super().closeEvent(event)
