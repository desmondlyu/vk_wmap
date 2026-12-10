"""Datalog viewer dialog (`CDataLog`, Dialog 132) with SVG toolbar icons."""

from __future__ import annotations

from bisect import bisect_left
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QFont,
    QKeySequence,
    QShortcut,
    QTextCursor,
    QTextFormat,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from ..core.model import Die
from ..datalog.index import (
    DatalogExtractResult,
    KeywordContextFilter,
    get_line_header_context,
    locate_matching_line,
    search_die_lines_with_context,
)
from ..datalog.parametric import (
    DatalogViewMode,
    extract_test_headers,
    filter_datalog_lines,
)
from ..ui_common.theme import DARK_THEME, ThemeTokens
from .keyword_fa_dialogs import DieKeywordMatchesDialog, KeywordFAPromptDialog
from .qt_theme import build_qt_stylesheet, svg_qicon

SEARCH_MATCH_BG = QColor("#FEF08A")
SEARCH_MATCH_FG = QColor("#111827")
SEARCH_ACTIVE_BG = QColor("#FFE600")
SEARCH_ACTIVE_FG = QColor("#000000")
_MAX_HIGHLIGHT_MATCHES = 2000


class DatalogDialog(QDialog):
    """Single-die datalog viewer matching VK_WMap.exe layout (no Orig headers toggle)."""

    closed = Signal(object)
    extractParamRequested = Signal(str, str)
    keywordFaWithContextRequested = Signal(str, str, str, str)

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
        self._match_dialogs: list[DieKeywordMatchesDialog] = []
        self._kw_prompt_dlg: KeywordFAPromptDialog | None = None
        self._closed_emitted = False
        self._view_mode: DatalogViewMode = "all"
        self._test_headers = extract_test_headers(result.lines)
        self._visible_orig_lines: list[int] = list(range(1, len(result.lines) + 1))

        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setWindowTitle(result.window_title())
        self.setWindowIcon(svg_qicon("export_html_log", theme=theme, size=20))
        self.resize(940, 650)
        self.setStyleSheet(build_qt_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        # Top quick navigation, noise filter, and click-to-extract bar
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)

        self.header_combo = QComboBox(self)
        self.header_combo.setMinimumWidth(240)
        self.header_combo.addItem(
            f"Jump to Test Header ({len(self._test_headers)})...", None
        )
        for ln_no, hdr_name in self._test_headers:
            self.header_combo.addItem(f"L{ln_no}: {hdr_name}", ln_no)
        self.header_combo.currentIndexChanged.connect(self._on_header_combo_changed)
        top_bar.addWidget(self.header_combo, 1)

        self.btn_view_all = QPushButton("All", self)
        self.btn_view_clean = QPushButton("Clean", self)
        self.btn_view_fail = QPushButton("Fail & Headers", self)
        self._view_group = QButtonGroup(self)
        self._view_group.setExclusive(True)
        for btn, mode_key, tip in (
            (self.btn_view_all, "all", "Show all datalog lines"),
            (
                self.btn_view_clean,
                "clean",
                "Hide repetitive Pass/PowerDown/repair dump noise",
            ),
            (
                self.btn_view_fail,
                "fail_headers",
                "Show only test headers, genuine fails, and E: summary",
            ),
        ):
            btn.setCheckable(True)
            btn.setProperty("segment", "true")
            btn.setToolTip(tip)
            btn.setFixedHeight(26)
            self._view_group.addButton(btn)
            top_bar.addWidget(btn)
            btn.clicked.connect(
                lambda _chk=False, m=mode_key: self._set_view_mode(m)  # type: ignore[arg-type]
            )
        self.btn_view_all.setChecked(True)

        self.view_count_lbl = QLabel(
            f"{len(self._result.lines):,} lines", self
        )
        self.view_count_lbl.setObjectName("inspectorMeta")
        top_bar.addWidget(self.view_count_lbl)

        self.btn_extract_param = QPushButton("Extract Param", self)
        self.btn_extract_param.setProperty("accent", "true")
        self.btn_extract_param.setIcon(
            svg_qicon("keyword", color=theme.accent, theme=theme, size=15)
        )
        self.btn_extract_param.setIconSize(QSize(15, 15))
        self.btn_extract_param.setFixedHeight(26)
        self.btn_extract_param.setToolTip(
            "Extract numeric parameter from the cursor line across the whole wafer"
        )
        self.btn_extract_param.clicked.connect(self._emit_extract_param_from_cursor)
        top_bar.addWidget(self.btn_extract_param)
        layout.addLayout(top_bar)

        self.editor = QPlainTextEdit(self)
        self.editor.setReadOnly(True)
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.setFont(QFont("Consolas", 9))
        self.editor.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.editor.customContextMenuRequested.connect(self._on_editor_context_menu)
        self.editor.setPlainText(result.text)
        self._plain_text_lower: str = self.editor.toPlainText().lower()
        self._active_search_needle: str = ""
        self._active_match_span: tuple[int, int] | None = None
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
        self.btn_search_lines = QPushButton("", self)
        self.btn_search_lines.setToolTip("List all keyword-matching lines in this die")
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
            (self.btn_search_lines, "search_fa"),
            (self.btn_home, "home"),
            (self.btn_end, "end"),
        )
        for btn, icon_name in icon_map:
            btn.setIcon(svg_qicon(icon_name, theme=theme, size=18))
            btn.setIconSize(QSize(18, 18))

        for btn in (
            self.btn_copy,
            self.btn_save,
            self.btn_exit,
            self.btn_next,
            self.btn_prev,
            self.btn_search_lines,
        ):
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
        controls.addWidget(self.btn_search_lines)
        controls.addLayout(nav_stack)
        layout.addLayout(controls)

        self.btn_copy.clicked.connect(self._copy_all)
        self.btn_save.clicked.connect(self._save_to_file)
        self.btn_exit.clicked.connect(self.close)
        self.btn_next.clicked.connect(self.find_next)
        self.btn_prev.clicked.connect(self.find_prev)
        self.btn_search_lines.clicked.connect(lambda: self.open_keyword_matches())
        self.btn_home.clicked.connect(self.go_home)
        self.btn_end.clicked.connect(self.go_end)
        self.search_edit.returnPressed.connect(self.find_next)
        self.search_edit.textChanged.connect(self._on_search_text_changed)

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

    def _on_search_text_changed(self, text: str) -> None:
        self._active_match_span = None
        if text.lower() != self._active_search_needle:
            self._active_search_needle = ""
            self.editor.setExtraSelections([])

    def _make_span_selection(
        self, start: int, end: int, bg: QColor, fg: QColor
    ) -> QTextEdit.ExtraSelection:
        sel = QTextEdit.ExtraSelection()
        cursor = QTextCursor(self.editor.document())
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        sel.cursor = cursor
        sel.format.setBackground(bg)
        sel.format.setForeground(fg)
        return sel

    def _highlight_search_matches(
        self, needle_lower: str, active_span: tuple[int, int]
    ) -> None:
        text_l = self._plain_text_lower
        n_len = len(needle_lower)
        text_len = len(text_l)
        selections: list[QTextEdit.ExtraSelection] = []
        if n_len > 0:
            idx = 0
            while len(selections) < _MAX_HIGHLIGHT_MATCHES:
                pos = text_l.find(needle_lower, idx)
                if pos < 0:
                    break
                end = min(text_len, pos + n_len)
                selections.append(
                    self._make_span_selection(pos, end, SEARCH_MATCH_BG, SEARCH_MATCH_FG)
                )
                idx = pos + n_len

        act_start, act_end = active_span
        act_start = max(0, min(text_len, act_start))
        act_end = max(act_start, min(text_len, act_end))
        selections.append(
            self._make_span_selection(
                act_start, act_end, SEARCH_ACTIVE_BG, SEARCH_ACTIVE_FG
            )
        )
        self.editor.setExtraSelections(selections)

    def _find_step(self, *, backward: bool) -> bool:
        needle = self.search_edit.text()
        if not needle:
            return False
        needle_l = needle.lower()
        text_l = self._plain_text_lower
        cur_pos = self.editor.textCursor().position()

        if backward:
            bound = (
                self._active_match_span[0]
                if (
                    self._active_search_needle == needle_l
                    and self._active_match_span is not None
                )
                else cur_pos
            )
            pos = text_l.rfind(needle_l, 0, bound)
            if pos < 0:
                pos = text_l.rfind(needle_l)
        else:
            start_pos = (
                self._active_match_span[1]
                if (
                    self._active_search_needle == needle_l
                    and self._active_match_span is not None
                )
                else cur_pos
            )
            pos = text_l.find(needle_l, start_pos)
            if pos < 0:
                pos = text_l.find(needle_l, 0)

        if pos < 0:
            self._active_search_needle = ""
            self._active_match_span = None
            self.editor.setExtraSelections([])
            QMessageBox.information(self, "Find", f"Not found: {needle}")
            return False

        span = (pos, pos + len(needle_l))
        self._active_search_needle = needle_l
        self._active_match_span = span
        cursor = self.editor.textCursor()
        cursor.setPosition(pos)
        self.editor.setTextCursor(cursor)
        self.editor.centerCursor()
        self._highlight_search_matches(needle_l, span)
        return True

    def find_next(self) -> None:
        self._find_step(backward=False)

    def find_prev(self) -> None:
        self._find_step(backward=True)

    def go_home(self) -> None:
        self._active_match_span = None
        cursor = self.editor.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.editor.setTextCursor(cursor)

    def go_end(self) -> None:
        self._active_match_span = None
        cursor = self.editor.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.editor.setTextCursor(cursor)

    def jump_to_line(self, line_no: int) -> None:
        """Scroll to 1-based original `line_no`, center viewport on it, and highlight it."""
        self._active_match_span = None
        if self._view_mode != "all":
            idx = bisect_left(self._visible_orig_lines, line_no)
            if (
                idx >= len(self._visible_orig_lines)
                or self._visible_orig_lines[idx] != line_no
            ):
                self.btn_view_all.setChecked(True)
                self._set_view_mode("all")
                block_idx = line_no - 1
            else:
                block_idx = idx
        else:
            block_idx = line_no - 1

        doc = self.editor.document()
        total_blocks = max(1, doc.blockCount())
        target = max(0, min(total_blocks - 1, block_idx))
        block = doc.findBlockByNumber(target)
        if not block.isValid():
            return
        cursor = QTextCursor(block)
        self.editor.setTextCursor(cursor)
        self.editor.centerCursor()

        sel = QTextEdit.ExtraSelection()
        sel.cursor = cursor
        sel.format.setBackground(QColor(self._theme.accent_dim))
        sel.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        self.editor.setExtraSelections([sel])

    def _on_header_combo_changed(self, idx: int) -> None:
        raw_ln = self.header_combo.itemData(idx)
        if isinstance(raw_ln, int) and raw_ln > 0:
            self.jump_to_line(raw_ln)

    def _set_view_mode(self, mode: DatalogViewMode) -> None:
        if mode == self._view_mode:
            return
        self._view_mode = mode
        vis_lines, orig_nums = filter_datalog_lines(
            self._result.lines, self._result.line_kinds, mode
        )
        self._visible_orig_lines = orig_nums
        self._active_search_needle = ""
        self._active_match_span = None
        self.editor.setExtraSelections([])
        self.editor.setPlainText("\n".join(vis_lines))
        self._plain_text_lower = self.editor.toPlainText().lower()
        if mode == "all":
            self.view_count_lbl.setText(f"{len(self._result.lines):,} lines")
        else:
            self.view_count_lbl.setText(
                f"{len(vis_lines):,} / {len(self._result.lines):,} lines"
            )

    def _current_line_and_header(self) -> tuple[str, str]:
        if not self._visible_orig_lines:
            return "", ""
        blk = max(0, min(len(self._visible_orig_lines) - 1, self.editor.textCursor().blockNumber()))
        orig_ln = self._visible_orig_lines[blk]
        line_text = self._result.lines[orig_ln - 1]
        enclosing_hdr = ""
        for hdr_ln, hdr_clean in self._test_headers:
            if hdr_ln <= orig_ln:
                enclosing_hdr = hdr_clean
            else:
                break
        return line_text, enclosing_hdr

    def _emit_extract_param_from_cursor(self) -> None:
        line_text, enclosing_hdr = self._current_line_and_header()
        if not line_text.strip():
            return
        self.extractParamRequested.emit(line_text, enclosing_hdr)

    def _emit_keyword_fa_from_cursor(self) -> None:
        if not self._visible_orig_lines:
            return
        cursor = self.editor.textCursor()
        blk = max(
            0,
            min(len(self._visible_orig_lines) - 1, cursor.blockNumber()),
        )
        orig_ln = self._visible_orig_lines[blk]
        kw = ""
        if cursor.hasSelection():
            for seg in cursor.selectedText().replace("\u2029", "\n").splitlines():
                s = seg.strip()
                if s:
                    kw = s
                    break
        if not kw:
            kw = self._result.lines[orig_ln - 1].strip()
        if not kw:
            return
        prev_hdr, cur_hdr, next_hdr = get_line_header_context(self._result.lines, orig_ln)
        self.keywordFaWithContextRequested.emit(kw, prev_hdr, cur_hdr, next_hdr)

    def _on_editor_context_menu(self, pos: QPoint) -> None:
        cursor = self.editor.textCursor()
        if not cursor.hasSelection():
            self.editor.setTextCursor(self.editor.cursorForPosition(pos))
        menu = self.editor.createStandardContextMenu()
        act_extract = menu.addAction("Extract Parameter from This Line...")
        act_extract.triggered.connect(self._emit_extract_param_from_cursor)
        act_kw_ctx = menu.addAction("Keyword FA with Context from This Line...")
        act_kw_ctx.triggered.connect(self._emit_keyword_fa_from_cursor)
        first_act = menu.actions()[0] if menu.actions() else None
        if first_act is not None and first_act not in (act_extract, act_kw_ctx):
            menu.removeAction(act_extract)
            menu.removeAction(act_kw_ctx)
            sep = menu.insertSeparator(first_act)
            menu.insertAction(sep, act_extract)
            menu.insertAction(sep, act_kw_ctx)
        menu.exec(self.editor.mapToGlobal(pos))

    def locate_match_line(
        self,
        target_text: str,
        occ_index: int = 0,
        *,
        target_kind: str | None = None,
        find_last: bool = False,
    ) -> int | None:
        """Find 1-based line number of `(target_kind, target_text)` at `occ_index`."""
        return locate_matching_line(
            self._result.lines,
            self._result.line_kinds,
            target_text,
            target_kind=target_kind,
            occ_index=occ_index,
            find_last=find_last,
        )

    def _on_kw_prompt_finished(self, prompt: KeywordFAPromptDialog) -> None:
        if self._kw_prompt_dlg is prompt:
            self._kw_prompt_dlg = None
        prompt.deleteLater()

    def _on_kw_prompt_accepted(
        self,
        prompt: KeywordFAPromptDialog,
        *,
        case_sensitive: bool = False,
        context_filter: KeywordContextFilter | None = None,
    ) -> None:
        kw = prompt.keyword.strip()
        if not kw:
            return
        ctx = context_filter if context_filter is not None else getattr(prompt, "context_filter", None)
        wc_on = bool(getattr(prompt, "wildcard_enabled", False))
        self.search_edit.setText(getattr(prompt, "raw_keyword", "") or kw)
        self._show_keyword_matches_dialog(
            kw,
            case_sensitive=case_sensitive,
            wildcard=wc_on,
            context_filter=ctx,
        )

    def _show_keyword_matches_dialog(
        self,
        kw: str,
        *,
        case_sensitive: bool = False,
        wildcard: bool = False,
        context_filter: KeywordContextFilter | None = None,
    ) -> DieKeywordMatchesDialog | None:
        rows = search_die_lines_with_context(
            self._result.lines,
            kw,
            case_sensitive=case_sensitive,
            wildcard=wildcard,
            context_filter=context_filter,
        )
        ctx_label = context_filter.summary_label() if context_filter is not None else ""

        if not rows:
            ctx_note = f" ({ctx_label})" if ctx_label else ""
            QMessageBox.information(
                self,
                "Keyword Matches",
                f"No lines matched '{kw}'{ctx_note} in Die X:{self._die.x}, Y:{self._die.y}.",
            )
            return None

        dlg = DieKeywordMatchesDialog(
            self._die,
            kw,
            rows,
            context_label=ctx_label,
            theme=self._theme,
            parent=None,
        )
        dlg.lineSelected.connect(self._jump_and_focus)
        dlg.finished.connect(
            lambda _res, ref=dlg: self._match_dialogs.remove(ref)
            if ref in self._match_dialogs
            else None
        )
        self._match_dialogs.append(dlg)
        dlg.show()
        dlg.raise_()
        return dlg

    def open_keyword_matches(
        self,
        keyword: str | None = None,
        *,
        case_sensitive: bool = False,
        context_filter: KeywordContextFilter | None = None,
    ) -> DieKeywordMatchesDialog | None:
        """Search current die lines for a keyword and list every match in a popup window."""
        kw = (keyword if keyword is not None else self.search_edit.text()).strip()
        if not kw:
            existing = self._kw_prompt_dlg
            if existing is not None:
                if existing.isMinimized():
                    existing.setWindowState(
                        existing.windowState() & ~Qt.WindowState.WindowMinimized
                    )
                existing.show()
                existing.raise_()
                existing.activateWindow()
                return None
            prompt = KeywordFAPromptDialog(
                title=f"Keyword Search — Die X:{self._die.x}, Y:{self._die.y}",
                initial_keyword="",
                show_scope_filters=False,
                show_context_filters=True,
                theme=self._theme,
                parent=None,
            )
            self._kw_prompt_dlg = prompt
            prompt.accepted.connect(
                lambda p=prompt, cs=case_sensitive, cf=context_filter: self._on_kw_prompt_accepted(
                    p, case_sensitive=cs, context_filter=cf
                )
            )
            prompt.finished.connect(lambda _r, p=prompt: self._on_kw_prompt_finished(p))
            prompt.show()
            prompt.raise_()
            prompt.activateWindow()
            return None

        return self._show_keyword_matches_dialog(
            kw,
            case_sensitive=case_sensitive,
            context_filter=context_filter,
        )

    def _jump_and_focus(self, line_no: int) -> None:
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()
        self.jump_to_line(line_no)

    def _finalize_close(self) -> None:
        if self._closed_emitted:
            return
        self._closed_emitted = True
        if self._kw_prompt_dlg is not None:
            pd = self._kw_prompt_dlg
            self._kw_prompt_dlg = None
            pd.close()
            pd.deleteLater()
        for child in list(self._match_dialogs):
            child.close()
        self._match_dialogs.clear()
        self.closed.emit(self)

    def reject(self) -> None:
        self._finalize_close()
        super().reject()
        self.deleteLater()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._finalize_close()
        super().closeEvent(event)
