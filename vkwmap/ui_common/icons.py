"""Custom semiconductor-themed 24x24 linear SVG icon library."""

from __future__ import annotations

import base64
from functools import lru_cache

_SVG_HEADER = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
    'fill="none" stroke="{color}" stroke-width="1.75" '
    'stroke-linecap="round" stroke-linejoin="round">'
)
_SVG_FOOTER = "</svg>"

_ICONS: dict[str, str] = {
    # Brand & wafer map
    "wafer_brand": (
        '<circle cx="12" cy="12" r="9"/>'
        '<path d="M9.5 20.6h5"/>'
        '<path d="M6 8h12M4.2 12h15.6M6 16h12"/>'
        '<path d="M8 5.2v13.6M12 3.2v17.6M16 5.2v13.6"/>'
        '<rect x="12.6" y="8.6" width="2.8" height="2.8" fill="{accent}" stroke="none" rx="0.5"/>'
    ),
    # File & wafer operations
    "open": (
        '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v1"/>'
        '<path d="M3 10h16.5a1.5 1.5 0 0 1 1.45 1.88l-1.5 6A2 2 0 0 1 17.5 19H5a2 2 0 0 1-2-2V7z"/>'
        '<path d="M12 16v-4m0 0-2 2m2-2 2 2"/>'
    ),
    "wafers": (
        '<ellipse cx="12" cy="6.5" rx="7.5" ry="2.8"/>'
        '<path d="M4.5 11.5c0 1.55 3.36 2.8 7.5 2.8s7.5-1.25 7.5-2.8"/>'
        '<path d="M4.5 16.5c0 1.55 3.36 2.8 7.5 2.8s7.5-1.25 7.5-2.8"/>'
        '<path d="M4.5 6.5v10M19.5 6.5v10"/>'
    ),
    "reload": (
        '<path d="M20 11a8 8 0 0 0-14.9-3"/>'
        '<path d="M4 4v4h4"/>'
        '<path d="M4 13a8 8 0 0 0 14.9 3"/>'
        '<path d="M20 20v-4h-4"/>'
    ),
    # Zoom & navigation
    "zoom_all": (
        '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>'
        '<rect x="9" y="9" width="6" height="6" rx="1"/>'
    ),
    "zoom_in": (
        '<circle cx="10.5" cy="10.5" r="6.5"/>'
        '<path d="m15.5 15.5 5 5"/>'
        '<path d="M10.5 7.5v6M7.5 10.5h6"/>'
    ),
    "zoom_out": (
        '<circle cx="10.5" cy="10.5" r="6.5"/>'
        '<path d="m15.5 15.5 5 5"/>'
        '<path d="M7.5 10.5h6"/>'
    ),
    "box_zoom": (
        '<path d="M4 7V4h3M17 4h3v3M4 17v3h3M11 4h2M4 11v2"/>'
        '<circle cx="15.5" cy="15.5" r="3.5"/>'
        '<path d="m18.2 18.2 2.8 2.8"/>'
    ),
    # Analysis & reports
    "count": (
        '<path d="M3.5 5h17l-6.5 7.5V19l-4-2v-4.5z"/>'
        '<path d="M16 17h5M18.5 14.5v5"/>'
    ),
    "bin_report": (
        '<rect x="4" y="3.5" width="16" height="17" rx="2"/>'
        '<path d="M8 16v-4M12 16V9M16 16v-6"/>'
    ),
    "bin_per_site": (
        '<rect x="3.5" y="4.5" width="17" height="15" rx="2"/>'
        '<path d="M3.5 9.5h17M9.5 4.5v15M15 4.5v15"/>'
    ),
    "export_csv": (
        '<rect x="3.5" y="4" width="12" height="16" rx="1.5"/>'
        '<path d="M3.5 9h12M3.5 14h12M9.5 4v16"/>'
        '<path d="M17 12h4m0 0-2-2m2 2-2 2"/>'
    ),
    "export_html": (
        '<rect x="3.5" y="4.5" width="17" height="15" rx="2"/>'
        '<path d="M3.5 8.5h17"/>'
        '<path d="m10 12-2 2 2 2M14 12l2 2-2 2"/>'
    ),
    "export_html_log": (
        '<rect x="3.5" y="4" width="17" height="16" rx="2"/>'
        '<path d="M3.5 8h17"/>'
        '<path d="m7 12 2 2-2 2M11.5 16h5.5"/>'
    ),
    "keyword": (
        '<circle cx="10" cy="10" r="6"/>'
        '<path d="m14.5 14.5 5.5 5.5"/>'
        '<path d="M7 10h1.5l1-2 1.2 4 1-2H13"/>'
    ),
    # Color & theme controls
    "palette": (
        '<path d="M12 3a9 9 0 1 0 0 18h1.5a2 2 0 0 0 1.8-2.8 1.8 1.8 0 0 1 1.6-2.7H18a3 3 0 0 0 3-3A9 9 0 0 0 12 3z"/>'
        '<circle cx="8" cy="10" r="1" fill="{color}"/>'
        '<circle cx="11.5" cy="7.5" r="1" fill="{color}"/>'
        '<circle cx="15.5" cy="9.5" r="1" fill="{color}"/>'
    ),
    "reset_colors": (
        '<path d="M4 12a8 8 0 1 1 2.3 5.6"/>'
        '<path d="M4 8v4h4"/>'
        '<circle cx="12" cy="12" r="2.2"/>'
    ),
    "theme_dark": (
        '<path d="M20.2 14.5A8.2 8.2 0 0 1 9.5 3.8a8.5 8.5 0 1 0 10.7 10.7z"/>'
        '<path d="M16 5v2M15 6h2"/>'
    ),
    "theme_light": (
        '<circle cx="12" cy="12" r="4"/>'
        '<path d="M12 2.5v2.2M12 19.3v2.2M4.9 4.9l1.6 1.6M17.5 17.5l1.6 1.6M2.5 12h2.2M19.3 12h2.2M4.9 19.1l1.6-1.6M17.5 6.5l1.6-1.6"/>'
    ),
    # Datalog & dialog toolbar icons
    "copy": (
        '<rect x="9" y="8" width="11" height="13" rx="1.8"/>'
        '<path d="M6 16H5a1.5 1.5 0 0 1-1.5-1.5v-10A1.5 1.5 0 0 1 5 3h9a1.5 1.5 0 0 1 1.5 1.5V6"/>'
        '<path d="M12 12h5M12 15.5h5"/>'
    ),
    "save": (
        '<path d="M5 3.5h11l4.5 4.5V19a1.5 1.5 0 0 1-1.5 1.5H5A1.5 1.5 0 0 1 3.5 19V5A1.5 1.5 0 0 1 5 3.5z"/>'
        '<path d="M7.5 3.5v5h8v-5"/>'
        '<rect x="7.5" y="13" width="9" height="7.5" rx="0.5"/>'
    ),
    "exit": (
        '<path d="M10 4H5.5A1.5 1.5 0 0 0 4 5.5v13A1.5 1.5 0 0 0 5.5 20H10"/>'
        '<path d="M14 8l4 4-4 4"/>'
        '<path d="M9 12h9"/>'
    ),
    "find_next": (
        '<circle cx="9.5" cy="10" r="5"/>'
        '<path d="m13.2 13.7 3.3 3.3"/>'
        '<path d="M19.5 6.5v10m0 0-2.2-2.2m2.2 2.2 2.2-2.2"/>'
    ),
    "find_prev": (
        '<circle cx="9.5" cy="10" r="5"/>'
        '<path d="m13.2 13.7 3.3 3.3"/>'
        '<path d="M19.5 16.5v-10m0 0-2.2 2.2m2.2-2.2 2.2 2.2"/>'
    ),
    "home": (
        '<path d="M5 5h14"/>'
        '<path d="M12 19V9m0 0-4 4m4-4 4 4"/>'
    ),
    "end": (
        '<path d="M5 19h14"/>'
        '<path d="M12 5v10m0 0-4-4m4 4 4-4"/>'
    ),
    "path": (
        '<path d="M3 6.5A1.5 1.5 0 0 1 4.5 5h4.2l1.8 2h9A1.5 1.5 0 0 1 21 8.5v9A1.5 1.5 0 0 1 19.5 19h-15A1.5 1.5 0 0 1 3 17.5z"/>'
        '<circle cx="12" cy="13" r="1.5"/>'
    ),
    "clear": (
        '<circle cx="12" cy="12" r="8.5"/>'
        '<path d="m9 9 6 6M15 9l-6 6"/>'
    ),
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "search_fa": (
        '<circle cx="10.5" cy="10.5" r="6.5"/>'
        '<path d="m15.5 15.5 5 5"/>'
    ),
    "about_me": (
        '<circle cx="12" cy="8.5" r="3.5"/>'
        '<path d="M5.5 19.5a6.5 6.5 0 0 1 13 0"/>'
    ),
    "repair_info": (
        '<rect x="6" y="6" width="12" height="12" rx="2"/>'
        '<path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3"/>'
        '<path d="M9.5 14.5 14.5 9.5" stroke="{accent}"/>'
        '<circle cx="14.5" cy="9.5" r="1.4" fill="{accent}" stroke="none"/>'
        '<circle cx="9.5" cy="14.5" r="1.4" fill="{accent}" stroke="none"/>'
    ),
}


def icon_names() -> tuple[str, ...]:
    """Return sorted tuple of all registered icon identifiers."""
    return tuple(sorted(_ICONS.keys()))


@lru_cache(maxsize=256)
def svg_xml(name: str, color: str = "#E6EDF3", accent: str = "#00D4FF") -> str:
    """Render a 24x24 SVG document string for the requested icon name."""
    body = _ICONS.get(name)
    if body is None:
        raise KeyError(f"Unknown icon name: {name!r}")
    return (
        _SVG_HEADER.format(color=color)
        + body.format(color=color, accent=accent)
        + _SVG_FOOTER
    )


def svg_bytes(name: str, color: str = "#E6EDF3", accent: str = "#00D4FF") -> bytes:
    """Render UTF-8 encoded SVG bytes."""
    return svg_xml(name, color=color, accent=accent).encode("utf-8")


@lru_cache(maxsize=256)
def svg_data_uri(name: str, color: str = "#E6EDF3", accent: str = "#00D4FF") -> str:
    """Return `data:image/svg+xml;base64,...` URI for SVG Image consumers."""
    raw = svg_bytes(name, color=color, accent=accent)
    return "data:image/svg+xml;base64," + base64.b64encode(raw).decode("ascii")
