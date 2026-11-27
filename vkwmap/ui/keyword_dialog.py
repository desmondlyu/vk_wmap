"""Keyword in datalog dialog (`InputStringBox`, Dialog 162)."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSlider,
    QVBoxLayout,
)

from ..datalog.keyword import KeywordMode, KeywordQuery
from ..settings import AppSettings
from ..ui_common.theme import DARK_THEME, ThemeTokens
from .qt_theme import build_qt_stylesheet, svg_qicon


class KeywordDialog(QDialog):
    """Input String dialog for extracting values from per-die datalogs."""

    def __init__(
        self,
        settings: AppSettings,
        *,
        theme: ThemeTokens = DARK_THEME,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Input String")
        self.setWindowIcon(svg_qicon("keyword", theme=theme, size=20))
        self.resize(460, 260)
        self._settings = settings
        self.query: KeywordQuery | None = None
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)

        row_kw = QHBoxLayout()
        row_kw.addWidget(QLabel("Keyword :", self))
        self.kw_edit = QLineEdit(settings.keyword, self)
        btn_clear_kw = QPushButton("", self)
        btn_clear_kw.setToolTip("Clear keyword")
        btn_clear_kw.setIcon(svg_qicon("clear", theme=theme, size=15))
        btn_clear_kw.setIconSize(QSize(15, 15))
        btn_clear_kw.setFixedWidth(28)
        btn_clear_kw.clicked.connect(self.kw_edit.clear)
        row_kw.addWidget(self.kw_edit, 1)
        row_kw.addWidget(btn_clear_kw)
        layout.addLayout(row_kw)

        row_sub = QHBoxLayout()
        row_sub.addWidget(QLabel("Sub Keyword :", self))
        self.sub_edit = QLineEdit(settings.sub_keyword, self)
        btn_clear_sub = QPushButton("", self)
        btn_clear_sub.setToolTip("Clear sub keyword")
        btn_clear_sub.setIcon(svg_qicon("clear", theme=theme, size=15))
        btn_clear_sub.setIconSize(QSize(15, 15))
        btn_clear_sub.setFixedWidth(28)
        btn_clear_sub.clicked.connect(self.sub_edit.clear)
        row_sub.addWidget(self.sub_edit, 1)
        row_sub.addWidget(btn_clear_sub)
        layout.addLayout(row_sub)

        self.chk_whole = QCheckBox("Match &whole word", self)
        self.chk_whole.setChecked(settings.whole_word)
        layout.addWidget(self.chk_whole)

        grp = QGroupBox("Value", self)
        grp_layout = QVBoxLayout(grp)

        self.rb_eol = QRadioButton("End of Line", grp)
        self.rb_number = QRadioButton("Number", grp)
        self.rb_length = QRadioButton("Length", grp)
        self.rb_span = QRadioButton("SpanExcluding", grp)

        btn_grp = QButtonGroup(grp)
        for rb in (self.rb_eol, self.rb_number, self.rb_length, self.rb_span):
            btn_grp.addButton(rb)

        sel = settings.keyword_sel
        (self.rb_eol, self.rb_number, self.rb_length, self.rb_span)[
            sel if 0 <= sel <= 3 else 0
        ].setChecked(True)

        grp_layout.addWidget(self.rb_eol)
        grp_layout.addWidget(self.rb_number)

        row_len = QHBoxLayout()
        row_len.addWidget(self.rb_length)
        self.len_slider = QSlider(Qt.Orientation.Horizontal, grp)
        self.len_slider.setRange(1, 128)
        self.len_slider.setValue(max(1, settings.keyword_len))
        self.len_edit = QLineEdit(str(self.len_slider.value()), grp)
        self.len_edit.setFixedWidth(50)
        self.len_slider.valueChanged.connect(lambda v: self.len_edit.setText(str(v)))
        row_len.addWidget(self.len_slider, 1)
        row_len.addWidget(self.len_edit)
        grp_layout.addLayout(row_len)

        row_span = QHBoxLayout()
        row_span.addWidget(self.rb_span)
        self.excl_edit = QLineEdit(settings.exclude_chars, grp)
        row_span.addWidget(self.excl_edit, 1)
        grp_layout.addLayout(row_span)

        layout.addWidget(grp)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        layout.addWidget(buttons)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

    def _on_accept(self) -> None:
        kw = self.kw_edit.text().strip()
        if not kw:
            QMessageBox.warning(self, "Input String", "Keyword cannot be empty.")
            return
        try:
            length_val = max(1, int(self.len_edit.text().strip()))
        except ValueError:
            length_val = self.len_slider.value()

        mode: KeywordMode
        sel = 0
        if self.rb_number.isChecked():
            mode = "number"
            sel = 1
        elif self.rb_length.isChecked():
            mode = "length"
            sel = 2
        elif self.rb_span.isChecked():
            mode = "span_excluding"
            sel = 3
        else:
            mode = "eol"
            sel = 0

        excl = self.excl_edit.text() or ",;_+-*/"
        self.query = KeywordQuery(
            keyword=kw,
            sub_keyword=self.sub_edit.text().strip(),
            whole_word=self.chk_whole.isChecked(),
            mode=mode,
            length=length_val,
            exclude_chars=excl,
        )

        self._settings.keyword = kw
        self._settings.sub_keyword = self.query.sub_keyword
        self._settings.keyword_sel = sel
        self._settings.keyword_len = length_val
        self._settings.whole_word = self.query.whole_word
        self._settings.exclude_chars = excl
        self._settings.save()
        self.accept()
