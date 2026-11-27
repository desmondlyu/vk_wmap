"""Main application window matching VK_WMap.exe layout and menus."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QActionGroup, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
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

from ..core.model import BinType, Die, RangeMode, WaferMap
from ..datalog.index import DatalogStore
from ..datalog.keyword import extract_keyword_value
from ..parsers.registry import load_wafer_map
from ..reports.bin_per_site import render_bin_per_site
from ..reports.bin_summary import render_bin_summary
from ..reports.csv_export import write_csv_map
from ..reports.html_export import write_html_map, write_html_map_with_log
from ..reports.naming import default_csv_name, default_html_name
from ..settings import AppSettings
from .bin_filter import BinFilterDialog
from .datalog_view import DatalogDialog
from .keyword_dialog import KeywordDialog
from .report_dialog import ReportDialog
from .wafer_list import WaferListDialog
from .wafer_view import WaferMapWidget


class MainWindow(QMainWindow):
    """Primary VK_WMap PySide6 window."""

    def __init__(self, initial_file: Path | None = None, mode: RangeMode = "compat") -> None:
        super().__init__()
        self._settings = AppSettings.load()
        self._mode: RangeMode = mode
        self._wm: WaferMap | None = None
        self._dlog_store: DatalogStore | None = None

        self.setWindowTitle("VK_WMap")
        self.resize(1120, 700)
        self.setAcceptDrops(True)

        self._build_ui()
        self._build_menus()
        self._update_status()

        if initial_file is not None:
            self.open_file(initial_file)

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)

        root = QHBoxLayout(central)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        self.wafer_view = WaferMapWidget(central)
        self.wafer_view.dieHovered.connect(self._on_die_hovered)
        self.wafer_view.dieActivated.connect(self._on_die_activated)
        self.wafer_view.requestKeywordScan.connect(self.action_keyword_in_datalog)
        root.addWidget(self.wafer_view, 1)

        # Right side control panel matching golden_main.png (Dialog 102)
        panel = QWidget(central)
        panel.setFixedWidth(120)
        pv = QVBoxLayout(panel)
        pv.setContentsMargins(4, 12, 4, 8)
        pv.setSpacing(8)

        self.btn_open = QPushButton("Open", panel)
        self.btn_wafers = QPushButton("Wafers", panel)
        self.btn_reload = QPushButton("Reload", panel)
        self.btn_zoom_all = QPushButton("*", panel)
        self.btn_zoom_all.setToolTip("Show All (*)")
        self.btn_zoom_in = QPushButton("+", panel)
        self.btn_zoom_in.setToolTip("Zoom In (+)")
        self.btn_zoom_out = QPushButton("-", panel)
        self.btn_zoom_out.setToolTip("Zoom Out (-)")

        for b in (self.btn_open, self.btn_wafers, self.btn_reload):
            b.setMinimumHeight(32)
            pv.addWidget(b)

        pv.addSpacing(12)
        for b in (self.btn_zoom_all, self.btn_zoom_in, self.btn_zoom_out):
            b.setFixedSize(36, 30)
            pv.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)

        pv.addSpacing(12)
        lbl_xy = QLabel("X,Y", panel)
        lbl_xy.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pv.addWidget(lbl_xy)

        self.xy_edit = QLineEdit(panel)
        self.xy_edit.setReadOnly(True)
        self.xy_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pv.addWidget(self.xy_edit)

        lbl_mode = QLabel("Grid Mode", panel)
        lbl_mode.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pv.addWidget(lbl_mode)

        self.mode_combo = QComboBox(panel)
        self.mode_combo.addItem("compat", "compat")
        self.mode_combo.addItem("full", "full")
        self.mode_combo.setCurrentIndex(0 if self._mode == "compat" else 1)
        pv.addWidget(self.mode_combo)

        self.progress = QProgressBar(panel)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(16)
        pv.addWidget(self.progress)

        pv.addStretch(1)
        root.addWidget(panel)

        self.btn_open.clicked.connect(self.action_open)
        self.btn_wafers.clicked.connect(self.action_wafers)
        self.btn_reload.clicked.connect(self.action_reload)
        self.btn_zoom_all.clicked.connect(self.wafer_view.zoom_all)
        self.btn_zoom_in.clicked.connect(self.wafer_view.zoom_in)
        self.btn_zoom_out.clicked.connect(self.wafer_view.zoom_out)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_combo_changed)

    def _build_menus(self) -> None:
        mb = self.menuBar()

        # File menu (156)
        m_file = mb.addMenu("&File")
        m_file.addAction("&Open", self.action_open)
        m_file.addAction("&Wafers", self.action_wafers)
        m_file.addAction("&Reload", self.action_reload)
        m_file.addSeparator()
        m_file.addAction("E&xit", self.close)

        # Functions menu (156)
        m_func = mb.addMenu("&Functions")
        m_func.addAction("&Count", self.action_count)
        m_func.addAction("&Bin Report", self.action_bin_report)
        m_func.addAction("Bin Report/&Site", self.action_bin_report_site)
        m_func.addSeparator()
        m_func.addAction("&Excel .CSV", self.action_export_csv)
        m_func.addAction("&HTML map", self.action_export_html)
        m_func.addAction("HTML map &w/Log", self.action_export_html_log)
        m_func.addSeparator()
        m_func.addAction("&Keyword in datalog", self.action_keyword_in_datalog)

        # Zoom menu (156)
        m_zoom = mb.addMenu("&Zoom")
        m_zoom.addAction("Show &All", self.wafer_view.zoom_all)
        m_zoom.addAction("Zoom &In", self.wafer_view.zoom_in)
        m_zoom.addAction("Zoom &Out", self.wafer_view.zoom_out)

        # Mode menu (compat vs full per plan §2.1)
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

        self.setWindowTitle(wm.window_title())
        self.wafer_view.set_wafer_map(wm, keep_zoom=False)
        self.progress.setValue(100)
        self._update_status()

    def set_mode(self, mode: RangeMode) -> None:
        if mode == self._mode:
            return
        self._mode = mode
        self.mode_combo.blockSignals(True)
        self.mode_combo.setCurrentIndex(0 if mode == "compat" else 1)
        self.mode_combo.blockSignals(False)
        self.act_mode_compat.setChecked(mode == "compat")
        self.act_mode_full.setChecked(mode == "full")

        if self._wm is not None:
            self._wm = self._wm.with_mode(mode)
            self.wafer_view.set_wafer_map(self._wm, keep_zoom=False)
        self._update_status()

    def _on_mode_combo_changed(self, idx: int) -> None:
        mode: RangeMode = "compat" if idx == 0 else "full"
        self.set_mode(mode)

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
        if die is None or die.bin is None:
            self.xy_edit.setText(f"{x},{y}")
        else:
            self.xy_edit.setText(f"{x},{y} [{die.bin}]")

    def _on_die_activated(self, die: Die) -> None:
        if self._wm is None or self._dlog_store is None:
            return
        if die.site <= 0:
            QMessageBox.information(self, "Datalog", "Selected die has no site/shot metadata.")
            return
        try:
            res = self._dlog_store.extract_die(die.site, die.sysdut, die.x, die.y, die.shot)
        except Exception as exc:
            QMessageBox.warning(self, "Datalog Error", str(exc))
            return

        def reextract(with_headers: bool):
            assert self._dlog_store is not None
            return self._dlog_store.extract_die(
                die.site,
                die.sysdut,
                die.x,
                die.y,
                die.shot,
                include_shot_headers=with_headers,
                strip_prefix=with_headers,
            )

        dlg = DatalogDialog(res, die, reextract_cb=reextract, parent=self)
        dlg.exec()

    def _require_map(self) -> WaferMap | None:
        if self._wm is None:
            QMessageBox.information(self, "VK_WMap", "Please open a wafer map file first.")
            return None
        return self._wm

    def action_open(self) -> None:
        start_dir = self._settings.wafer_path or str(Path.cwd())
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open WaferMap file",
            start_dir,
            "T5830 WFM (*.wmd);;WaferMap Files (*.wmd RM*.* WM*.* RB*.* WAFERMAP.BIN);;All Files (*.*)",
        )
        if path:
            self.open_file(path)

    def action_wafers(self) -> None:
        init_dir = (
            self._wm.source.parent
            if self._wm is not None
            else (Path(self._settings.wafer_path) if self._settings.wafer_path else Path.cwd())
        )
        dlg = WaferListDialog(init_dir, parent=self)
        if dlg.exec() and dlg.selected_path is not None:
            self.open_file(dlg.selected_path)

    def action_reload(self) -> None:
        if self._wm is not None:
            self.open_file(self._wm.source)

    def action_count(self) -> None:
        wm = self._require_map()
        if wm is None:
            return
        bt = self.wafer_view.bin_type
        label = wm.bin_type_label(bt)
        dlg = BinFilterDialog(label, parent=self)
        if not dlg.exec() or dlg.bin_filter is None:
            return
        matched = dlg.bin_filter.filter_dies(wm.visible_dies(), bin_type=bt)
        self.wafer_view.set_highlight_dies(matched)
        QMessageBox.information(
            self,
            "Count",
            dlg.bin_filter.format_result_message(label, len(matched)).replace("\r\n", "\n"),
        )

    def action_bin_report(self) -> None:
        wm = self._require_map()
        if wm is None:
            return
        text = render_bin_summary(wm, self.wafer_view.bin_type)
        dlg = ReportDialog("Bin Summary", text, "BinSummary.TXT", parent=self)
        dlg.exec()

    def action_bin_report_site(self) -> None:
        wm = self._require_map()
        if wm is None:
            return
        text = render_bin_per_site(wm, self.wafer_view.bin_type)
        dlg = ReportDialog("Bin Summary per Site", text, "BinSummaryPerSite.TXT", parent=self)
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

    def action_export_html_log(self) -> None:
        wm = self._require_map()
        if wm is None or self._dlog_store is None:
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
        self.progress.setValue(0)

        def on_prog(i: int, tot: int) -> None:
            if tot > 0:
                self.progress.setValue(int(i * 100 / tot))
                if i % 25 == 0:
                    QApplication.processEvents()

        def extract_one(d: Die) -> str:
            try:
                return store.extract_die(d.site, d.sysdut, d.x, d.y, d.shot).text
            except Exception as exc:
                return f"[Error extracting datalog: {exc}]"

        write_html_map_with_log(
            wm,
            path,
            extract_fn=extract_one,
            bin_type=bt,
            colors=self.wafer_view.color_scheme,
            progress_cb=on_prog,
        )
        self.progress.setValue(100)
        QMessageBox.information(self, "HTML map w/Log", f"Saved:\n{path}")

    def action_keyword_in_datalog(self) -> None:
        wm = self._require_map()
        if wm is None or self._dlog_store is None:
            return
        dlg = KeywordDialog(self._settings, parent=self)
        if not dlg.exec() or dlg.query is None:
            return
        query = dlg.query
        dies = wm.visible_dies(require_bin=True)
        total = len(dies)
        found = 0
        wm.keyword_values.clear()
        self.progress.setValue(0)
        for idx, d in enumerate(dies, 1):
            try:
                res = self._dlog_store.extract_die(d.site, d.sysdut, d.x, d.y, d.shot)
                val = extract_keyword_value(res.lines, query)
                if val is not None:
                    wm.keyword_values[(d.x, d.y)] = val
                    found += 1
            except FileNotFoundError:
                pass
            if total > 0 and idx % 50 == 0:
                self.progress.setValue(int(idx * 100 / total))
                QApplication.processEvents()
        self.progress.setValue(100)
        self.wafer_view.set_bin_type(BinType.KEYWORD)
        QMessageBox.information(
            self,
            "Keyword in datalog",
            f"Keyword '{query.keyword}' extracted for {found} / {total} dies.",
        )
