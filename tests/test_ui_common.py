"""Unit tests for shared SVG icons, semiconductor themes, and wafer KPIs."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from vkwmap.parsers.registry import load_wafer_map
from vkwmap.ui_common.icons import icon_names, svg_data_uri, svg_xml
from vkwmap.ui_common.theme import DARK_THEME, LIGHT_THEME, compute_wafer_kpis


def test_svg_icons_valid_xml_and_qt_qicon(monkeypatch) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from vkwmap.ui.qt_theme import svg_qicon, svg_qpixmap

    names = icon_names()
    assert len(names) >= 28
    for expected in (
        "wafer_brand",
        "open",
        "wafers",
        "reload",
        "zoom_all",
        "zoom_in",
        "zoom_out",
        "box_zoom",
        "count",
        "bin_report",
        "bin_per_site",
        "export_csv",
        "export_html",
        "export_html_log",
        "keyword",
        "palette",
        "reset_colors",
        "copy",
        "save",
        "exit",
        "close",
        "clear",
        "search_fa",
        "find_next",
        "find_prev",
        "home",
        "end",
        "theme_dark",
        "theme_light",
        "about_me",
    ):
        assert expected in names

    app = QApplication.instance() or QApplication([])
    for name in names:
        xml_str = svg_xml(name, color=DARK_THEME.icon_color, accent=DARK_THEME.accent)
        root = ET.fromstring(xml_str)
        assert root.attrib.get("viewBox") == "0 0 24 24"
        assert svg_data_uri(name).startswith("data:image/svg+xml;base64,")
        qi = svg_qicon(name, theme=DARK_THEME)
        assert not qi.isNull()
        pm = svg_qpixmap(name, theme=DARK_THEME, size=20)
        assert not pm.isNull()
    _ = app


def test_themes_and_wafer_kpis(synthetic_wmd: Path) -> None:
    assert DARK_THEME.is_dark is True
    assert LIGHT_THEME.is_dark is False
    assert DARK_THEME.bg_app != LIGHT_THEME.bg_app

    wm_compat = load_wafer_map(synthetic_wmd, mode="compat")
    kpis = compute_wafer_kpis(wm_compat)
    assert kpis.total_visible == 25
    assert kpis.pass_count == 22
    assert kpis.fail_count == 3
    assert kpis.compat_excluded == 2
    assert abs(kpis.yield_pct - (22 * 100.0 / 25)) < 1e-6

    kpis_empty = compute_wafer_kpis(None)
    assert kpis_empty.total_visible == 0
