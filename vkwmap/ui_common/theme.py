"""Semiconductor ATE dark & cleanroom light theme tokens and wafer KPI helpers."""

from __future__ import annotations

from dataclasses import dataclass

from ..core.model import WaferMap


@dataclass(frozen=True, slots=True)
class ThemeTokens:
    """Color palette tokens supporting OLED dark and cleanroom light modes."""

    name: str
    is_dark: bool
    bg_app: str
    bg_surface: str
    bg_surface_alt: str
    border: str
    accent: str
    accent_dim: str
    pass_color: str
    fail_color: str
    warn_color: str
    text_primary: str
    text_secondary: str
    text_muted: str
    icon_color: str
    canvas_backdrop: str


DARK_THEME = ThemeTokens(
    name="dark",
    is_dark=True,
    bg_app="#090E14",
    bg_surface="#101720",
    bg_surface_alt="#16202C",
    border="#223142",
    accent="#00D4FF",
    accent_dim="#0A3B4C",
    pass_color="#00E676",
    fail_color="#FF4D8D",
    warn_color="#FFB020",
    text_primary="#E6EDF3",
    text_secondary="#8B9BB0",
    text_muted="#5B6B7F",
    icon_color="#C9D8E8",
    canvas_backdrop="#1C2530",
)

LIGHT_THEME = ThemeTokens(
    name="light",
    is_dark=False,
    bg_app="#F3F6FA",
    bg_surface="#FFFFFF",
    bg_surface_alt="#E8EEF5",
    border="#CBD5E1",
    accent="#0066CC",
    accent_dim="#DCEBFA",
    pass_color="#0F9D58",
    fail_color="#D81B60",
    warn_color="#C77700",
    text_primary="#0F172A",
    text_secondary="#475569",
    text_muted="#64748B",
    icon_color="#1E293B",
    canvas_backdrop="#CBD5E1",
)


@dataclass(frozen=True, slots=True)
class WaferKPIs:
    """Summary KPI counts derived from active WaferMap mode."""

    total_visible: int
    pass_count: int
    fail_count: int
    yield_pct: float
    all_binned: int
    compat_excluded: int


def compute_wafer_kpis(wm: WaferMap | None) -> WaferKPIs:
    """Compute visible, pass, fail, yield%, and compat-excluded counts."""
    if wm is None:
        return WaferKPIs(
            total_visible=0,
            pass_count=0,
            fail_count=0,
            yield_pct=0.0,
            all_binned=0,
            compat_excluded=0,
        )
    vis = wm.visible_dies(require_bin=True)
    total_visible = len(vis)
    pass_count = sum(1 for d in vis if d.testresult == 1)
    fail_count = total_visible - pass_count
    yield_pct = (pass_count * 100.0 / total_visible) if total_visible > 0 else 0.0
    all_binned = sum(1 for d in wm.dies if d.bin is not None)
    return WaferKPIs(
        total_visible=total_visible,
        pass_count=pass_count,
        fail_count=fail_count,
        yield_pct=yield_pct,
        all_binned=all_binned,
        compat_excluded=wm.compat_excluded_count(),
    )
