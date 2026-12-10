"""Shared Qt SVG icon/pixmap renderer and semiconductor dark/light QSS stylesheets."""

from __future__ import annotations

import sys
import tempfile
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from ..ui_common.icons import svg_bytes
from ..ui_common.theme import DARK_THEME, ThemeTokens

_CHECKMARK_SVG_TEMPLATE = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="32" height="32">'
    '<path d="M 4.5 12.5 L 9.8 17.5 L 19.5 6.8" fill="none" stroke="{color}" '
    'stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/></svg>'
)


@lru_cache(maxsize=4)
def _resolve_check_indicator_asset(is_dark: bool) -> str:
    """Return a PNG checkmark asset path for QSS indicator url()."""
    fname = "checkbox_check_dark.png" if is_dark else "checkbox_check_white.png"
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bundled = Path(meipass) / "vkwmap" / "ui_common" / "assets" / fname
            if bundled.is_file():
                return bundled.as_posix()
    local = Path(__file__).resolve().parent.parent / "ui_common" / "assets" / fname
    if local.is_file():
        return local.as_posix()

    # Fail-safe fallback if PNG asset is missing: render into temp directory.
    fallback = Path(tempfile.gettempdir()) / f"vkwmap_{fname}"
    if not fallback.is_file():
        color = "#090E14" if is_dark else "#FFFFFF"
        svg_data = _CHECKMARK_SVG_TEMPLATE.format(color=color).encode("utf-8")
        renderer = QSvgRenderer(QByteArray(svg_data))
        img = QImage(32, 32, QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.transparent)
        painter = QPainter(img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        renderer.render(painter)
        painter.end()
        img.save(str(fallback), "PNG")
    return fallback.as_posix()


def svg_qpixmap(
    name: str,
    color: str | None = None,
    accent: str | None = None,
    size: int = 24,
    *,
    theme: ThemeTokens = DARK_THEME,
) -> QPixmap:
    """Render a shared 24x24 SVG icon into a crisp QPixmap."""
    raw = svg_bytes(
        name,
        color=color or theme.icon_color,
        accent=accent or theme.accent,
    )
    renderer = QSvgRenderer(QByteArray(raw))
    pm = QPixmap(QSize(size, size))
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    renderer.render(painter)
    painter.end()
    return pm


def svg_qicon(
    name: str,
    color: str | None = None,
    accent: str | None = None,
    size: int = 18,
    *,
    theme: ThemeTokens = DARK_THEME,
) -> QIcon:
    """Render a shared 24x24 SVG icon into a crisp QIcon."""
    return QIcon(svg_qpixmap(name, color=color, accent=accent, size=size, theme=theme))


def build_qt_stylesheet(theme: ThemeTokens) -> str:
    """Generate high-contrast semiconductor dark or cleanroom light QSS."""
    check_url = _resolve_check_indicator_asset(theme.is_dark)
    if theme.is_dark:
        cb_bg = "#090E14"
        cb_border = "#64748B"
        cb_hover_bg = "#0A3B4C"
        cb_hover_border = "#00D4FF"
        cb_checked_bg = "#00D4FF"
        cb_checked_border = "#00D4FF"
        cb_checked_hover_bg = "#38E0FF"
        cb_checked_hover_border = "#38E0FF"
        cb_dis_bg = "#16202C"
        cb_dis_border = "#334155"
        cb_dis_checked_bg = "#334155"
        cb_dis_checked_border = "#475569"
        radio_dot = "#090E14"
    else:
        cb_bg = "#FFFFFF"
        cb_border = "#334155"
        cb_hover_bg = "#EFF6FF"
        cb_hover_border = "#0066CC"
        cb_checked_bg = "#0066CC"
        cb_checked_border = "#004C99"
        cb_checked_hover_bg = "#0052A3"
        cb_checked_hover_border = "#003D7A"
        cb_dis_bg = "#E2E8F0"
        cb_dis_border = "#94A3B8"
        cb_dis_checked_bg = "#94A3B8"
        cb_dis_checked_border = "#64748B"
        radio_dot = "#FFFFFF"

    return f"""
QMainWindow, QDialog, QWidget {{
    background-color: {theme.bg_app};
    color: {theme.text_primary};
    font-family: "Segoe UI", "Tahoma", sans-serif;
    font-size: 9pt;
}}
QMenuBar {{
    background-color: {theme.bg_surface};
    color: {theme.text_primary};
    border-bottom: 1px solid {theme.border};
    padding: 2px 6px;
}}
QMenuBar::item {{
    padding: 4px 10px;
    border-radius: 4px;
}}
QMenuBar::item:selected {{
    background-color: {theme.accent_dim};
    color: {theme.accent};
}}
QMenu {{
    background-color: {theme.bg_surface};
    color: {theme.text_primary};
    border: 1px solid {theme.border};
}}
QMenu::item:selected {{
    background-color: {theme.accent_dim};
    color: {theme.accent};
}}
QFrame#headerBar, QFrame#actionToolbar {{
    background-color: {theme.bg_surface};
    border-bottom: 1px solid {theme.border};
}}
QFrame#rightPanel {{
    background-color: {theme.bg_app};
    border-left: 1px solid {theme.border};
}}
QFrame#sideCard {{
    background-color: {theme.bg_surface};
    border: 1px solid {theme.border};
    border-radius: 8px;
}}
QFrame#canvasFrame {{
    background-color: {theme.bg_surface};
    border: 1px solid {theme.border};
    border-radius: 6px;
}}
QFrame#kpiChip, QPushButton#kpiCompatBtn {{
    background-color: {theme.bg_surface_alt};
    border: 1px solid {theme.border};
    border-radius: 6px;
}}
QPushButton#kpiCompatBtn:hover {{
    border-color: {theme.accent};
    background-color: {theme.accent_dim};
}}
QFrame#toolbarDivider {{
    background-color: {theme.border};
    border: none;
}}
QScrollArea#rightScroll, QWidget#rightScrollBody {{
    background-color: {theme.bg_app};
    border: none;
}}
QLabel#brandTitle {{
    color: {theme.text_primary};
    font-size: 12pt;
    font-weight: 700;
    background: transparent;
}}
QLabel#brandBadge {{
    background-color: {theme.accent_dim};
    color: {theme.accent};
    border: 1px solid {theme.accent};
    border-radius: 4px;
    padding: 1px 6px;
    font-size: 8pt;
    font-weight: 700;
}}
QLabel#brandSub {{
    color: {theme.text_secondary};
    font-family: "Consolas", monospace;
    font-size: 8.5pt;
    background: transparent;
}}
QLabel#cardTitle {{
    color: {theme.text_muted};
    font-size: 8pt;
    font-weight: 700;
    background: transparent;
}}
QLabel#kpiLabel {{
    color: {theme.text_muted};
    font-size: 7pt;
    font-weight: 700;
    background: transparent;
}}
QLabel#kpiValue {{
    font-family: "Consolas", monospace;
    font-size: 10pt;
    font-weight: 700;
    background: transparent;
}}
QLabel#inspectorKey {{
    color: {theme.text_secondary};
    font-size: 8.5pt;
    background: transparent;
}}
QLabel#inspectorVal {{
    color: {theme.text_primary};
    font-family: "Consolas", monospace;
    font-size: 9pt;
    font-weight: 700;
    background: transparent;
}}
QLabel#inspectorMeta {{
    color: {theme.text_secondary};
    font-family: "Consolas", monospace;
    font-size: 8.5pt;
    background: transparent;
}}
QPushButton {{
    background-color: {theme.bg_surface_alt};
    color: {theme.text_primary};
    border: 1px solid {theme.border};
    border-radius: 6px;
    padding: 5px 10px;
    font-weight: 600;
}}
QFrame#actionToolbar QPushButton {{
    padding: 4px 8px;
}}
QFrame#sideCard QPushButton {{
    padding: 4px 6px;
}}
QPushButton:hover {{
    border-color: {theme.accent};
    background-color: {theme.accent_dim};
    color: {theme.accent};
}}
QPushButton:pressed {{
    background-color: {theme.accent};
    color: {theme.bg_app};
}}
QPushButton:disabled {{
    background-color: {theme.bg_surface};
    color: {theme.text_muted};
    border-color: {theme.border};
}}
QPushButton[accent="true"] {{
    background-color: {theme.accent_dim};
    border: 1px solid {theme.accent};
    color: {theme.accent};
}}
QPushButton[accent="true"]:hover {{
    background-color: {theme.accent};
    color: {theme.bg_app};
}}
QPushButton[segment="true"] {{
    background-color: {theme.bg_surface_alt};
    border: 1px solid {theme.border};
    color: {theme.text_secondary};
    padding: 5px 10px;
}}
QPushButton[segment="true"]:checked {{
    background-color: {theme.accent_dim};
    border: 1px solid {theme.accent};
    color: {theme.accent};
}}
QLineEdit, QComboBox, QPlainTextEdit, QTableWidget, QListWidget {{
    background-color: {theme.bg_surface};
    color: {theme.text_primary};
    border: 1px solid {theme.border};
    border-radius: 4px;
    padding: 4px 6px;
    selection-background-color: {theme.accent_dim};
    selection-color: {theme.text_primary};
}}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{
    border-color: {theme.accent};
}}
QLineEdit:disabled {{
    background-color: {theme.bg_surface_alt};
    color: {theme.text_muted};
    border-color: {theme.border};
}}
QCheckBox {{
    spacing: 7px;
    background: transparent;
    color: {theme.text_primary};
}}
QCheckBox:disabled {{
    color: {theme.text_muted};
}}
QCheckBox::indicator, QAbstractItemView::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 3px;
}}
QCheckBox::indicator:unchecked, QAbstractItemView::indicator:unchecked {{
    background-color: {cb_bg};
    border: 2px solid {cb_border};
}}
QCheckBox::indicator:unchecked:hover, QAbstractItemView::indicator:unchecked:hover {{
    background-color: {cb_hover_bg};
    border: 2px solid {cb_hover_border};
}}
QCheckBox::indicator:checked, QAbstractItemView::indicator:checked {{
    background-color: {cb_checked_bg};
    border: 2px solid {cb_checked_border};
    image: url("{check_url}");
}}
QCheckBox::indicator:checked:hover, QAbstractItemView::indicator:checked:hover {{
    background-color: {cb_checked_hover_bg};
    border: 2px solid {cb_checked_hover_border};
    image: url("{check_url}");
}}
QCheckBox::indicator:unchecked:disabled, QAbstractItemView::indicator:unchecked:disabled {{
    background-color: {cb_dis_bg};
    border: 2px solid {cb_dis_border};
}}
QCheckBox::indicator:checked:disabled, QAbstractItemView::indicator:checked:disabled {{
    background-color: {cb_dis_checked_bg};
    border: 2px solid {cb_dis_checked_border};
    image: url("{check_url}");
}}
QRadioButton {{
    spacing: 7px;
    background: transparent;
    color: {theme.text_primary};
}}
QRadioButton:disabled {{
    color: {theme.text_muted};
}}
QRadioButton::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 9px;
}}
QRadioButton::indicator:unchecked {{
    background-color: {cb_bg};
    border: 2px solid {cb_border};
}}
QRadioButton::indicator:unchecked:hover {{
    background-color: {cb_hover_bg};
    border: 2px solid {cb_hover_border};
}}
QRadioButton::indicator:checked {{
    background-color: qradialgradient(cx:0.5, cy:0.5, radius:0.48, fx:0.5, fy:0.5, stop:0 {radio_dot}, stop:0.48 {radio_dot}, stop:0.58 {cb_checked_bg}, stop:1 {cb_checked_bg});
    border: 2px solid {cb_checked_border};
}}
QRadioButton::indicator:checked:hover {{
    background-color: qradialgradient(cx:0.5, cy:0.5, radius:0.48, fx:0.5, fy:0.5, stop:0 {radio_dot}, stop:0.48 {radio_dot}, stop:0.58 {cb_checked_hover_bg}, stop:1 {cb_checked_hover_bg});
    border: 2px solid {cb_checked_hover_border};
}}
QRadioButton::indicator:disabled {{
    background-color: {cb_dis_bg};
    border: 2px solid {cb_dis_border};
}}
QComboBox QAbstractItemView {{
    background-color: {theme.bg_surface};
    color: {theme.text_primary};
    border: 1px solid {theme.border};
    selection-background-color: {theme.accent_dim};
    selection-color: {theme.accent};
}}
QHeaderView::section {{
    background-color: {theme.bg_surface_alt};
    color: {theme.text_secondary};
    border: 1px solid {theme.border};
    padding: 4px 6px;
    font-weight: 600;
}}
QGroupBox {{
    border: 1px solid {theme.border};
    border-radius: 6px;
    margin-top: 8px;
    padding-top: 8px;
    color: {theme.text_secondary};
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
}}
QStatusBar {{
    background-color: {theme.bg_surface};
    color: {theme.text_secondary};
    border-top: 1px solid {theme.border};
    font-family: "Consolas", monospace;
    font-size: 8.5pt;
}}
QProgressBar {{
    background-color: {theme.bg_surface_alt};
    border: 1px solid {theme.border};
    border-radius: 4px;
}}
QProgressBar::chunk {{
    background-color: {theme.accent};
    border-radius: 3px;
}}
QScrollBar:vertical, QScrollBar:horizontal {{
    background-color: {theme.bg_surface};
    border: 1px solid {theme.border};
    width: 12px;
    height: 12px;
}}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
    background-color: {theme.border};
    border-radius: 4px;
    min-height: 24px;
    min-width: 24px;
}}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{
    background-color: {theme.accent};
}}
"""
