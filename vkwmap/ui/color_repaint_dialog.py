"""Bin color repaint dialog with quick swatches and QColorDialog picker."""

from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from ..ui_common.theme import DARK_THEME, ThemeTokens
from .qt_theme import build_qt_stylesheet, svg_qicon

_SWATCHES = (
    "#00FF00",
    "#00D4FF",
    "#FFB020",
    "#FF4D8D",
    "#FFFFFF",
    "#000000",
    "#FF00FF",
    "#38BDF8",
)


class ColorRepaintDialog(QDialog):
    """Customize background and text hex colors for a specific bin number."""

    def __init__(
        self,
        default_bin: int | None = None,
        *,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._theme = theme
        self.result_bin: int | None = None
        self.result_bg: str | None = None
        self.result_fg: str | None = None

        self.setWindowTitle("Color Repaint")
        self.setWindowIcon(svg_qicon("palette", theme=theme, size=20))
        self.resize(430, 260)
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        row_bin = QHBoxLayout()
        row_bin.addWidget(QLabel("Target Bin #:", self))
        self.bin_edit = QLineEdit("" if default_bin is None else str(default_bin), self)
        self.bin_edit.setFixedWidth(120)
        row_bin.addWidget(self.bin_edit)
        row_bin.addStretch(1)
        layout.addLayout(row_bin)

        self.bg_edit = self._add_color_row(layout, "Back Color:", "#00D4FF", "Pick Back Color")
        self.fg_edit = self._add_color_row(layout, "Text Color:", "#000000", "Pick Text Color")

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_cancel = QPushButton("Cancel", self)
        btn_cancel.setIcon(svg_qicon("exit", theme=theme, size=16))
        btn_cancel.setIconSize(QSize(16, 16))
        btn_apply = QPushButton("Apply", self)
        btn_apply.setProperty("accent", "true")
        btn_apply.setIcon(svg_qicon("palette", color=theme.accent, theme=theme, size=16))
        btn_apply.setIconSize(QSize(16, 16))
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_apply)
        layout.addLayout(btn_row)

        btn_cancel.clicked.connect(self.reject)
        btn_apply.clicked.connect(self._on_apply)

    def _add_color_row(
        self,
        parent_layout: QVBoxLayout,
        label: str,
        initial: str,
        picker_title: str,
    ) -> QLineEdit:
        row = QHBoxLayout()
        row.addWidget(QLabel(label, self))
        edit = QLineEdit(initial, self)
        btn_pick = QPushButton("Pick...", self)
        row.addWidget(edit, 1)
        row.addWidget(btn_pick)
        parent_layout.addLayout(row)

        sw_row = QHBoxLayout()
        sw_row.setSpacing(6)
        for hx in _SWATCHES:
            sw = QPushButton("", self)
            sw.setFixedSize(24, 22)
            sw.setToolTip(hx)
            sw.setStyleSheet(
                f"background-color: {hx}; border: 1px solid {self._theme.border}; border-radius: 4px;"
            )
            sw.clicked.connect(lambda _checked=False, target=edit, val=hx: target.setText(val))
            sw_row.addWidget(sw)
        sw_row.addStretch(1)
        parent_layout.addLayout(sw_row)

        def _pick() -> None:
            init_col = QColor(edit.text().strip() or initial)
            chosen = QColorDialog.getColor(
                init_col if init_col.isValid() else QColor(initial),
                self,
                picker_title,
            )
            if chosen.isValid():
                edit.setText(chosen.name().upper())

        btn_pick.clicked.connect(_pick)
        return edit

    def _on_apply(self) -> None:
        raw_bin = self.bin_edit.text().strip()
        try:
            bin_num = int(raw_bin)
        except ValueError:
            QMessageBox.warning(self, "Color Repaint", "Please enter a valid integer bin number.")
            return
        self.result_bin = bin_num
        self.result_bg = self.bg_edit.text().strip() or None
        self.result_fg = self.fg_edit.text().strip() or None
        self.accept()
