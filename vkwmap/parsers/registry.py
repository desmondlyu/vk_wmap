"""Format sniffing and parser dispatch."""

from __future__ import annotations

from pathlib import Path

from ..core.model import RangeMode, WaferMap
from .base import CommonMap
from .stubs import (
    WMapV4KVerB,
    WMapV5KVerC0302,
    WMapV5KVerC0307,
    WMapV5KV4KVerC,
    WMapV6KVerD0603,
    WMapXML,
)
from .t5830_wmd import WMapT5830

PARSERS: tuple[type[CommonMap], ...] = (
    WMapT5830,
    WMapXML,
    WMapV4KVerB,
    WMapV5KV4KVerC,
    WMapV5KVerC0302,
    WMapV5KVerC0307,
    WMapV6KVerD0603,
)


def sniff_format(path: str | Path) -> type[CommonMap]:
    """Identify the parser class matching `path`."""
    p = Path(path)
    for parser_cls in PARSERS:
        if parser_cls.sniff(p):
            return parser_cls
    raise ValueError(f"Unrecognized wafer map format: {p}")


def load_wafer_map(path: str | Path, mode: RangeMode = "compat") -> WaferMap:
    """Load a wafer map file using the appropriate parser."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Wafer map file not found: {p}")
    parser_cls = sniff_format(p)
    return parser_cls().load(p, mode=mode)
