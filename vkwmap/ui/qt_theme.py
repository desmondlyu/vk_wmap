"""Shared Qt SVG icon/pixmap renderer and semiconductor dark/light QSS stylesheets."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from ..ui_common.icons import svg_bytes
from ..ui_common.theme import DARK_THEME, ThemeTokens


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
QLineEdit, QComboBox, QPlainTextEdit, QTableWidget {{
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
