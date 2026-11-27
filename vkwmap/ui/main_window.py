"""Main PySide6 application window with semiconductor ATE UI layout."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..core.model import BinType, Die, RangeMode, WaferMap
from ..datalog.index import DatalogStore
from ..parsers.registry import load_wafer_map
from ..reports.bin_per_site import render_bin_per_site
from ..reports.bin_summary import render_bin_summary
from ..reports.csv_export import write_csv_map
from ..reports.html_export import write_html_map, write_html_map_with_log
from ..reports.naming import default_csv_name, default_html_name
from ..settings import AppSettings
from ..ui_common.theme import DARK_THEME, LIGHT_THEME, ThemeTokens, compute_wafer_kpis
from .bin_filter import BinFilterDialog
from .color_repaint_dialog import ColorRepaintDialog
from .datalog_view import DatalogDialog
from .keyword_dialog import KeywordDialog
from .qt_theme import build_qt_stylesheet, svg_qicon, svg_qpixmap
from .report_dialog import ReportDialog
from .wafer_list import WaferListDialog
from .wafer_view import WaferMapWidget


class _TaskSignals(QObject):
    """Cross-thread signals for non-blocking datalog/export workers."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(str)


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
        self._busy = False
        self._inspected_coord: tuple[int, int] | None = None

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

    def _is_cancelled(self) -> bool:
        return self._closing or self._shutdown_event.is_set() or self._task_cancel_event.is_set()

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
        lay.setContentsMargins(10, 9, 10, 10)
        lay.setSpacing(6)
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

        self.btn_count = self._make_btn("Count", "count", toolbar, self.action_count)
        self.btn_bin_report = self._make_btn(
            "Bin Report", "bin_report", toolbar, self.action_bin_report
        )
        self.btn_bin_per_site = self._make_btn(
            "Per Site", "bin_per_site", toolbar, self.action_bin_report_site
        )
        self.btn_export_csv = self._make_btn(
            "CSV", "export_csv", toolbar, self.action_export_csv
        )
        self.btn_export_html = self._make_btn(
            "HTML", "export_html", toolbar, self.action_export_html
        )
        self.btn_export_html_log = self._make_btn(
            "HTML w/Log", "export_html_log", toolbar, self.action_export_html_log
        )
        self.btn_keyword = self._make_btn(
            "Keyword", "keyword", toolbar, self.action_keyword_in_datalog
        )

        for w in (
            self.btn_open,
            self.btn_wafers,
            self.btn_reload,
            divider,
            self.btn_count,
            self.btn_bin_report,
            self.btn_bin_per_site,
            self.btn_export_csv,
            self.btn_export_html,
            self.btn_export_html_log,
            self.btn_keyword,
        ):
            if isinstance(w, QPushButton):
                w.setFixedHeight(30)
            tb_lay.addWidget(w)
        tb_lay.addStretch(1)
        root.addWidget(toolbar)

        # 3. Main Content Split (Wafer Canvas Left + 4-Card Inspector/Control Panel Right)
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
        rp_outer = QVBoxLayout(right_panel)
        rp_outer.setContentsMargins(0, 0, 0, 0)
        rp_outer.setSpacing(0)

        scroll = QScrollArea(right_panel)
        scroll.setObjectName("rightScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        scroll_body = QWidget()
        scroll_body.setObjectName("rightScrollBody")
        pv = QVBoxLayout(scroll_body)
        pv.setContentsMargins(8, 8, 8, 8)
        pv.setSpacing(8)

        # Card 1: Viewport Zoom
        zoom_card, zoom_lay = self._make_side_card("VIEWPORT ZOOM", scroll_body)
        zoom_btn_row = QHBoxLayout()
        zoom_btn_row.setSpacing(6)
        self.btn_zoom_all = self._make_btn(
            "*", "zoom_all", zoom_card, self.wafer_view.zoom_all, tooltip="Show All (*)"
        )
        self.btn_zoom_in = self._make_btn(
            "+", "zoom_in", zoom_card, self.wafer_view.zoom_in, tooltip="Zoom In (+)"
        )
        self.btn_zoom_out = self._make_btn(
            "-", "zoom_out", zoom_card, self.wafer_view.zoom_out, tooltip="Zoom Out (-)"
        )
        for b in (self.btn_zoom_all, self.btn_zoom_in, self.btn_zoom_out):
            b.setMinimumWidth(0)
            b.setFixedHeight(30)
            zoom_btn_row.addWidget(b, 1)
        zoom_lay.addLayout(zoom_btn_row)

        zoom_hint_row = QHBoxLayout()
        zoom_hint_row.setSpacing(6)
        self.zoom_hint_icon = QLabel(zoom_card)
        self.zoom_hint_icon.setFixedSize(14, 14)
        self.zoom_hint_icon.setStyleSheet("background: transparent;")
        zoom_hint_lbl = QLabel("Drag box · Dbl-click datalog", zoom_card)
        zoom_hint_lbl.setObjectName("inspectorKey")
        zoom_hint_row.addWidget(self.zoom_hint_icon)
        zoom_hint_row.addWidget(zoom_hint_lbl, 1)
        zoom_lay.addLayout(zoom_hint_row)
        pv.addWidget(zoom_card)

        # Card 2: Die Inspector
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

        # Card 3: Grid Range Mode
        mode_card, mode_lay = self._make_side_card("GRID RANGE MODE", scroll_body)
        mode_row = QHBoxLayout()
        mode_row.setSpacing(6)
        self.btn_mode_compat = QPushButton("compat", mode_card)
        self.btn_mode_full = QPushButton("full", mode_card)
        for btn, mode_name in (
            (self.btn_mode_compat, "compat"),
            (self.btn_mode_full, "full"),
        ):
            btn.setCheckable(True)
            btn.setProperty("segment", "true")
            btn.setChecked(self._mode == mode_name)
            btn.setMinimumWidth(0)
            btn.setFixedHeight(30)
            btn.clicked.connect(lambda _checked=False, m=mode_name: self.set_mode(m))
            mode_row.addWidget(btn, 1)
        mode_lay.addLayout(mode_row)
        pv.addWidget(mode_card)

        # Card 4: Display Field & Colors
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
        scroll.setWidget(scroll_body)
        rp_outer.addWidget(scroll)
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
        self._reg_action(m_func.addAction("&HTML map", self.action_export_html), "export_html")
        self._reg_action(m_func.addAction("HTML map &w/Log", self.action_export_html_log), "export_html_log")
        m_func.addSeparator()
        self._reg_action(m_func.addAction("&Keyword in datalog", self.action_keyword_in_datalog), "keyword")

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

    def _reg_action(self, action: QAction, icon_name: str) -> QAction:
        self._themed_icons.append((action, icon_name, 16))
        return action

    def _apply_theme(self) -> None:
        t = self._theme
        self.setStyleSheet(build_qt_stylesheet(t))
        self.setWindowIcon(svg_qicon("wafer_brand", theme=t, size=24))
        self.brand_icon_lbl.setPixmap(svg_qpixmap("wafer_brand", theme=t, size=26))
        self.zoom_hint_icon.setPixmap(svg_qpixmap("box_zoom", color=t.accent, theme=t, size=14))
        self.wafer_view.set_backdrop_color(t.canvas_backdrop)

        for target, icon_name, sz in self._themed_icons:
            target.setIcon(svg_qicon(icon_name, theme=t, size=sz))  # type: ignore[attr-defined]
        for btn, icon_name, sz in self._themed_accent_icons:
            btn.setIcon(svg_qicon(icon_name, color=t.accent, theme=t, size=sz))

        theme_icon = "theme_light" if t.is_dark else "theme_dark"
        self.btn_theme.setIcon(svg_qicon(theme_icon, theme=t, size=16))
        self.btn_theme.setText("Light" if t.is_dark else "Dark")
        self.act_toggle_theme.setIcon(svg_qicon(theme_icon, theme=t, size=16))
        self._update_kpis()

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
        self._settings.wafer_path = str(p.parent)
        self._settings.save()
        self._inspected_coord = None

        self.setWindowTitle(wm.window_title())
        self.wafer_view.set_wafer_map(wm, keep_zoom=False)
        self.progress.setValue(100)
        self._update_kpis()
        self._update_inspector(None, None, None)
        self._update_status()

    def set_mode(self, mode: RangeMode) -> None:
        if mode == self._mode:
            return
        self._mode = mode
        self.btn_mode_compat.setChecked(mode == "compat")
        self.btn_mode_full.setChecked(mode == "full")
        self.act_mode_compat.setChecked(mode == "compat")
        self.act_mode_full.setChecked(mode == "full")

        if self._wm is not None:
            self._wm = self._wm.with_mode(mode)
            self.wafer_view.set_wafer_map(self._wm, keep_zoom=False)
        self._update_kpis()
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

    def _on_die_activated(self, die: Die) -> None:
        if self._wm is None or self._dlog_store is None:
            return
        if die.site <= 0:
            QMessageBox.information(self, "Datalog", "Selected die has no site/shot metadata.")
            return
        try:
            res = self._dlog_store.extract_die(
                die.site,
                die.sysdut,
                die.x,
                die.y,
                die.shot,
                include_shot_headers=True,
                strip_prefix=True,
                cancel_check=self._is_cancelled,
            )
        except Exception as exc:
            QMessageBox.warning(self, "Datalog Error", str(exc))
            return

        dlg = DatalogDialog(res, die, theme=self._theme, parent=self)
        dlg.exec()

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
        text = render_bin_summary(wm, self.wafer_view.bin_type)
        dlg = ReportDialog("Bin Summary", text, "BinSummary.TXT", theme=self._theme, parent=self)
        dlg.exec()

    def action_bin_report_site(self) -> None:
        wm = self._require_map()
        if wm is None:
            return
        text = render_bin_per_site(wm, self.wafer_view.bin_type)
        dlg = ReportDialog(
            "Bin Summary per Site", text, "BinSummaryPerSite.TXT", theme=self._theme, parent=self
        )
        dlg.exec()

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

    def action_export_html(self) -> None:
        wm = self._require_map()
        if wm is None:
            return
        bt = self.wafer_view.bin_type
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save HTML map",
            default_html_name(wm, bt, with_log=False),
            "HTML Files (*.html *.htm);;All Files (*.*)",
        )
        if not path:
            return
        write_html_map(wm, path, bin_type=bt, colors=self.wafer_view.color_scheme)
        QMessageBox.information(self, "HTML map", f"Saved:\n{path}")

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
            on_done(result)

        def _on_failed(err: str) -> None:
            self._active_worker = None
            signals.deleteLater()
            if self._closing or self._shutdown_event.is_set():
                return
            self._set_busy(False, f"{progress_prefix} failed", 0)
            on_error(err)

        signals.progress.connect(_on_progress)
        signals.finished.connect(_on_finished)
        signals.failed.connect(_on_failed)

        def _runner() -> None:
            try:
                res = work_fn(signals)
            except Exception as exc:
                if not (self._closing or self._shutdown_event.is_set()):
                    signals.failed.emit(str(exc))
                return
            if not (self._closing or self._shutdown_event.is_set()):
                signals.finished.emit(res)

        worker = threading.Thread(target=_runner, daemon=True, name=name)
        self._active_worker = worker
        worker.start()

    def action_export_html_log(self) -> None:
        wm = self._require_map()
        if wm is None or self._dlog_store is None:
            return
        if self._busy:
            QMessageBox.information(self, "HTML map w/Log", "Another background task is already running.")
            return
        bt = self.wafer_view.bin_type
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save HTML map w/Log",
            default_html_name(wm, bt, with_log=True),
            "HTML Files (*.html *.htm);;All Files (*.*)",
        )
        if not path:
            return

        store = self._dlog_store
        colors = self.wafer_view.color_scheme

        def _work(sig: _TaskSignals) -> Path | None:
            def extract_one(d: Die) -> str:
                if self._is_cancelled():
                    return ""
                try:
                    return store.extract_die(
                        d.site,
                        d.sysdut,
                        d.x,
                        d.y,
                        d.shot,
                        include_shot_headers=True,
                        strip_prefix=True,
                        cancel_check=self._is_cancelled,
                    ).text
                except Exception as exc:
                    return f"[Error extracting datalog: {exc}]"

            return write_html_map_with_log(
                wm,
                path,
                extract_fn=extract_one,
                bin_type=bt,
                colors=colors,
                progress_cb=lambda i, tot: sig.progress.emit(i, tot),
                cancel_check=self._is_cancelled,
            )

        def _done(out_path: object) -> None:
            if out_path is None or self._task_cancel_event.is_set():
                self._set_busy(False, "HTML export cancelled.", 0)
                return
            self._set_busy(False, f"Saved {Path(str(out_path)).name}", 100)
            QMessageBox.information(self, "HTML map w/Log", f"Saved:\n{out_path}")

        self._start_background_task(
            name="vkwmap-html-log",
            initial_status="Exporting HTML map w/Log...",
            work_fn=_work,
            on_done=_done,
            on_error=lambda err: QMessageBox.warning(self, "HTML Export Error", err),
            progress_prefix="Exporting HTML map w/Log",
        )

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

    def closeEvent(self, event: QCloseEvent) -> None:
        self._closing = True
        self._shutdown_event.set()
        self._task_cancel_event.set()
        worker = self._active_worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=0.5)
        super().closeEvent(event)
