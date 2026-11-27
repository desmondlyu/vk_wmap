"""Abstract parser interface matching VK_WMap commonMap."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from ..core.model import RangeMode, WaferMap


class CommonMap(ABC):
    """Base interface for wafer map format parsers."""

    name: str = "commonMap"

    @classmethod
    @abstractmethod
    def sniff(cls, path: Path) -> bool:
        """Return True if this parser recognizes the given file."""

    @abstractmethod
    def load(self, path: Path, mode: RangeMode = "compat") -> WaferMap:
        """Parse the wafer map file and return a WaferMap."""
