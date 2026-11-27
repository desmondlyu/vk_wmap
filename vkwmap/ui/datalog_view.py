"""Datalog viewer dialog (`CDataLog`, Dialog 132) with SVG toolbar icons."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize
from PySide6.QtGui import QFont, QKeySequence, QShortcut, QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QApplication,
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
from ..ui_common.theme import DARK_THEME, ThemeTokens
from .qt_theme import build_qt_stylesheet, svg_qicon


class DatalogDialog(QDialog):
    """Single-die datalog viewer matching VK_WMap.exe layout (no Orig headers toggle)."""

    def __init__(
        self,
        result: DatalogExtractResult,
        die: Die,
        *,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._result = result
        self._die = die
        self._theme = theme

        self.setWindowTitle(result.window_title())
        self.setWindowIcon(svg_qicon("export_html_log", theme=theme, size=20))
        self.resize(900, 620)
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.editor = QPlainTextEdit(self)
        self.editor.setReadOnly(True)
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.setFont(QFont("Consolas", 9))
        self.editor.setPlainText(result.text)
        layout.addWidget(self.editor, 1)

        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.btn_copy = QPushButton("", self)
        self.btn_copy.setToolTip("Copy text to clipboard (Alt+C)")
        self.btn_save = QPushButton("", self)
        self.btn_save.setToolTip("Save text to file (Alt+S)")
        self.btn_exit = QPushButton("", self)
        self.btn_exit.setToolTip("Exit (Alt+E)")
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("Find text (Ctrl+F)...")
        self.btn_next = QPushButton("", self)
        self.btn_next.setToolTip("Find Next (F3)")
        self.btn_prev = QPushButton("", self)
        self.btn_prev.setToolTip("Find Previous (F2)")
        self.btn_home = QPushButton("Home", self)
        self.btn_home.setToolTip("Go to Home of the text (Ctrl+Home)")
        self.btn_end = QPushButton("End", self)
        self.btn_end.setToolTip("Go to End of the text (Ctrl+End)")

        icon_map = (
            (self.btn_copy, "copy"),
            (self.btn_save, "save"),
            (self.btn_exit, "exit"),
            (self.btn_next, "find_next"),
            (self.btn_prev, "find_prev"),
            (self.btn_home, "home"),
            (self.btn_end, "end"),
        )
        for btn, icon_name in icon_map:
            btn.setIcon(svg_qicon(icon_name, theme=theme, size=18))
            btn.setIconSize(QSize(18, 18))

        for btn in (self.btn_copy, self.btn_save, self.btn_exit, self.btn_next, self.btn_prev):
            btn.setFixedSize(36, 34)
        for btn in (self.btn_home, self.btn_end):
            btn.setFixedSize(78, 24)
            btn.setStyleSheet("padding: 1px 6px;")

        nav_stack = QVBoxLayout()
        nav_stack.setSpacing(2)
        nav_stack.setContentsMargins(0, 0, 0, 0)
        nav_stack.addWidget(self.btn_home)
        nav_stack.addWidget(self.btn_end)

        controls.addWidget(self.btn_copy)
        controls.addWidget(self.btn_save)
        controls.addWidget(self.btn_exit)
        controls.addWidget(self.search_edit, 1)
        controls.addWidget(self.btn_next)
        controls.addWidget(self.btn_prev)
        controls.addLayout(nav_stack)
        layout.addLayout(controls)

        self.btn_copy.clicked.connect(self._copy_all)
        self.btn_save.clicked.connect(self._save_to_file)
        self.btn_exit.clicked.connect(self.close)
        self.btn_next.clicked.connect(self.find_next)
        self.btn_prev.clicked.connect(self.find_prev)
        self.btn_home.clicked.connect(self.go_home)
        self.btn_end.clicked.connect(self.go_end)
        self.search_edit.returnPressed.connect(self.find_next)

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
