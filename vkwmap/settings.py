"""INI settings persistence compatible with VK_WMap.INI keys."""

from __future__ import annotations

import configparser
import sys
from dataclasses import dataclass, field
from pathlib import Path

SECTION = "Setting"


def _default_ini_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "VK_WMap.INI"
    return Path(__file__).resolve().parent.parent / "VK_WMap.INI"


DEFAULT_INI_PATH = _default_ini_path()


@dataclass
class AppSettings:
    """Application settings persisted in VK_WMap.INI."""

    wafer_path: str = ""
    keyword: str = ""
    sub_keyword: str = ""
    keyword_sel: int = 0  # 0=EOL, 1=Number, 2=Length, 3=SpanExcluding
    keyword_len: int = 10
    whole_word: bool = False
    exclude_chars: str = ",;_+-*/"
    skipped_version: str = ""
    ini_path: Path = field(default_factory=_default_ini_path)

    @classmethod
    def load(cls, ini_path: Path | None = None) -> AppSettings:
        path = ini_path or _default_ini_path()
        settings = cls(ini_path=path)
        if not path.exists():
            return settings
        cp = configparser.ConfigParser()
        cp.read(path, encoding="utf-8")
        if not cp.has_section(SECTION):
            return settings
        sec = cp[SECTION]
        settings.wafer_path = sec.get("WaferPath", "")
        settings.keyword = sec.get("KeyWord", "")
        settings.sub_keyword = sec.get("SubKeyWord", "")
        settings.keyword_sel = sec.getint("KeyWordSel", 0)
        settings.keyword_len = sec.getint("KeyWordLen", 10)
        settings.whole_word = sec.getboolean("WholeWord", False)
        settings.exclude_chars = sec.get("ExcludeChars", ",;_+-*/")
        settings.skipped_version = sec.get("SkippedVersion", "")
        return settings

    def save(self) -> None:
        cp = configparser.ConfigParser()
        cp.optionxform = str  # preserve exact PascalCase key names
        if self.ini_path.exists():
            cp.read(self.ini_path, encoding="utf-8")
        if not cp.has_section(SECTION):
            cp.add_section(SECTION)
        cp[SECTION]["WaferPath"] = self.wafer_path
        cp[SECTION]["KeyWord"] = self.keyword
        cp[SECTION]["SubKeyWord"] = self.sub_keyword
        cp[SECTION]["KeyWordSel"] = str(self.keyword_sel)
        cp[SECTION]["KeyWordLen"] = str(self.keyword_len)
        cp[SECTION]["WholeWord"] = "1" if self.whole_word else "0"
        cp[SECTION]["ExcludeChars"] = self.exclude_chars
        cp[SECTION]["SkippedVersion"] = self.skipped_version
        self.ini_path.parent.mkdir(parents=True, exist_ok=True)
        with self.ini_path.open("w", encoding="utf-8") as fh:
            cp.write(fh)
