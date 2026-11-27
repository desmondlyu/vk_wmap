"""Bin filter dialog (`MyInputBox`, Dialog 157)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QRadioButton,
    QVBoxLayout,
)

from ..core.binspec import BinFilter
from ..ui_common.theme import DARK_THEME, ThemeTokens
from .qt_theme import build_qt_stylesheet, svg_qicon


class BinFilterDialog(QDialog):
    """Input Box for Count (`match` / `not match`, e.g. `1-10,15,100`)."""

    def __init__(
        self,
        bin_type_name: str,
        *,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Input Box")
        self.setWindowIcon(svg_qicon("count", theme=theme, size=20))
        self.resize(360, 150)
        self.bin_filter: BinFilter | None = None
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"{bin_type_name} :", self))

        radios = QHBoxLayout()
        self.rb_match = QRadioButton("match", self)
        self.rb_not_match = QRadioButton("not match", self)
        self.rb_match.setChecked(True)
        group = QButtonGroup(self)
        group.addButton(self.rb_match)
        group.addButton(self.rb_not_match)
        radios.addWidget(self.rb_match)
        radios.addWidget(self.rb_not_match)
        radios.addStretch(1)
        layout.addLayout(radios)

        self.input_edit = QLineEdit(self)
        layout.addWidget(self.input_edit)

        hint = QLabel("(support multiple bin numbers. For example: 1-10,15,100)", self)
        layout.addWidget(hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        layout.addWidget(buttons)

        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

    def _on_accept(self) -> None:
        try:
            self.bin_filter = BinFilter(
                spec=self.input_edit.text(),
                match=self.rb_match.isChecked(),
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Input Error", str(exc))
            return
        self.accept()
