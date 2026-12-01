from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..ui_common.theme import DARK_THEME, ThemeTokens
from .qt_theme import build_qt_stylesheet, svg_qicon

AUTHOR_TEXT = "PP32 YPLu(Desmond)"
DEV_VERSION = "1129_26"
AUTHOR_EMAIL = "yplu@winbond.com"
AUTHOR_GITHUB = "https://github.com/desmondlyu/"


def _resolve_avatar_asset() -> Path:
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bundled = Path(meipass) / "vkwmap" / "ui_common" / "assets" / "about_avatar.png"
            if bundled.is_file():
                return bundled
    return Path(__file__).resolve().parent.parent / "ui_common" / "assets" / "about_avatar.png"


_AVATAR_ASSET = _resolve_avatar_asset()

# 24x24 pixel-art fallback sprite (middle-parted black hair, glasses, tank top,
# orange/white towel, silver laptop) used only if the bundled PNG is missing.
_FALLBACK_SPRITE_24 = [
    "........................",
    "........bbbbbbbb........",
    ".......bbbb..bbbb.......",
    "......bbbb....bbbb......",
    "......bbbssssssbbb......",
    "......bbssssssssbb......",
    "......bsggssggsgsb......",
    "......bsgkgssgkgsb......",
    "......bssssssssssb......",
    ".......ssssssssss.......",
    "........ssmmmmss........",
    ".........ssssss.........",
    ".......oowwsswwoo.......",
    "......owwddddddwwo......",
    "......owddddddddwo......",
    ".....ssddddddddddss.....",
    ".....ssddddddddddss.....",
    ".....ssllllllllllss.....",
    ".....ssllccccccclss.....",
    ".....ssllllllllllss.....",
    "......ssllllllllss......",
    ".......dddddddddd.......",
    ".......dddddddddd.......",
    "........................",
]
_FALLBACK_PALETTE = {
    ".": "#1e293b",
    "b": "#18181b",
    "s": "#f1c29b",
    "g": "#111827",
    "k": "#0f172a",
    "m": "#c97a63",
    "o": "#f97316",
    "w": "#f8fafc",
    "d": "#334155",
    "l": "#cbd5e1",
    "c": "#94a3b8",
}


def _build_fallback_pixel_image() -> QImage:
    h = len(_FALLBACK_SPRITE_24)
    w = len(_FALLBACK_SPRITE_24[0])
    img = QImage(w, h, QImage.Format.Format_RGBA8888)
    for y, row in enumerate(_FALLBACK_SPRITE_24):
        for x, ch in enumerate(row):
            img.setPixelColor(x, y, QColor(_FALLBACK_PALETTE[ch]))
    return img


def load_about_avatar_pixmap(size: int = 160) -> QPixmap:
    """Load the bundled pixel-art avatar PNG (or crisp pixel-art fallback) at size x size."""
    asset = _resolve_avatar_asset()
    img = QImage(str(asset)) if asset.is_file() else QImage()
    if img.isNull():
        img = _build_fallback_pixel_image()
    scaled = img.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.FastTransformation,
    )
    if scaled.width() != size or scaled.height() != size:
        x_off = max(0, (scaled.width() - size) // 2)
        y_off = max(0, (scaled.height() - size) // 2)
        scaled = scaled.copy(x_off, y_off, size, size)
    return QPixmap.fromImage(scaled)


class AboutMeDialog(QDialog):
    """Modal dialog displaying author, development version, and pixel-art portrait."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        theme: ThemeTokens = DARK_THEME,
        on_check_updates: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._theme = theme
        self._on_check_updates = on_check_updates
        self.setWindowTitle("About Me — VK_WMap")
        self.setModal(True)
        self.setMinimumWidth(500)
        self.setWindowIcon(svg_qicon("about_me", theme=theme))
        self.setStyleSheet(build_qt_stylesheet(theme))

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 16)
        root.setSpacing(14)

        card = QFrame(self)
        card.setObjectName("Card")
        card_lay = QHBoxLayout(card)
        card_lay.setContentsMargins(16, 16, 16, 16)
        card_lay.setSpacing(16)

        self.avatar_lbl = QLabel(card)
        self.avatar_lbl.setFixedSize(160, 160)
        self.avatar_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.avatar_lbl.setStyleSheet(
            f"border: 2px solid {theme.accent}; border-radius: 6px; "
            f"background: {theme.bg_surface_alt}; padding: 2px;"
        )
        self.avatar_lbl.setPixmap(load_about_avatar_pixmap(156))
        card_lay.addWidget(self.avatar_lbl, 0, Qt.AlignmentFlag.AlignTop)

        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 2, 0, 2)
        info_col.setSpacing(8)

        self.title_lbl = QLabel("VK_WMap Wafer Map Studio", card)
        self.title_lbl.setStyleSheet(
            f"font-size: 12pt; font-weight: 700; color: {theme.text_primary}; border: none;"
        )
        info_col.addWidget(self.title_lbl)

        self.subtitle_lbl = QLabel("About Me", card)
        self.subtitle_lbl.setStyleSheet(
            f"font-size: 8.5pt; font-weight: 600; color: {theme.accent}; border: none;"
        )
        info_col.addWidget(self.subtitle_lbl)

        self.author_lbl = QLabel(f"作者：{AUTHOR_TEXT}", card)
        self.author_lbl.setWordWrap(True)
        self.author_lbl.setStyleSheet(
            f"font-size: 10pt; font-weight: 600; color: {theme.text_primary}; border: none;"
        )
        info_col.addWidget(self.author_lbl)

        self.version_lbl = QLabel(
            f"版本：v{__version__}（開發版 {DEV_VERSION}）", card
        )
        self.version_lbl.setStyleSheet(
            f"font-size: 9.5pt; color: {theme.text_secondary}; border: none;"
        )
        info_col.addWidget(self.version_lbl)

        self.mail_lbl = QLabel(
            f'Mail: <a href="mailto:{AUTHOR_EMAIL}" style="color: {theme.accent}; '
            f'text-decoration: none;">{AUTHOR_EMAIL}</a>',
            card,
        )
        self.mail_lbl.setOpenExternalLinks(True)
        self.mail_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.mail_lbl.setStyleSheet(
            f"font-size: 9.5pt; color: {theme.text_secondary}; border: none;"
        )
        info_col.addWidget(self.mail_lbl)

        self.github_lbl = QLabel(
            f'GitHub: <a href="{AUTHOR_GITHUB}" style="color: {theme.accent}; '
            f'text-decoration: none;">{AUTHOR_GITHUB}</a>',
            card,
        )
        self.github_lbl.setOpenExternalLinks(True)
        self.github_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.github_lbl.setStyleSheet(
            f"font-size: 9.5pt; color: {theme.text_secondary}; border: none;"
        )
        info_col.addWidget(self.github_lbl)

        info_col.addStretch(1)
        card_lay.addLayout(info_col, 1)
        root.addWidget(card)

        btn_row = QHBoxLayout()
        self.btn_check_update = QPushButton("Check for Updates", self)
        self.btn_check_update.setIcon(svg_qicon("reload", theme=theme))
        self.btn_check_update.setFixedHeight(30)
        self.btn_check_update.setEnabled(on_check_updates is not None)
        self.btn_check_update.clicked.connect(self._handle_check_updates)
        btn_row.addWidget(self.btn_check_update)
        btn_row.addStretch(1)
        self.btn_close = QPushButton("Close", self)
        self.btn_close.setIcon(svg_qicon("close", theme=theme))
        self.btn_close.setFixedHeight(30)
        self.btn_close.setMinimumWidth(88)
        self.btn_close.setDefault(True)
        self.btn_close.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_close)
        root.addLayout(btn_row)

    def _handle_check_updates(self) -> None:
        cb = self._on_check_updates
        self.accept()
        if cb is not None:
            cb()
