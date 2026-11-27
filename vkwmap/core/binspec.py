"""Bin filter specification parser (`1-10,15,100` + match / not match)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .model import BinType, Die


def parse_bin_spec(spec: str) -> frozenset[int]:
    """Parse a comma-separated bin/range specification into a frozenset of ints."""
    text = spec.strip()
    if not text:
        raise ValueError("Bin filter specification cannot be empty.")

    values: set[int] = set()
    for raw_part in text.split(","):
        part = raw_part.strip()
        if not part:
            continue
        if "-" in part and not part.startswith("-"):
            pieces = part.split("-", 1)
            try:
                start = int(pieces[0].strip())
                end = int(pieces[1].strip())
            except ValueError as exc:
                raise ValueError(f"Invalid bin range token: {part!r}") from exc
            lo, hi = (start, end) if start <= end else (end, start)
            if hi - lo > 1_000_000:
                raise ValueError(f"Bin range too large: {part!r}")
            values.update(range(lo, hi + 1))
        else:
            # Handle negative single value or negative range like "-5--1"
            if part.startswith("-") and "-" in part[1:]:
                idx = part.find("-", 1)
                try:
                    start = int(part[:idx].strip())
                    end = int(part[idx + 1 :].strip())
                except ValueError as exc:
                    raise ValueError(f"Invalid bin range token: {part!r}") from exc
                lo, hi = (start, end) if start <= end else (end, start)
                values.update(range(lo, hi + 1))
            else:
                try:
                    values.add(int(part))
                except ValueError as exc:
                    raise ValueError(f"Invalid bin token: {part!r}") from exc

    if not values:
        raise ValueError("Bin filter specification produced no bin numbers.")
    return frozenset(values)


@dataclass(slots=True, frozen=True)
class BinFilter:
    """Filter matching or excluding specified bin numbers."""

    spec: str
    match: bool = True
    bins: frozenset[int] = frozenset()

    def __post_init__(self) -> None:
        if not self.bins:
            object.__setattr__(self, "bins", parse_bin_spec(self.spec))

    def matches(self, value: int | None) -> bool:
        """Return True if a non-None value satisfies the filter."""
        if value is None:
            return False
        hit = value in self.bins
        return hit if self.match else not hit

    def filter_dies(
        self,
        dies: Iterable[Die],
        *,
        bin_type: BinType = BinType.DATA_BIN,
    ) -> list[Die]:
        """Return all dies matching this filter for the given bin_type."""
        return [
            d
            for d in dies
            if self.matches(d.numeric_value_for_bin_type(bin_type))
        ]

    def format_result_message(self, bin_type_name: str, found_count: int) -> str:
        """Format Count result text matching original `%s : %s\\r\\n\\r\\nFound : %d`."""
        mode_tag = "" if self.match else "Not match "
        return f"{bin_type_name} : {mode_tag}{self.spec.strip()}\r\n\r\nFound : {found_count}"
