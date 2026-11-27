"""Shot-boundary mmap indexer and single-die datalog extractor."""

from __future__ import annotations

import mmap
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Iterable

from .keyword import KeywordQuery, extract_keyword_value
from .locate import discover_all_site_datalogs, locate_site_datalog

if TYPE_CHECKING:
    from ..core.model import Die

_TD_LINE_RE = re.compile(rb"^[TEFBG]:.{4}:.{4},.{4}:(\d{3}):", re.MULTILINE)


@dataclass(slots=True)
class SiteDatalogIndex:
    """Byte-offset spans per TD (shot+1) for a single site datalog file."""

    path: Path
    file_size: int
    td_spans: dict[int, list[tuple[int, int]]]
    exact: bool = False

    @classmethod
    def build(
        cls,
        path: Path,
        *,
        probe_step: int = 262_144,
        exact: bool = False,
    ) -> SiteDatalogIndex:
        p = Path(path)
        size = p.stat().st_size
        spans: dict[int, list[tuple[int, int]]] = {}
        if size == 0:
            return cls(path=p, file_size=0, td_spans=spans, exact=True)

        with p.open("rb") as fh:
            mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
            try:
                if exact or size <= probe_step * 2:
                    cur_td: int | None = None
                    span_start = 0
                    for m in _TD_LINE_RE.finditer(mm):
                        td = int(m.group(1))
                        if td != cur_td:
                            if cur_td is not None:
                                spans.setdefault(cur_td, []).append((span_start, m.start()))
                            cur_td = td
                            span_start = m.start()
                    if cur_td is not None:
                        spans.setdefault(cur_td, []).append((span_start, size))
                    return cls(path=p, file_size=size, td_spans=spans, exact=True)

                # Fast probe + binary-search boundary refinement across multi-100MB logs.
                probes: list[tuple[int, int]] = []
                off = 0
                while off < size:
                    m = _TD_LINE_RE.search(mm, off, min(size, off + 8192))
                    if m and (not probes or m.start() > probes[-1][0]):
                        probes.append((m.start(), int(m.group(1))))
                    off += probe_step

                tail_floor = probes[-1][0] + 1 if probes else 0
                tail_start = max(tail_floor, size - 8192)
                if tail_start < size:
                    tail_m = _TD_LINE_RE.search(mm, tail_start, size)
                    if tail_m and (not probes or tail_m.start() > probes[-1][0]):
                        probes.append((tail_m.start(), int(tail_m.group(1))))

                if not probes:
                    return cls(path=p, file_size=size, td_spans=spans, exact=False)

                transitions: list[tuple[int, int]] = [(probes[0][0], probes[0][1])]
                for i in range(len(probes) - 1):
                    p0, td0 = probes[i]
                    p1, td1 = probes[i + 1]
                    if td0 == td1:
                        continue
                    lo, hi = p0, p1
                    while hi - lo > 4096:
                        mid = (lo + hi) // 2
                        mm_m = _TD_LINE_RE.search(mm, mid, min(hi, mid + 8192))
                        if mm_m is None:
                            mm_m = _TD_LINE_RE.search(mm, mid, hi)
                        if mm_m and int(mm_m.group(1)) == td0:
                            lo = mm_m.end()
                        else:
                            hi = mid

                    cur = td0
                    scan_end = min(size, hi + 8192)
                    for m in _TD_LINE_RE.finditer(mm, lo, scan_end):
                        t = int(m.group(1))
                        if t != cur:
                            transitions.append((m.start(), t))
                            cur = t
                    if cur != td1:
                        for m in _TD_LINE_RE.finditer(mm, scan_end, min(size, p1 + 64)):
                            t = int(m.group(1))
                            if t != cur:
                                transitions.append((m.start(), t))
                                cur = t

                for i, (st, td) in enumerate(transitions):
                    en = transitions[i + 1][0] if i + 1 < len(transitions) else size
                    if en > st:
                        spans.setdefault(td, []).append((st, en))
                return cls(path=p, file_size=size, td_spans=spans, exact=False)
            finally:
                mm.close()


@dataclass(slots=True)
class DatalogExtractResult:
    """Extracted datalog lines for a single die."""

    sysdut: int
    x: int
    y: int
    td: int
    source_file: Path
    lines: list[str]
    elapsed_sec: float
    byte_count: int

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    def window_title(self) -> str:
        """Title matching VK_WMap.exe `DataLog of Die X:%d, Y:%d, Total line:%d, (Datalog Extract time:%.3f seconds)`."""
        return (
            f"DataLog of Die X:{self.x}, Y:{self.y}, Total line:{len(self.lines)}, "
            f"(Datalog Extract time:{self.elapsed_sec:.3f} seconds)"
        )

    def default_save_name(self, dbin: int) -> str:
        """Default save name matching `DATALOG_X%dY%d_DBIN%d.TXT`."""
        return f"DATALOG_X{self.x}Y{self.y}_DBIN{dbin}.TXT"


def direct_scan_die(
    path: str | Path,
    sysdut: int,
    x: int,
    y: int,
    td: int,
    *,
    strip_prefix: bool = False,
) -> list[str]:
    """Direct sequential line scan over a site datalog file (used for parity verification)."""
    p = Path(path)
    t_prefix = f"T:{sysdut:04d}:{x:04d},{y:04d}:{td:03d}:".encode("ascii")
    e_prefix = f"E:{sysdut:04d}:{x:04d},{y:04d}:{td:03d}:".encode("ascii")
    out: list[str] = []
    with p.open("rb") as fh:
        for raw in fh:
            if raw.startswith(t_prefix) or raw.startswith(e_prefix):
                line = raw.rstrip(b"\r\n").decode("latin-1")
                out.append(line[21:] if strip_prefix else line)
    return out


@dataclass
class DatalogStore:
    """Lazy-cached shot-boundary index store across all site datalog files."""

    search_dir: Path
    lot: str
    _indices: dict[int, SiteDatalogIndex] = field(default_factory=dict)

    def index_site(self, site: int, *, exact: bool = False) -> SiteDatalogIndex:
        existing = self._indices.get(site)
        if existing is not None and (not exact or existing.exact):
            return existing
        path = locate_site_datalog(self.search_dir, self.lot, site)
        idx = SiteDatalogIndex.build(path, exact=exact)
        self._indices[site] = idx
        return idx

    def index_all_sites(
        self,
        *,
        sites: Iterable[int] | None = None,
        exact: bool = False,
        progress_cb: Callable[[int, int, int], None] | None = None,
    ) -> dict[int, SiteDatalogIndex]:
        """Build shot-boundary indices for all discovered or specified sites."""
        if sites is None:
            site_files = discover_all_site_datalogs(self.search_dir, self.lot)
            target_sites = sorted(site_files.keys())
        else:
            site_files = {}
            target_sites = sorted(set(sites))

        total = len(target_sites)
        for i, site in enumerate(target_sites, 1):
            if site in site_files:
                existing = self._indices.get(site)
                if existing is None or (exact and not existing.exact):
                    self._indices[site] = SiteDatalogIndex.build(site_files[site], exact=exact)
            else:
                self.index_site(site, exact=exact)
            if progress_cb is not None:
                progress_cb(i, total, site)
        return dict(self._indices)

    def extract_die(
        self,
        site: int,
        sysdut: int,
        x: int,
        y: int,
        shot: int,
        *,
        include_shot_headers: bool = False,
        strip_prefix: bool = False,
        cancel_check: Callable[[], bool] | None = None,
    ) -> DatalogExtractResult:
        """Extract all datalog lines for `(sysdut, x, y, td=shot+1)` from site file."""
        t0 = time.perf_counter()
        td = shot + 1
        idx = self.index_site(site)
        spans = idx.td_spans.get(td)
        if not spans and not idx.exact:
            idx = self.index_site(site, exact=True)
            spans = idx.td_spans.get(td)

        lines: list[str] = []
        byte_count = 0
        if spans and idx.file_size > 0 and not (cancel_check is not None and cancel_check()):
            if include_shot_headers:
                g_pfx = f"G:----:----,----:{td:03d}:".encode("ascii")
                b_pfx = f"B:----:----,----:{td:03d}:".encode("ascii")
                f_pfx = f"F:----:----,----:{td:03d}:".encode("ascii")
                t_pfx = f"T:{sysdut:04d}:{x:04d},{y:04d}:{td:03d}:".encode("ascii")
                e_pfx = f"E:{sysdut:04d}:{x:04d},{y:04d}:{td:03d}:".encode("ascii")
                pat = re.compile(
                    b"^(?:"
                    + re.escape(g_pfx)
                    + b"|"
                    + re.escape(b_pfx)
                    + b"|"
                    + re.escape(f_pfx)
                    + b"|"
                    + re.escape(t_pfx)
                    + b"|"
                    + re.escape(e_pfx)
                    + b")[^\r\n]*",
                    re.MULTILINE,
                )
            else:
                pat = re.compile(
                    rf"^[TE]:{sysdut:04d}:{x:04d},{y:04d}:{td:03d}:[^\r\n]*".encode("ascii"),
                    re.MULTILINE,
                )

            with idx.path.open("rb") as fh:
                mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
                try:
                    cancelled = False
                    for st, en in spans:
                        if cancelled or (cancel_check is not None and cancel_check()):
                            break
                        for hit_idx, m in enumerate(pat.finditer(mm, st, en)):
                            if cancel_check is not None and (hit_idx & 255) == 0 and cancel_check():
                                cancelled = True
                                break
                            raw = m.group(0)
                            byte_count += len(raw)
                            text = raw.decode("latin-1")
                            lines.append(text[21:] if strip_prefix else text)
                finally:
                    mm.close()

        elapsed = time.perf_counter() - t0
        return DatalogExtractResult(
            sysdut=sysdut,
            x=x,
            y=y,
            td=td,
            source_file=idx.path,
            lines=lines,
            elapsed_sec=elapsed,
            byte_count=byte_count,
        )

    def scan_keyword_wafer(
        self,
        dies: Iterable[Die],
        query: KeywordQuery,
        *,
        include_shot_headers: bool = False,
        strip_prefix: bool = False,
        cancel_check: Callable[[], bool] | None = None,
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> dict[tuple[int, int], str]:
        """Scan site datalog files once per site via ``mmap.find`` for keyword values."""
        if not query.keyword:
            return {}
        kw_bytes = query.keyword.encode("latin-1", errors="ignore")
        if not kw_bytes:
            return {}

        target_dies = [d for d in dies if d.site > 0]
        total = len(target_dies)
        if total == 0:
            return {}

        by_site: dict[int, list[Die]] = {}
        for d in target_dies:
            by_site.setdefault(d.site, []).append(d)

        results: dict[tuple[int, int], str] = {}
        processed = 0
        if progress_cb is not None:
            progress_cb(0, total)

        for site, site_dies in sorted(by_site.items()):
            if cancel_check is not None and cancel_check():
                break
            try:
                site_path = locate_site_datalog(self.search_dir, self.lot, site)
            except FileNotFoundError:
                processed += len(site_dies)
                if progress_cb is not None:
                    progress_cb(processed, total)
                continue

            die_map: dict[tuple[int, int, int, int], Die] = {}
            td_pending: dict[int, set[tuple[int, int, int, int]]] = {}
            for d in site_dies:
                td = d.shot + 1
                key = (d.sysdut, d.x, d.y, td)
                die_map[key] = d
                td_pending.setdefault(td, set()).add(key)

            remaining = len(die_map)
            size = site_path.stat().st_size
            if size > 0 and remaining > 0:
                with site_path.open("rb") as fh:
                    mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
                    try:
                        pos = 0
                        hits = 0
                        while pos < size and remaining > 0:
                            if cancel_check is not None and (hits & 1023) == 0 and cancel_check():
                                break
                            hit = mm.find(kw_bytes, pos)
                            if hit == -1:
                                break
                            hits += 1
                            nl_prev = mm.rfind(b"\n", 0, hit)
                            line_start = 0 if nl_prev == -1 else nl_prev + 1
                            nl_next = mm.find(b"\n", hit)
                            raw_end = size if nl_next == -1 else nl_next
                            pos = size if nl_next == -1 else nl_next + 1
                            if raw_end > line_start and mm[raw_end - 1] == 13:
                                raw_end -= 1
                            if raw_end - line_start < 21:
                                continue
                            raw = mm[line_start:raw_end]
                            kind = raw[0]
                            if kind not in (84, 69, 71, 66, 70):  # T, E, G, B, F
                                continue
                            if raw[1] != 58 or raw[6] != 58 or raw[11] != 44 or raw[16] != 58 or raw[20] != 58:
                                continue
                            try:
                                td = int(raw[17:20])
                            except ValueError:
                                continue
                            pending = td_pending.get(td)
                            if not pending:
                                continue
                            if kind in (84, 69):
                                try:
                                    key = (int(raw[2:6]), int(raw[7:11]), int(raw[12:16]), td)
                                except ValueError:
                                    continue
                                if key not in pending:
                                    continue
                                text = raw.decode("latin-1")
                                val = extract_keyword_value((text[21:] if strip_prefix else text,), query)
                                if val is not None:
                                    d = die_map[key]
                                    results[(d.x, d.y)] = val
                                    pending.remove(key)
                                    remaining -= 1
                            elif include_shot_headers and raw[2:16] == b"----:----,----":
                                text = raw.decode("latin-1")
                                val = extract_keyword_value((text[21:] if strip_prefix else text,), query)
                                if val is not None:
                                    for key in list(pending):
                                        d = die_map[key]
                                        results[(d.x, d.y)] = val
                                    remaining -= len(pending)
                                    pending.clear()
                    finally:
                        mm.close()

            processed += len(site_dies)
            if progress_cb is not None:
                progress_cb(processed, total)

        return results
