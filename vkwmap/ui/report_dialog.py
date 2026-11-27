"""Monospace text report dialog for Bin Summary & Bin Summary per Site."""

from __future__ import annotations

from pathlib import Path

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


class ReportDialog(QDialog):
    """Read-only ASCII report viewer with Copy and Save."""

    def __init__(
        self,
        title: str,
        text: str,
        default_filename: str,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._default_filename = default_filename
        self.setWindowTitle(title)
        self.resize(620, 520)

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
