"""Bin color repaint dialog with R/G/B contrast palette and QColorDialog picker."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from ..ui_common.theme import DARK_THEME, ThemeTokens
from .qt_theme import build_qt_stylesheet, svg_qicon

PALETTE_LABELS: tuple[str, ...] = ("R", "G", "B", "BW")

# 4 rows x 7 columns: first 3 rows place R/G/B primary colors at center (col 3)
# flanked by 3 high-contrast hues on each side; row 4 provides a 7-step grayscale.
PALETTE_ROWS: tuple[tuple[tuple[str, str], ...], ...] = (
    (
        ("#00FFFF", "Cyan"),
        ("#009688", "Teal"),
        ("#0284C7", "Cobalt"),
        ("#FF0000", "Red (Base R)"),
        ("#FF6D00", "Orange"),
        ("#FFD600", "Gold"),
        ("#A855F7", "Purple"),
    ),
    (
        ("#FF00FF", "Magenta"),
        ("#E11D48", "Crimson"),
        ("#7C3AED", "Violet"),
        ("#00FF00", "Green (Base G)"),
        ("#F59E0B", "Amber"),
        ("#0EA5E9", "Sky"),
        ("#8B4513", "Brown"),
    ),
    (
        ("#FFFF00", "Yellow"),
        ("#FF5722", "Coral"),
        ("#84CC16", "Lime"),
        ("#0000FF", "Blue (Base B)"),
        ("#EC4899", "Pink"),
        ("#14B8A6", "Mint"),
        ("#4F46E5", "Indigo"),
    ),
    (
        ("#FFFFFF", "White"),
        ("#E2E8F0", "Light Silver"),
        ("#CBD5E1", "Cool Gray"),
        ("#94A3B8", "Mid Gray"),
        ("#64748B", "Slate Gray"),
        ("#334155", "Charcoal"),
        ("#000000", "Black"),
    ),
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
        self.resize(510, 400)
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

        self.bg_edit, self.bg_swatches = self._add_color_row(
            layout, "Back Color:", "#00FFFF", "Pick Back Color"
        )
        self.fg_edit, self.fg_swatches = self._add_color_row(
            layout, "Text Color:", "#000000", "Pick Text Color"
        )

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
    ) -> tuple[QLineEdit, list[QPushButton]]:
        row = QHBoxLayout()
        row.addWidget(QLabel(label, self))
        edit = QLineEdit(initial, self)
        btn_pick = QPushButton("Pick...", self)
        row.addWidget(edit, 1)
        row.addWidget(btn_pick)
        parent_layout.addLayout(row)

        grid = QGridLayout()
        grid.setContentsMargins(0, 2, 0, 2)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(4)
        swatches: list[QPushButton] = []

        for r_idx, (row_lbl_text, swatches_row) in enumerate(
            zip(PALETTE_LABELS, PALETTE_ROWS)
        ):
            row_lbl = QLabel(row_lbl_text, self)
            row_lbl.setFixedWidth(22)
            row_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row_lbl.setStyleSheet(
                f"font-size: 8pt; font-weight: 700; color: {self._theme.text_secondary};"
            )
            grid.addWidget(row_lbl, r_idx, 0)
            for c_idx, (hx, name) in enumerate(swatches_row):
                sw = QPushButton("", self)
                sw.setFixedSize(30, 20)
                sw.setToolTip(f"{name} ({hx})")
                sw.setProperty("swatch_hex", hx)
                is_rgb_base = r_idx < 3 and c_idx == 3
                border = (
                    f"2px solid {self._theme.text_primary}"
                    if is_rgb_base
                    else f"1px solid {self._theme.border}"
                )
                sw.setStyleSheet(
                    f"background-color: {hx}; border: {border}; "
                    "border-radius: 4px; padding: 0px;"
                )
                sw.clicked.connect(
                    lambda _checked=False, target=edit, val=hx: target.setText(val)
                )
                grid.addWidget(sw, r_idx, c_idx + 1)
                swatches.append(sw)

        grid.setColumnStretch(8, 1)
        parent_layout.addLayout(grid)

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
        return edit, swatches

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
