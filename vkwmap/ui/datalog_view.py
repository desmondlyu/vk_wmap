"""Datalog viewer dialog (`CDataLog`, Dialog 132)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QKeySequence, QShortcut, QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from ..core.model import Die
from ..datalog.index import DatalogExtractResult


class DatalogDialog(QDialog):
    """Single-die datalog viewer with Copy, Save, Find Next/Prev, Home/End."""

    def __init__(
        self,
        result: DatalogExtractResult,
        die: Die,
        *,
        reextract_cb: Callable[[bool], DatalogExtractResult] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._result = result
        self._die = die
        self._reextract_cb = reextract_cb

        self.setWindowTitle(result.window_title())
        self.resize(820, 620)

        layout = QVBoxLayout(self)

        self.editor = QPlainTextEdit(self)
        self.editor.setReadOnly(True)
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.setFont(QFont("Consolas", 9))
        self.editor.setPlainText(result.text)
        layout.addWidget(self.editor, 1)

        controls = QHBoxLayout()
        self.btn_copy = QPushButton("&Copy", self)
        self.btn_save = QPushButton("&Save", self)
        self.btn_exit = QPushButton("&Exit", self)
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("Find text (Ctrl+F)...")
        self.btn_next = QPushButton("Find &Next", self)
        self.btn_prev = QPushButton("Find &Previous", self)
        self.btn_home = QPushButton("Home", self)
        self.btn_end = QPushButton("End", self)
        self.chk_headers = QCheckBox("Orig headers", self)
        self.chk_headers.setEnabled(reextract_cb is not None)

        controls.addWidget(self.btn_copy)
        controls.addWidget(self.btn_save)
        controls.addWidget(self.btn_exit)
        controls.addWidget(self.search_edit, 1)
        controls.addWidget(self.btn_next)
        controls.addWidget(self.btn_prev)
        controls.addWidget(self.btn_home)
        controls.addWidget(self.btn_end)
        controls.addWidget(self.chk_headers)
        layout.addLayout(controls)

        self.btn_copy.clicked.connect(self._copy_all)
        self.btn_save.clicked.connect(self._save_to_file)
        self.btn_exit.clicked.connect(self.close)
        self.btn_next.clicked.connect(self.find_next)
        self.btn_prev.clicked.connect(self.find_prev)
        self.btn_home.clicked.connect(self.go_home)
        self.btn_end.clicked.connect(self.go_end)
        self.search_edit.returnPressed.connect(self.find_next)
        self.chk_headers.toggled.connect(self._toggle_headers)

        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)
        QShortcut(QKeySequence("F3"), self, activated=self.find_next)
        QShortcut(QKeySequence("F2"), self, activated=self.find_prev)
        QShortcut(QKeySequence("Ctrl+Home"), self, activated=self.go_home)
        QShortcut(QKeySequence("Ctrl+End"), self, activated=self.go_end)

    def _focus_search(self) -> None:
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    def _copy_all(self) -> None:
        QApplication.clipboard().setText(self.editor.toPlainText())

    def _save_to_file(self) -> None:
        dbin = self._die.bin if self._die.bin is not None else 0
        default_name = self._result.default_save_name(dbin)
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Datalog",
            default_name,
            "Text Files (*.txt);;All Files (*.*)",
        )
        if not path:
            return
        Path(path).write_text(self.editor.toPlainText(), encoding="utf-8")

    def find_next(self) -> None:
        needle = self.search_edit.text()
        if not needle:
            return
        if not self.editor.find(needle):
            cursor = self.editor.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            self.editor.setTextCursor(cursor)
            if not self.editor.find(needle):
                QMessageBox.information(self, "Find", f"Not found: {needle}")

    def find_prev(self) -> None:
        needle = self.search_edit.text()
        if not needle:
            return
        flags = QTextDocument.FindFlag.FindBackward
        if not self.editor.find(needle, flags):
            cursor = self.editor.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            self.editor.setTextCursor(cursor)
            if not self.editor.find(needle, flags):
                QMessageBox.information(self, "Find", f"Not found: {needle}")

    def go_home(self) -> None:
        cursor = self.editor.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.editor.setTextCursor(cursor)

    def go_end(self) -> None:
        cursor = self.editor.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.editor.setTextCursor(cursor)

    def _toggle_headers(self, checked: bool) -> None:
        if self._reextract_cb is None:
            return
        self._result = self._reextract_cb(checked)
        self.setWindowTitle(self._result.window_title())
        self.editor.setPlainText(self._result.text)
