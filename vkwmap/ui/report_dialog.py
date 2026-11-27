"""Monospace text report dialog for Bin Summary & Bin Summary per Site."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from ..ui_common.theme import DARK_THEME, ThemeTokens
from .qt_theme import build_qt_stylesheet, svg_qicon


class ReportDialog(QDialog):
    """Read-only ASCII report viewer with Copy and Save."""

    def __init__(
        self,
        title: str,
        text: str,
        default_filename: str,
        *,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._default_filename = default_filename
        self.setWindowTitle(title)
        self.setWindowIcon(svg_qicon("bin_report", theme=theme, size=20))
        self.resize(620, 520)
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)
        self.editor = QPlainTextEdit(self)
        self.editor.setReadOnly(True)
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.setFont(QFont("Consolas", 10))
        self.editor.setPlainText(text.replace("\r\n", "\n"))
        layout.addWidget(self.editor, 1)

        row = QHBoxLayout()
        btn_copy = QPushButton("&Copy", self)
        btn_save = QPushButton("&Save", self)
        btn_close = QPushButton("&Close", self)
        for btn, icon_name in ((btn_copy, "copy"), (btn_save, "save"), (btn_close, "exit")):
            btn.setIcon(svg_qicon(icon_name, theme=theme, size=16))
            btn.setIconSize(QSize(16, 16))
        row.addWidget(btn_copy)
        row.addWidget(btn_save)
        row.addStretch(1)
        row.addWidget(btn_close)
        layout.addLayout(row)

        btn_copy.clicked.connect(lambda: QApplication.clipboard().setText(self.editor.toPlainText()))
        btn_save.clicked.connect(self._save)
        btn_close.clicked.connect(self.close)

    def _save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Report",
            self._default_filename,
            "Text Files (*.txt);;All Files (*.*)",
        )
        if not path:
            return
        raw = self.editor.toPlainText().replace("\n", "\r\n")
        Path(path).write_bytes(raw.encode("utf-8"))
