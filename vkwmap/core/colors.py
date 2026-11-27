"""Golden-verified color scheme for wafer map cells and HTML bars."""

from __future__ import annotations

from dataclasses import dataclass, field

from .model import Die

EMPTY_BG = "#e3e3e3"
EMPTY_FG = "#080000"
PASS_BG = "#00ff00"
PASS_FG = "#000000"
FAIL_BG = "#ffffff"
FAIL_FG = "#ff00ff"


@dataclass
class ColorScheme:
    """Color mapping with optional per-bin GUI overrides."""

    empty_bg: str = EMPTY_BG
    empty_fg: str = EMPTY_FG
    pass_bg: str = PASS_BG
    pass_fg: str = PASS_FG
    fail_bg: str = FAIL_BG
    fail_fg: str = FAIL_FG
    bin_bg_overrides: dict[int, str] = field(default_factory=dict)
    bin_fg_overrides: dict[int, str] = field(default_factory=dict)

    def cell_colors(self, die: Die | None) -> tuple[str, str]:
        """Return (bgcolor, font_color) matching VK_WMap.exe golden HTML (§4.3)."""
        if die is None or die.bin is None:
            return (self.empty_bg, self.empty_fg)

        if die.testresult == 1:
            bg, fg = self.pass_bg, self.pass_fg
        else:
            bg, fg = self.fail_bg, self.fail_fg

        bg = self.bin_bg_overrides.get(die.bin, bg)
        fg = self.bin_fg_overrides.get(die.bin, fg)
        return (bg, fg)

    def bin_bar_color(self, is_pass: bool, bin_num: int | None = None) -> str:
        """Return HTML bar color (`#00ff00` for pass class, `#ffffff` otherwise)."""
        if bin_num is not None and bin_num in self.bin_bg_overrides:
            return self.bin_bg_overrides[bin_num]
        return self.pass_bg if is_pass else self.fail_bg

    def set_bin_colors(
        self, bin_num: int, *, bg: str | None = None, fg: str | None = None
    ) -> None:
        if bg is not None:
            self.bin_bg_overrides[bin_num] = bg
        if fg is not None:
            self.bin_fg_overrides[bin_num] = fg

    def reset(self) -> None:
        """Clear all user overrides back to golden defaults."""
        self.bin_bg_overrides.clear()
        self.bin_fg_overrides.clear()


DEFAULT_COLORS = ColorScheme()
