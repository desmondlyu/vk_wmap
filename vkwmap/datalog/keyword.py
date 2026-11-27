"""Keyword in datalog value extraction matching InputStringBox (Dialog 162)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Literal

KeywordMode = Literal["eol", "number", "length", "span_excluding"]

_NUMBER_RE = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")


@dataclass(slots=True)
class KeywordQuery:
    """Query parameters matching Dialog 162 (`Input String`)."""

    keyword: str
    sub_keyword: str = ""
    whole_word: bool = False
    mode: KeywordMode = "eol"
    length: int = 10
    exclude_chars: str = ",;_+-*/"


def _find_keyword(text: str, needle: str, *, whole_word: bool, start: int = 0) -> int | None:
    if not needle:
        return start
    if not whole_word:
        idx = text.find(needle, start)
        return None if idx == -1 else idx + len(needle)

    pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(needle)}(?![A-Za-z0-9_])")
    m = pattern.search(text, start)
    return None if m is None else m.end()


def extract_keyword_value(lines: Iterable[str], query: KeywordQuery) -> str | None:
    """Search `lines` for `query.keyword` (+ optional `sub_keyword`) and extract value."""
    if not query.keyword:
        return None

    for line in lines:
        pos = _find_keyword(line, query.keyword, whole_word=query.whole_word)
        if pos is None:
            continue
        if query.sub_keyword:
            pos = _find_keyword(line, query.sub_keyword, whole_word=query.whole_word, start=pos)
            if pos is None:
                continue

        rest = line[pos:]
        if query.mode == "eol":
            return rest.strip()
        if query.mode == "number":
            m = _NUMBER_RE.search(rest)
            return m.group(0) if m else None
        if query.mode == "length":
            n = max(0, query.length)
            return rest[:n]
        if query.mode == "span_excluding":
            trimmed = rest.lstrip()
            excl = set(query.exclude_chars)
            chars: list[str] = []
            for ch in trimmed:
                if ch in excl:
                    break
                chars.append(ch)
            return "".join(chars)
        raise ValueError(f"Unsupported keyword mode: {query.mode!r}")
    return None
