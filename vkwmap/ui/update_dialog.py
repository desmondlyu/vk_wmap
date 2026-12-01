"""Release notification, progress download, and restart dialog."""

from __future__ import annotations

import os
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..ui_common.theme import DARK_THEME, ThemeTokens
from ..updater import (
    ReleaseInfo,
    apply_frozen_update,
    apply_git_source_update,
    download_release_asset,
    fetch_text_url,
    is_frozen_build,
    repo_root_if_source,
)
from .qt_theme import build_qt_stylesheet, svg_qicon


class _UpdateWorkerSignals(QObject):
    progress = Signal(int, int)
    status_text = Signal(str)
    finished = Signal(bool, str)


def _format_size(num_bytes: int) -> str:
    if num_bytes <= 0:
        return "未知大小"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


class UpdateDialog(QDialog):
    """Modal dialog showing new GitHub Release notes and triggering update/restart."""

    def __init__(
        self,
        release: ReleaseInfo,
        current_version: str = __version__,
        *,
        theme: ThemeTokens = DARK_THEME,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._release = release
        self._current_version = current_version
        self._theme = theme
        self._cancel_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._updating = False

        self.skipped = False
        self.restart_requested = False

        self.setWindowTitle("Software Update — VK_WMap")
        self.setModal(True)
        self.setMinimumWidth(520)
        self.setWindowIcon(svg_qicon("reload", theme=theme))
        self.setStyleSheet(build_qt_stylesheet(theme))

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 16)
        root.setSpacing(12)

        card = QFrame(self)
        card.setObjectName("Card")
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(14, 14, 14, 14)
        card_lay.setSpacing(8)

        self.header_lbl = QLabel(
            f"發現新版本：v{current_version}  →  {release.tag_name}", card
        )
        self.header_lbl.setStyleSheet(
            f"font-size: 11.5pt; font-weight: 700; color: {theme.accent}; border: none;"
        )
        card_lay.addWidget(self.header_lbl)

        self.title_lbl = QLabel(release.name or release.tag_name, card)
        self.title_lbl.setWordWrap(True)
        self.title_lbl.setStyleSheet(
            f"font-size: 10pt; font-weight: 600; color: {theme.text_primary}; border: none;"
        )
        card_lay.addWidget(self.title_lbl)

        if release.asset_name and release.asset_url:
            asset_text = f"更新套件：{release.asset_name}（{_format_size(release.asset_size)}）"
        else:
            asset_text = "更新套件：此 Release 未附帶 .zip / .exe 檔案，請開啟頁面手動下載。"
        self.asset_lbl = QLabel(asset_text, card)
        self.asset_lbl.setWordWrap(True)
        self.asset_lbl.setStyleSheet(
            f"font-size: 8.5pt; color: {theme.text_secondary}; border: none;"
        )
        card_lay.addWidget(self.asset_lbl)

        self.notes_edit = QPlainTextEdit(card)
        self.notes_edit.setReadOnly(True)
        self.notes_edit.setMinimumHeight(140)
        self.notes_edit.setPlainText(release.body.strip() or "(無發佈說明)")
        card_lay.addWidget(self.notes_edit)

        self.progress_bar = QProgressBar(card)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        card_lay.addWidget(self.progress_bar)

        self.status_lbl = QLabel("", card)
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet(
            f"font-size: 8.5pt; color: {theme.text_secondary}; border: none;"
        )
        self.status_lbl.setVisible(False)
        card_lay.addWidget(self.status_lbl)

        root.addWidget(card)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_open_page = QPushButton("Open Release Page", self)
        self.btn_open_page.setFixedHeight(30)
        self.btn_open_page.clicked.connect(self._open_release_page)

        self.btn_skip = QPushButton("Skip This Version", self)
        self.btn_skip.setFixedHeight(30)
        self.btn_skip.clicked.connect(self._on_skip)

        self.btn_later = QPushButton("Later", self)
        self.btn_later.setFixedHeight(30)
        self.btn_later.clicked.connect(self._on_later)

        self.btn_update = QPushButton("Update & Restart", self)
        self.btn_update.setProperty("accent", "true")
        self.btn_update.setIcon(svg_qicon("reload", color=theme.accent, theme=theme))
        self.btn_update.setFixedHeight(30)
        self.btn_update.setDefault(True)
        self.btn_update.clicked.connect(self._on_start_update)
        self.btn_update.setEnabled(self._can_self_update())

        btn_row.addWidget(self.btn_open_page)
        btn_row.addWidget(self.btn_skip)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_later)
        btn_row.addWidget(self.btn_update)
        root.addLayout(btn_row)

    def _can_self_update(self) -> bool:
        if is_frozen_build():
            return bool(self._release.asset_url)
        return repo_root_if_source() is not None

    def _open_release_page(self) -> None:
        QDesktopServices.openUrl(QUrl(self._release.html_url))

    def _on_skip(self) -> None:
        if self._updating:
            return
        self.skipped = True
        self.reject()

    def _on_later(self) -> None:
        if self._updating:
            self._cancel_event.set()
            self.btn_later.setEnabled(False)
            self.status_lbl.setText("正在取消下載...")
            return
        self.reject()

    def _set_updating_state(self, active: bool) -> None:
        self._updating = active
        self.btn_update.setEnabled(not active and self._can_self_update())
        self.btn_skip.setEnabled(not active)
        self.progress_bar.setVisible(active)
        self.status_lbl.setVisible(active or bool(self.status_lbl.text()))
        self.btn_later.setText("Cancel" if active else "Later")
        self.btn_later.setEnabled(True)

    def _on_start_update(self) -> None:
        if self._updating:
            return
        self._cancel_event.clear()
        self.progress_bar.setValue(0)
        self.status_lbl.setText("準備更新...")
        self._set_updating_state(True)

        signals = _UpdateWorkerSignals(self)
        self._signals = signals
        signals.progress.connect(self._on_progress, Qt.ConnectionType.QueuedConnection)
        signals.status_text.connect(
            self._on_status_text, Qt.ConnectionType.QueuedConnection
        )
        signals.finished.connect(self._on_finished, Qt.ConnectionType.QueuedConnection)

        def _worker() -> None:
            try:
                if is_frozen_build():
                    url = self._release.asset_url
                    name = self._release.asset_name or "VK_WMap_update.zip"
                    if not url:
                        raise RuntimeError("No downloadable asset found in release.")
                    dl_dir = Path(tempfile.mkdtemp(prefix="vkwmap_dl_"))
                    dest = dl_dir / os.path.basename(name)
                    signals.status_text.emit(f"正在下載 {dest.name}...")
                    download_release_asset(
                        url,
                        dest,
                        total_bytes=self._release.asset_size,
                        progress_cb=lambda cur, tot: signals.progress.emit(cur, tot),
                        cancel_check=self._cancel_event.is_set,
                    )
                    sha_text: str | None = None
                    if self._release.sha256_url:
                        signals.status_text.emit("正在驗證檔案完整性 (SHA-256)...")
                        sha_text = fetch_text_url(self._release.sha256_url)
                    signals.status_text.emit("正在解壓並準備重啟...")
                    apply_frozen_update(dest, sha256_text=sha_text)
                    signals.finished.emit(True, "Update ready; restarting...")
                else:
                    repo = repo_root_if_source()
                    if repo is None:
                        raise RuntimeError("Source repository not detected.")
                    signals.progress.emit(0, 0)
                    signals.status_text.emit("正在透過 git pull --ff-only 更新...")
                    ok, msg = apply_git_source_update(repo)
                    signals.finished.emit(ok, msg)
            except Exception as exc:  # noqa: BLE001
                signals.finished.emit(False, str(exc))

        self._worker = threading.Thread(target=_worker, name="vkwmap-updater", daemon=True)
        self._worker.start()

    def _on_progress(self, current: int, total: int) -> None:
        if total > 0:
            self.progress_bar.setRange(0, 100)
            pct = max(0, min(100, int(current * 100 / total)))
            self.progress_bar.setValue(pct)
        else:
            self.progress_bar.setRange(0, 0)

    def _on_status_text(self, text: str) -> None:
        self.status_lbl.setVisible(True)
        self.status_lbl.setText(text)

    def _on_finished(self, ok: bool, message: str) -> None:
        self._set_updating_state(False)
        if ok:
            self.restart_requested = True
            self.accept()
            return
        self.progress_bar.setVisible(False)
        if self._cancel_event.is_set():
            self.status_lbl.setText("已取消更新。")
        else:
            self.status_lbl.setText(f"更新失敗：{message}")
            QMessageBox.warning(self, "Software Update", f"更新失敗：\n{message}")

    def closeEvent(self, event: QCloseEvent) -> None:
        self._cancel_event.set()
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=0.5)
        super().closeEvent(event)
