"""Wafers folder list dialog (`CFileLoader`, Dialog 144)."""

from __future__ import annotations

import fnmatch
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..parsers.t5830_wmd import read_wmd_header
from ..ui_common.theme import DARK_THEME, ThemeTokens
from .qt_theme import build_qt_stylesheet, svg_qicon

_PATTERNS = ("*.wmd", "wm*.*", "rm*.*", "rb*.*")


class WaferListDialog(QDialog):
    """Folder scanner showing available wafer map files (`CFileLoader`)."""

    def __init__(
        self,
        initial_dir: Path | None = None,
        *,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Wafers")
        self.setWindowIcon(svg_qicon("wafers", theme=theme, size=20))
        self.resize(740, 420)
        self.selected_path: Path | None = None
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        self.btn_path = QPushButton("&Path", self)
        self.btn_path.setIcon(svg_qicon("path", theme=theme, size=16))
        self.btn_path.setIconSize(QSize(16, 16))
        self.path_edit = QLineEdit(str(initial_dir) if initial_dir else "", self)
        top.addWidget(self.btn_path)
        top.addWidget(self.path_edit, 1)
        layout.addLayout(top)

        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(
            ["WMap Version", "File Name", "Stop Time", "Sort Step", "Wafer"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        layout.addWidget(buttons)

        self.btn_path.clicked.connect(self._browse_dir)
        self.path_edit.returnPressed.connect(self.refresh_list)
        self.table.itemDoubleClicked.connect(lambda _item: self._accept_selected())
        buttons.accepted.connect(self._accept_selected)
        buttons.rejected.connect(self.reject)

        if initial_dir and initial_dir.is_dir():
            self.refresh_list()

    def _browse_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Please select wafermap path:",
            self.path_edit.text() or str(Path.cwd()),
        )
        if chosen:
            self.path_edit.setText(chosen)
            self.refresh_list()

    def refresh_list(self) -> None:
        folder = Path(self.path_edit.text().strip())
        self.table.setRowCount(0)
        if not folder.is_dir():
            return

        files: list[Path] = []
        for p in sorted(folder.iterdir()):
            if not p.is_file():
                continue
            nl = p.name.lower()
            if any(fnmatch.fnmatch(nl, pat) for pat in _PATTERNS):
                files.append(p)

        self.table.setRowCount(len(files))
        for row, fp in enumerate(files):
            if fp.suffix.lower() == ".wmd":
                meta = read_wmd_header(fp)
                ver = f"T5830 {meta['revision']}".strip()
                end_str = ""
                if meta["endtime"].isdigit() and int(meta["endtime"]) > 0:
                    dt = datetime.fromtimestamp(int(meta["endtime"]), tz=timezone.utc)
                    end_str = dt.strftime("%Y/%m/%d %H:%M:%S [UTC]")
                sort_str = meta["sort"]
                wafer_str = f"{meta['lotno']}-{meta['waferno']}".strip("-")
            else:
                ver = "Binary/Stub"
                end_str = ""
                sort_str = ""
                wafer_str = ""

            vals = [ver, fp.name, end_str, sort_str, wafer_str]
            for col, text in enumerate(vals):
                item = QTableWidgetItem(text)
                if col == 1:
                    item.setData(Qt.ItemDataRole.UserRole, str(fp))
                self.table.setItem(row, col, item)

    def _accept_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        item = self.table.item(row, 1)
        if item is None:
            return
        self.selected_path = Path(item.data(Qt.ItemDataRole.UserRole))
        self.accept()
