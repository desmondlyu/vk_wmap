"""Stub parsers for V4K/V5K/V6K/XML formats (out of scope; no samples available)."""

from __future__ import annotations

from pathlib import Path

from ..core.model import RangeMode, WaferMap
from .base import CommonMap


class _StubBinaryParser(CommonMap):
    prefixes: tuple[str, ...] = ()

    @classmethod
    def sniff(cls, path: Path) -> bool:
        upper = path.name.upper()
        if upper == "WAFERMAP.BIN":
            return True
        return any(upper.startswith(pfx) for pfx in cls.prefixes)

    def load(self, path: Path, mode: RangeMode = "compat") -> WaferMap:
        raise NotImplementedError(
            f"{self.name} parser is not implemented yet (no real sample files available for {path.name})."
        )


class WMapV4KVerB(_StubBinaryParser):
    name = "WMap_V4KVerB"
    prefixes = ("WM", "RM", "RB")


class WMapV5KV4KVerC(_StubBinaryParser):
    name = "WMap_V5KV4KVerC"
    prefixes = ()


class WMapV5KVerC0302(_StubBinaryParser):
    name = "WMap_V5K_VerC0302"
    prefixes = ()


class WMapV5KVerC0307(_StubBinaryParser):
    name = "WMap_V5K_VerC0307"
    prefixes = ()


class WMapV6KVerD0603(_StubBinaryParser):
    name = "WMap_V6K_VerD0603"
    prefixes = ()


class WMapXML(CommonMap):
    name = "WMap_XML"

    @classmethod
    def sniff(cls, path: Path) -> bool:
        if path.suffix.lower() == ".xml":
            return True
        if not path.is_file():
            return False
        try:
            with path.open("rb") as fh:
                head = fh.read(512)
            return b"<resultmap" in head
        except OSError:
            return False

    def load(self, path: Path, mode: RangeMode = "compat") -> WaferMap:
        raise NotImplementedError(
            f"{self.name} parser is not implemented yet (no real sample files available for {path.name})."
        )
