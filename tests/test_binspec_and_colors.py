"""Unit tests for BinFilter parsing, ColorScheme, and filename sanitization."""

from __future__ import annotations

import pytest

from vkwmap.core.binspec import BinFilter, parse_bin_spec
from vkwmap.core.colors import ColorScheme
from vkwmap.core.model import Die
from vkwmap.reports.naming import sanitize_token


def test_parse_bin_spec_and_filter() -> None:
    assert parse_bin_spec("1-3, 15, 100") == frozenset({1, 2, 3, 15, 100})
    assert parse_bin_spec("5-3") == frozenset({3, 4, 5})
    assert parse_bin_spec("-3--1,0") == frozenset({-3, -2, -1, 0})

    f_match = BinFilter("1-2, 254", match=True)
    f_nomatch = BinFilter("1-2, 254", match=False)
    dies = [
        Die(1, 1, 1, 1, 1, 1, 1, 0, 0),
        Die(2, 1, 176, 2, 1, 2, 2, 0, 1),
        Die(3, 1, None, 0, 1, 3, 3, 0, 2),
    ]
    assert len(f_match.filter_dies(dies)) == 1
    assert len(f_nomatch.filter_dies(dies)) == 1
    assert "Found : 1" in f_match.format_result_message("Categories", 1)
    assert "Not match" in f_nomatch.format_result_message("Categories", 1)


def test_parse_bin_spec_errors() -> None:
    with pytest.raises(ValueError):
        parse_bin_spec("")
    with pytest.raises(ValueError):
        parse_bin_spec("1,abc")
    with pytest.raises(ValueError):
        parse_bin_spec("1-2000000")


def test_colors_and_sanitize() -> None:
    cs = ColorScheme()
    assert cs.cell_colors(None) == ("#e3e3e3", "#080000")
    assert cs.cell_colors(Die(1, 1, None, 0, 1, 1, 1, 0, 0)) == ("#e3e3e3", "#080000")
    assert cs.cell_colors(Die(1, 1, 254, 1, 1, 1, 1, 0, 0)) == ("#00ff00", "#000000")
    assert cs.cell_colors(Die(1, 1, 176, 2, 1, 1, 1, 0, 0)) == ("#ffffff", "#ff00ff")
    cs.set_bin_colors(176, bg="#ff0000", fg="#ffffff")
    assert cs.cell_colors(Die(1, 1, 176, 2, 1, 1, 1, 0, 0)) == ("#ff0000", "#ffffff")
    cs.reset()
    assert cs.cell_colors(Die(1, 1, 176, 2, 1, 1, 1, 0, 0)) == ("#ffffff", "#ff00ff")

    assert sanitize_token('A B/C:D*E?"<>|') == "A_B_C_D_E_____"
