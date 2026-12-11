"""Shot-boundary mmap indexer and single-die datalog extractor."""

from __future__ import annotations

import mmap
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Iterable, Literal, Sequence

from .keyword import KeywordQuery, extract_keyword_value
from .locate import discover_all_site_datalogs, locate_site_datalog
from ..reports.bin_per_site import PerSiteTestTimeMatrix, build_test_time_matrix
from .parametric import (
    DieParamValue,
    ParamExtractionSpec,
    WaferParamScanResult,
    compile_line_signature_regex,
    compute_param_stats,
    extract_clean_header,
    extract_fast_anchor_bytes,
    extract_value_from_line,
)
from .repair import (
    DieRepairInfo,
    RblkRepairEntry,
    WaferRepairScanResult,
    build_cam_repair_entries,
    extract_header_test_no,
    parse_cam_no_line,
    parse_ra_after_before_line,
    parse_rblk_cam_used_no,
    parse_rblk_repairable_line,
)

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
    line_kinds: list[str] | None = None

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


def locate_matching_line(
    lines: Sequence[str],
    line_kinds: Sequence[str] | None,
    target_text: str,
    *,
    target_kind: str | None = None,
    occ_index: int = 0,
    find_last: bool = False,
) -> int | None:
    """Find 1-based line number matching `(target_kind, target_text)` at `occ_index` (or last match)."""
    use_kind = target_kind is not None and line_kinds is not None
    if find_last:
        last_exact: int | None = None
        last_fallback: int | None = None
        needle = target_text.strip()
        for idx, body in enumerate(lines, 1):
            if body == target_text or (needle and body.strip() == needle):
                last_fallback = idx
                if not use_kind or (idx - 1 < len(line_kinds) and line_kinds[idx - 1] == target_kind):
                    last_exact = idx
        return last_exact if last_exact is not None else last_fallback

    seen = 0
    fallback: int | None = None
    for idx, body in enumerate(lines, 1):
        if body != target_text:
            continue
        if fallback is None:
            fallback = idx
        if not use_kind or (idx - 1 < len(line_kinds) and line_kinds[idx - 1] == target_kind):
            if seen == occ_index:
                return idx
            seen += 1
    return fallback


def _parse_datalog_line_header(raw: bytes) -> tuple[int, int] | None:
    """Validate VK datalog prefix `K:SSSS:XXXX,YYYY:TTT:` and return `(kind_byte, td)`."""
    if len(raw) < 21:
        return None
    kind = raw[0]
    if kind not in (84, 69, 71, 66, 70):  # T, E, G, B, F
        return None
    if (
        raw[1] != 58
        or raw[6] != 58
        or raw[11] != 44
        or raw[16] != 58
        or raw[20] != 58
    ):
        return None
    try:
        td = int(raw[17:20])
    except ValueError:
        return None
    return kind, td


_EFA_HEADER_RE = re.compile(rb"#{4,}\s*[^#\r\n]*\.[^#\r\n]*#{4,}")
_TEST_HEADER_BYTES_RE = re.compile(rb"#{4,}\s*[^#\r\n]*[A-Za-z0-9][^#\r\n]*#{4,}")
_TEST_HEADER_STR_RE = re.compile(r"#{4,}\s*[^#\r\n]*[A-Za-z0-9][^#\r\n]*#{4,}")
_WS_COLLAPSE_RE = re.compile(r"\s+")
_TOTAL_TEST_TIME_RE = re.compile(
    rb"^[A-Z]:[^:]*:[^:]*:(\d+):Total Test Time\s*=\s*([+-]?\d+(?:\.\d+)?)\s*(?:\(([^)]*)\))?",
    re.IGNORECASE | re.MULTILINE,
)
_DUT_TEST_TIME_RE = re.compile(
    rb"^E:[^:]*:[^:]*:(\d+):.*?Current DUT Test Time\s*=\s*([+-]?\d+(?:\.\d+)?)\s*(?:\(([^)]*)\))?",
    re.IGNORECASE | re.MULTILINE,
)


def compile_wildcard_bytes(
    pattern: str,
    *,
    case_sensitive: bool = False,
) -> tuple[bytes, re.Pattern[bytes]]:
    """Compile a Latin-1 `*`/`?` wildcard keyword into an unanchored bytes regex."""
    stripped = pattern.strip()
    core = stripped.strip("*")
    if not core or not any(ch not in ("*", "?") for ch in core):
        raise ValueError("Keyword must contain at least one non-wildcard character.")
    core_bytes = core.encode("latin-1")
    parts: list[bytes] = []
    for byte in core_bytes:
        if byte == 42:  # '*'
            parts.append(b"[^\r\n]*")
        elif byte == 63:  # '?'
            parts.append(b"[^\r\n]")
        else:
            parts.append(re.escape(bytes((byte,))))
    core_pat = b"".join(parts)
    flags = 0 if case_sensitive else re.IGNORECASE
    return core_pat, re.compile(core_pat, flags)


def _extract_wildcard_anchor(pattern: str) -> bytes:
    """Return longest contiguous literal segment from a `*`/`?` wildcard pattern."""
    segments = [seg for seg in re.split(r"[*?]+", pattern.strip()) if seg]
    if not segments:
        raise ValueError("Keyword must contain at least one non-wildcard character.")
    longest = max(segments, key=len)
    return longest.encode("latin-1")


ContextMatchMode = Literal["between", "adjacent"]


def _clean_header_display(raw: str) -> str:
    stripped = raw.strip()
    if not stripped:
        return ""
    if "#" in stripped:
        cleaned = extract_clean_header(stripped)
        return "" if cleaned == "(No Header)" else cleaned
    return _WS_COLLAPSE_RE.sub(" ", stripped)


def normalize_header_needle(raw: str) -> str:
    """Normalize a raw or partial `####` test header for case-insensitive matching."""
    return _clean_header_display(raw).lower()


@dataclass(slots=True, frozen=True)
class KeywordContextFilter:
    """Optional test-header context constraints around a Keyword FA line match."""

    prev_header: str = ""
    current_header: str = ""
    next_header: str = ""
    mode: ContextMatchMode = "between"

    def normalized(self) -> tuple[str, str, str]:
        return (
            normalize_header_needle(self.prev_header),
            normalize_header_needle(self.current_header),
            normalize_header_needle(self.next_header),
        )

    @property
    def is_active(self) -> bool:
        return any(self.normalized())

    def summary_label(self) -> str:
        p = _clean_header_display(self.prev_header)
        c = _clean_header_display(self.current_header)
        n = _clean_header_display(self.next_header)
        parts: list[str] = []
        if p:
            parts.append(f"↑{p}")
        if c:
            parts.append(f"●{c}")
        if n:
            parts.append(f"↓{n}")
        if not parts:
            return ""
        return f"Ctx({self.mode}): " + " | ".join(parts)


def matches_header_context(
    headers: Sequence[str],
    sec_idx: int,
    ctx: KeywordContextFilter | None,
) -> bool:
    """Check whether section `sec_idx` in `headers` satisfies `ctx`."""
    if ctx is None:
        return True
    prev_q, cur_q, next_q = ctx.normalized()
    if not (prev_q or cur_q or next_q):
        return True

    n = len(headers)
    cur_h = headers[sec_idx].lower() if 0 <= sec_idx < n else ""
    if cur_q and cur_q not in cur_h:
        return False

    if ctx.mode == "adjacent":
        prev_h = headers[sec_idx - 1].lower() if sec_idx >= 1 else ""
        next_h = headers[sec_idx + 1].lower() if 0 <= sec_idx + 1 < n else ""
        if prev_q and prev_q not in prev_h:
            return False
        if next_q and next_q not in next_h:
            return False
        return True

    # "between" mode: target must sit inside a valid [prev ... next] bracket.
    if prev_q and next_q:
        found_prev = False
        for j in range(sec_idx - 1, -1, -1):
            hj = headers[j].lower()
            if prev_q in hj:
                found_prev = True
                break
            if next_q in hj:
                return False
        if not found_prev:
            return False
        for k in range(max(0, sec_idx + 1), n):
            hk = headers[k].lower()
            if next_q in hk:
                return True
            if prev_q in hk:
                return False
        return False
    if prev_q:
        return any(prev_q in headers[j].lower() for j in range(max(0, sec_idx)))
    if next_q:
        return any(next_q in headers[k].lower() for k in range(max(0, sec_idx + 1), n))
    return True


@dataclass(slots=True, frozen=True)
class DieKeywordLineMatch:
    """Single-die keyword line match enriched with surrounding test headers."""

    line_no: int
    line_text: str
    prev_header: str = ""
    test_header: str = ""
    next_header: str = ""


def _build_line_header_timeline(lines: Sequence[str]) -> tuple[list[str], list[int]]:
    """Collect deduplicated `####` headers in order and map each line to its section index."""
    headers: list[str] = []
    line_sec_indices: list[int] = []
    for ln in lines:
        if _TEST_HEADER_STR_RE.search(ln):
            clean = extract_clean_header(ln)
            if clean != "(No Header)" and (not headers or headers[-1] != clean):
                headers.append(clean)
        line_sec_indices.append(len(headers) - 1)
    return headers, line_sec_indices


def get_line_header_context(lines: Sequence[str], line_no_1based: int) -> tuple[str, str, str]:
    """Return `(prev_header, current_header, next_header)` for 1-based `line_no_1based`."""
    if not lines:
        return "", "", ""
    headers, sec_indices = _build_line_header_timeline(lines)
    idx = max(0, min(len(lines) - 1, line_no_1based - 1))
    sec_idx = sec_indices[idx]
    cur_hdr = headers[sec_idx] if 0 <= sec_idx < len(headers) else ""
    prev_hdr = headers[sec_idx - 1] if sec_idx >= 1 else ""
    next_hdr = headers[sec_idx + 1] if 0 <= sec_idx + 1 < len(headers) else ""
    return prev_hdr, cur_hdr, next_hdr


def search_die_lines_with_context(
    lines: Sequence[str],
    keyword: str,
    *,
    case_sensitive: bool = False,
    wildcard: bool = False,
    context_filter: KeywordContextFilter | None = None,
) -> list[DieKeywordLineMatch]:
    """Search single-die `lines` for `keyword` with optional header context filtering."""
    kw = keyword.strip()
    if not kw:
        return []
    kw_re: re.Pattern[str] | None = None
    if wildcard and ("*" in kw or "?" in kw):
        core = kw.strip("*")
        if not core or not any(ch not in ("*", "?") for ch in core):
            return []
        parts = [
            r"[^\r\n]*" if ch == "*" else (r"[^\r\n]" if ch == "?" else re.escape(ch))
            for ch in core
        ]
        kw_re = re.compile("".join(parts), 0 if case_sensitive else re.IGNORECASE)
    headers, sec_indices = _build_line_header_timeline(lines)
    needle = kw if case_sensitive else kw.lower()
    out: list[DieKeywordLineMatch] = []
    n_headers = len(headers)
    for line_no, ln in enumerate(lines, 1):
        if kw_re is not None:
            if kw_re.search(ln) is None:
                continue
        else:
            hay = ln if case_sensitive else ln.lower()
            if needle not in hay:
                continue
        sec_idx = sec_indices[line_no - 1]
        if context_filter is not None and context_filter.is_active:
            if not matches_header_context(headers, sec_idx, context_filter):
                continue
        cur_hdr = headers[sec_idx] if 0 <= sec_idx < n_headers else ""
        prev_hdr = headers[sec_idx - 1] if sec_idx >= 1 else ""
        next_hdr = headers[sec_idx + 1] if 0 <= sec_idx + 1 < n_headers else ""
        out.append(
            DieKeywordLineMatch(
                line_no=line_no,
                line_text=ln,
                prev_header=prev_hdr,
                test_header=cur_hdr,
                next_header=next_hdr,
            )
        )
    return out


@dataclass(slots=True, frozen=True)
class KeywordLineMatch:
    """Single keyword-matching datalog line bound to a die."""

    die: Die
    kind: str
    line_text: str
    occ_index: int = 0
    file_offset: int = 0
    prev_header: str = ""
    test_header: str = ""
    next_header: str = ""


@dataclass(slots=True)
class WaferKeywordScanResult:
    """Wafer-wide keyword scan result listing all matching lines per die."""

    keyword: str
    matches: list[KeywordLineMatch]
    total_dies: int
    matched_die_count: int
    elapsed_sec: float
    truncated: bool = False
    cancelled: bool = False


@dataclass(slots=True, frozen=True)
class EfaLineMatch:
    """Single EFA keyword match bound to a die plus its nearest upward #### test header."""

    die: Die
    kind: str
    test_header: str
    line_text: str
    occ_index: int = 0
    file_offset: int = 0


@dataclass(slots=True)
class WaferEfaScanResult:
    """EFA scan result for selected Cat/Site dies."""

    keyword: str
    matches: list[EfaLineMatch]
    total_dies: int
    matched_die_count: int
    elapsed_sec: float
    truncated: bool = False
    cancelled: bool = False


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


def _iter_file_line_buffers(
    path: Path,
    cancel_check: Callable[[], bool] | None = None,
    *,
    chunk_size: int = 262_144,
    spans: Sequence[tuple[int, int]] | None = None,
) -> Iterable[tuple[int, bytes, bool]]:
    """Yield `(buf_offset, buf, is_eof_tail)` line-aligned blocks across `spans`."""
    file_size = path.stat().st_size
    if file_size == 0:
        return
    if spans is None:
        ranges: list[tuple[int, int]] = [(0, file_size)]
    else:
        ranges = []
        for st, en in sorted(spans):
            s = max(0, st)
            e = min(file_size, en)
            if e <= s:
                continue
            if ranges and s <= ranges[-1][1]:
                ranges[-1] = (ranges[-1][0], max(ranges[-1][1], e))
            else:
                ranges.append((s, e))
    if not ranges:
        return

    with path.open("rb") as fh:
        for span_start, span_end in ranges:
            if cancel_check is not None and cancel_check():
                return
            if span_start > 0:
                fh.seek(span_start)
            pos_in_file = span_start
            carry = b""
            carry_offset = span_start
            while pos_in_file < span_end:
                if cancel_check is not None and cancel_check():
                    return
                to_read = min(chunk_size, span_end - pos_in_file)
                chunk = fh.read(to_read)
                if not chunk:
                    break
                pos_in_file += len(chunk)
                data = carry + chunk if carry else chunk
                last_nl = data.rfind(b"\n")
                if last_nl == -1:
                    carry = data
                    continue
                buf = data[: last_nl + 1]
                next_carry = data[last_nl + 1 :]
                buf_offset = carry_offset
                carry = next_carry
                carry_offset += len(buf)
                yield buf_offset, buf, False

            if carry and (cancel_check is None or not cancel_check()):
                yield carry_offset, carry, True


def _iter_chunked_matching_lines(
    path: Path,
    kw_bytes: bytes,
    kw_re: re.Pattern[bytes] | None,
    cancel_check: Callable[[], bool] | None = None,
    *,
    chunk_size: int = 262_144,
    spans: Sequence[tuple[int, int]] | None = None,
) -> Iterable[tuple[int, bytes]]:
    """Stream complete lines matching `kw_bytes` / `kw_re` in 256 KB chunks."""
    if not kw_bytes and kw_re is None:
        return
    for buf_offset, buf, is_tail in _iter_file_line_buffers(
        path, cancel_check, chunk_size=chunk_size, spans=spans
    ):
        if is_tail:
            matched = (
                (buf.find(kw_bytes) != -1)
                if kw_re is None
                else (kw_re.search(buf) is not None)
            )
            if matched:
                raw_end = len(buf)
                if raw_end > 0 and buf[raw_end - 1] == 13:
                    raw_end -= 1
                yield buf_offset, buf[:raw_end]
            continue

        pos = 0
        buf_len = len(buf)
        while pos < buf_len:
            if kw_re is None:
                hit = buf.find(kw_bytes, pos)
            else:
                m = kw_re.search(buf, pos)
                hit = -1 if m is None else m.start()
            if hit == -1:
                break
            nl_prev = buf.rfind(b"\n", 0, hit)
            line_start = 0 if nl_prev == -1 else nl_prev + 1
            nl_next = buf.find(b"\n", hit)
            raw_end = buf_len if nl_next == -1 else nl_next
            pos = buf_len if nl_next == -1 else nl_next + 1
            if raw_end > line_start and buf[raw_end - 1] == 13:
                raw_end -= 1
            yield (buf_offset + line_start), buf[line_start:raw_end]


def _iter_chunked_dual_find_lines(
    path: Path,
    needle_a: bytes,
    needle_b: bytes,
    *,
    case_sensitive_b: bool = False,
    extra_line_prefix: bytes | None = None,
    cancel_check: Callable[[], bool] | None = None,
    chunk_size: int = 262_144,
    spans: Sequence[tuple[int, int]] | None = None,
) -> Iterable[tuple[int, bytes]]:
    """Stream lines matching `needle_a`, `needle_b`, or `extra_line_prefix` at line start."""
    if not needle_a or not needle_b:
        return
    nb = needle_b if case_sensitive_b else needle_b.lower()
    same_needle = case_sensitive_b and needle_a == nb
    nl_extra = (b"\n" + extra_line_prefix) if extra_line_prefix else None
    for buf_offset, buf, is_tail in _iter_file_line_buffers(
        path, cancel_check, chunk_size=chunk_size, spans=spans
    ):
        buf_b = buf if (case_sensitive_b or same_needle) else buf.lower()
        if is_tail:
            hit_a = buf.find(needle_a) != -1
            hit_b = False if same_needle else (buf_b.find(nb) != -1)
            hit_ex = bool(extra_line_prefix and buf.startswith(extra_line_prefix))
            if hit_a or hit_b or hit_ex:
                raw_end = len(buf)
                if raw_end > 0 and buf[raw_end - 1] == 13:
                    raw_end -= 1
                yield buf_offset, buf[:raw_end]
            continue

        buf_len = len(buf)
        na_pos = buf.find(needle_a, 0)
        nb_pos = -1 if same_needle else buf_b.find(nb, 0)
        ex_pos = -1
        if extra_line_prefix:
            if buf.startswith(extra_line_prefix):
                ex_pos = 0
            elif nl_extra is not None:
                m_ex = buf.find(nl_extra, 0)
                if m_ex != -1:
                    ex_pos = m_ex + 1
        while na_pos != -1 or nb_pos != -1 or ex_pos != -1:
            hit = -1
            for cand in (na_pos, nb_pos, ex_pos):
                if cand != -1 and (hit == -1 or cand < hit):
                    hit = cand
            nl_prev = buf.rfind(b"\n", 0, hit)
            line_start = 0 if nl_prev == -1 else nl_prev + 1
            nl_next = buf.find(b"\n", hit)
            raw_end = buf_len if nl_next == -1 else nl_next
            pos = buf_len if nl_next == -1 else nl_next + 1
            if raw_end > line_start and buf[raw_end - 1] == 13:
                raw_end -= 1
            yield (buf_offset + line_start), buf[line_start:raw_end]
            if na_pos != -1 and na_pos < pos:
                na_pos = buf.find(needle_a, pos)
            if not same_needle and nb_pos != -1 and nb_pos < pos:
                nb_pos = buf_b.find(nb, pos)
            if ex_pos != -1 and ex_pos < pos:
                m_ex = buf.find(nl_extra, pos - 1) if nl_extra is not None else -1
                ex_pos = (m_ex + 1) if m_ex != -1 else -1


def _iter_reverse_file_line_buffers(
    path: Path,
    cancel_check: Callable[[], bool] | None = None,
    *,
    chunk_size: int = 262_144,
    spans: Sequence[tuple[int, int]] | None = None,
) -> Iterable[bytes]:
    """Yield complete line-aligned blocks in bottom-to-top order across `spans`."""
    file_size = path.stat().st_size
    if file_size == 0:
        return
    if spans is None:
        ranges: list[tuple[int, int]] = [(0, file_size)]
    else:
        ranges = []
        for st, en in sorted(spans):
            s = max(0, st)
            e = min(file_size, en)
            if e <= s:
                continue
            if ranges and s <= ranges[-1][1]:
                ranges[-1] = (ranges[-1][0], max(ranges[-1][1], e))
            else:
                ranges.append((s, e))
    if not ranges:
        return

    with path.open("rb") as fh:
        for span_start, span_end in reversed(ranges):
            if cancel_check is not None and cancel_check():
                return
            pos = span_end
            carry = b""
            while pos > span_start:
                if cancel_check is not None and cancel_check():
                    return
                read_start = max(span_start, pos - chunk_size)
                fh.seek(read_start)
                chunk = fh.read(pos - read_start)
                if not chunk:
                    break
                pos = read_start
                data = chunk + carry if carry else chunk
                if pos > span_start:
                    first_nl = data.find(b"\n")
                    if first_nl == -1:
                        carry = data
                        continue
                    carry = data[:first_nl]
                    buf = data[first_nl + 1 :]
                    if buf:
                        yield buf
                else:
                    if data:
                        yield data
                    carry = b""


def _iter_reverse_chunked_multi_find_lines(
    path: Path,
    needles_lower: Sequence[bytes],
    *,
    cancel_check: Callable[[], bool] | None = None,
    chunk_size: int = 262_144,
    spans: Sequence[tuple[int, int]] | None = None,
) -> Iterable[bytes]:
    """Stream lines matching any of `needles_lower` in bottom-to-top order."""
    needles = [n.lower() for n in needles_lower if n]
    if not needles:
        return
    for buf in _iter_reverse_file_line_buffers(
        path, cancel_check, chunk_size=chunk_size, spans=spans
    ):
        buf_l = buf.lower()
        if not any(n in buf_l for n in needles):
            continue
        buf_len = len(buf)
        line_hits: dict[int, int] = {}
        for needle in needles:
            pos = 0
            while pos < buf_len:
                hit = buf_l.find(needle, pos)
                if hit == -1:
                    break
                nl_prev = buf.rfind(b"\n", 0, hit)
                line_start = 0 if nl_prev == -1 else nl_prev + 1
                nl_next = buf.find(b"\n", hit)
                raw_end = buf_len if nl_next == -1 else nl_next
                pos = buf_len if nl_next == -1 else nl_next + 1
                if raw_end > line_start and buf[raw_end - 1] == 13:
                    raw_end -= 1
                line_hits[line_start] = raw_end
        for line_start in sorted(line_hits, reverse=True):
            yield buf[line_start : line_hits[line_start]]


@dataclass
class DatalogStore:
    """Lazy-cached shot-boundary index store across all site datalog files."""

    search_dir: Path
    lot: str
    _indices: dict[int, SiteDatalogIndex] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _test_time_cache: PerSiteTestTimeMatrix | None = field(
        default=None, init=False, repr=False
    )

    def index_site(self, site: int, *, exact: bool = False) -> SiteDatalogIndex:
        with self._lock:
            existing = self._indices.get(site)
            if existing is not None and (not exact or existing.exact):
                return existing
        path = locate_site_datalog(self.search_dir, self.lot, site)
        idx = SiteDatalogIndex.build(path, exact=exact)
        with self._lock:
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
                with self._lock:
                    existing = self._indices.get(site)
                if existing is None or (exact and not existing.exact):
                    built = SiteDatalogIndex.build(site_files[site], exact=exact)
                    with self._lock:
                        self._indices[site] = built
            else:
                self.index_site(site, exact=exact)
            if progress_cb is not None:
                progress_cb(i, total, site)
        with self._lock:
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
        line_kinds: list[str] = []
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
                    seen_die_end = False
                    for st, en in spans:
                        if cancelled or (cancel_check is not None and cancel_check()):
                            break
                        for hit_idx, m in enumerate(pat.finditer(mm, st, en)):
                            if cancel_check is not None and (hit_idx & 255) == 0 and cancel_check():
                                cancelled = True
                                break
                            raw = m.group(0)
                            kind_b = raw[0] if raw else 0
                            # Once this die has emitted E:, skip trailing G:/B: from sibling DUTs,
                            # while keeping shot-end F: footer lines.
                            if seen_die_end and kind_b in (71, 66):
                                continue
                            byte_count += len(raw)
                            text = raw.decode("latin-1")
                            line_kinds.append(chr(kind_b) if raw else "")
                            lines.append(text[21:] if strip_prefix else text)
                            if kind_b == 69:
                                seen_die_end = True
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
            line_kinds=line_kinds,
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
        """Scan site datalog files once per site in 256 KB chunks for keyword values."""
        if not query.keyword:
            return {}
        try:
            kw_bytes = query.keyword.encode("latin-1")
        except UnicodeEncodeError:
            return {}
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
                line_iter = (
                    _iter_chunked_dual_find_lines(
                        site_path,
                        kw_bytes,
                        kw_bytes,
                        case_sensitive_b=True,
                        extra_line_prefix=b"E:",
                        cancel_check=cancel_check,
                    )
                    if include_shot_headers
                    else _iter_chunked_matching_lines(site_path, kw_bytes, None, cancel_check)
                )
                ended_dies: set[tuple[int, int, int, int]] = set()
                for _offset, raw in line_iter:
                    if remaining <= 0 or (cancel_check is not None and cancel_check()):
                        break
                    hdr = _parse_datalog_line_header(raw)
                    if hdr is None:
                        continue
                    kind, td = hdr
                    pending = td_pending.get(td)
                    if not pending:
                        continue
                    if kind in (84, 69):
                        try:
                            key = (int(raw[2:6]), int(raw[7:11]), int(raw[12:16]), td)
                        except ValueError:
                            continue
                        if key in pending and (not include_shot_headers or kw_bytes in raw):
                            text = raw.decode("latin-1")
                            val = extract_keyword_value(
                                (text[21:] if strip_prefix else text,), query
                            )
                            if val is not None:
                                d = die_map[key]
                                results[(d.x, d.y)] = val
                                pending.remove(key)
                                remaining -= 1
                        if include_shot_headers and kind == 69:
                            ended_dies.add(key)
                    elif include_shot_headers and raw[2:16] == b"----:----,----":
                        if kw_bytes not in raw:
                            continue
                        text = raw.decode("latin-1")
                        val = extract_keyword_value((text[21:] if strip_prefix else text,), query)
                        if val is not None:
                            targets = (
                                pending
                                if kind == 70
                                else [k for k in pending if k not in ended_dies]
                            )
                            for key in list(targets):
                                d = die_map[key]
                                results[(d.x, d.y)] = val
                                pending.remove(key)
                                remaining -= 1

            processed += len(site_dies)
            if progress_cb is not None:
                progress_cb(processed, total)

        return results

    def scan_keyword_lines_wafer(
        self,
        dies: Iterable[Die],
        keyword: str,
        *,
        case_sensitive: bool = False,
        wildcard: bool = False,
        include_shot_headers: bool = False,
        context_filter: KeywordContextFilter | None = None,
        max_matches: int = 200_000,
        cancel_check: Callable[[], bool] | None = None,
        progress_cb: Callable[[int, int, int], None] | None = None,
    ) -> WaferKeywordScanResult:
        """Scan all site datalog files in parallel and return every matching line per die."""
        t0 = time.perf_counter()
        kw = keyword.strip()
        target_dies = [d for d in dies if d.site > 0]
        total_dies = len(target_dies)
        if not kw or total_dies == 0:
            return WaferKeywordScanResult(
                keyword=kw,
                matches=[],
                total_dies=total_dies,
                matched_die_count=0,
                elapsed_sec=time.perf_counter() - t0,
            )

        use_wildcard = wildcard and ("*" in kw or "?" in kw)
        kw_re: re.Pattern[bytes] | None = None
        kw_bytes = b""
        kw_lower = b""
        if use_wildcard:
            try:
                _, kw_re = compile_wildcard_bytes(kw, case_sensitive=case_sensitive)
                anchor_bytes = _extract_wildcard_anchor(kw)
            except (UnicodeEncodeError, ValueError):
                return WaferKeywordScanResult(
                    keyword=kw,
                    matches=[],
                    total_dies=total_dies,
                    matched_die_count=0,
                    elapsed_sec=time.perf_counter() - t0,
                )
        else:
            try:
                kw_bytes = kw.encode("latin-1")
            except UnicodeEncodeError:
                return WaferKeywordScanResult(
                    keyword=kw,
                    matches=[],
                    total_dies=total_dies,
                    matched_die_count=0,
                    elapsed_sec=time.perf_counter() - t0,
                )
            if not kw_bytes:
                return WaferKeywordScanResult(
                    keyword=kw,
                    matches=[],
                    total_dies=total_dies,
                    matched_die_count=0,
                    elapsed_sec=time.perf_counter() - t0,
                )
            anchor_bytes = kw_bytes
            kw_lower = kw_bytes.lower()
        ctx = context_filter or KeywordContextFilter()
        ctx_active = ctx.is_active
        prev_q, cur_q, next_q = ctx.normalized()

        by_site: dict[int, list[Die]] = {}
        for d in target_dies:
            by_site.setdefault(d.site, []).append(d)

        total_sites = len(by_site)
        lock = threading.Lock()
        sites_done = 0
        total_found = 0
        truncated = False
        cancelled = False

        if progress_cb is not None:
            progress_cb(0, total_sites, 0)

        def _scan_site(site: int, site_dies: list[Die]) -> tuple[int, list[KeywordLineMatch]]:
            nonlocal sites_done, total_found, truncated, cancelled
            site_matches: list[KeywordLineMatch] = []
            if (cancel_check is not None and cancel_check()) or truncated:
                with lock:
                    sites_done += 1
                    if cancel_check is not None and cancel_check():
                        cancelled = True
                    if progress_cb is not None:
                        progress_cb(sites_done, total_sites, min(total_found, max_matches))
                return site, site_matches

            try:
                site_path = locate_site_datalog(self.search_dir, self.lot, site)
            except FileNotFoundError:
                with lock:
                    sites_done += 1
                    if progress_cb is not None:
                        progress_cb(sites_done, total_sites, min(total_found, max_matches))
                return site, site_matches

            die_map: dict[tuple[int, int, int, int], Die] = {}
            td_dies: dict[int, list[Die]] = {}
            for d in site_dies:
                td = d.shot + 1
                die_map[(d.sysdut, d.x, d.y, td)] = d
                td_dies.setdefault(td, []).append(d)
            for td_list in td_dies.values():
                td_list.sort(key=lambda item: (item.y, item.x))
            td_set = set(td_dies.keys())

            spans: list[tuple[int, int]] | None = None
            size = site_path.stat().st_size
            if size > 0:
                idx = self.index_site(site)
                if (
                    idx.td_spans
                    and len(td_set) < len(idx.td_spans)
                    and all(t in idx.td_spans for t in td_set)
                ):
                    spans = [sp for t in td_set for sp in idx.td_spans[t]]

            shot_headers: dict[int, list[str]] = {}
            die_headers: dict[tuple[int, int, int, int], list[str]] = {}
            ended_dies: set[tuple[int, int, int, int]] = set()
            occ_counts: dict[tuple[int, int, str, str], int] = {}
            candidates: list[tuple[Die, tuple[int, int, int, int], str, str, int, int, int]] = []
            candidate_cap = max(max_matches * 5, 500_000) if next_q else max_matches

            if size > 0:
                for line_start, raw in _iter_chunked_dual_find_lines(
                    site_path,
                    b"####",
                    anchor_bytes,
                    case_sensitive_b=case_sensitive,
                    extra_line_prefix=b"E:",
                    cancel_check=lambda: (
                        truncated or (cancel_check is not None and cancel_check())
                    ),
                    spans=spans,
                ):
                    hdr = _parse_datalog_line_header(raw)
                    if hdr is None:
                        continue
                    kind_b, td = hdr
                    if td not in td_dies:
                        continue
                    body_bytes = raw[21:]

                    if _TEST_HEADER_BYTES_RE.search(body_bytes):
                        hdr_clean = extract_clean_header(body_bytes.decode("latin-1"))
                        if hdr_clean != "(No Header)":
                            if kind_b in (71, 66, 70) and raw[2:16] == b"----:----,----":
                                sh = shot_headers.setdefault(td, [])
                                if not sh or sh[-1] != hdr_clean:
                                    sh.append(hdr_clean)
                                for dk, dh in die_headers.items():
                                    if (
                                        dk[3] == td
                                        and (kind_b == 70 or dk not in ended_dies)
                                        and (not dh or dh[-1] != hdr_clean)
                                    ):
                                        dh.append(hdr_clean)
                            elif kind_b in (84, 69):
                                try:
                                    hkey = (int(raw[2:6]), int(raw[7:11]), int(raw[12:16]), td)
                                except ValueError:
                                    hkey = None
                                if hkey is not None and hkey in die_map:
                                    dh = die_headers.setdefault(
                                        hkey, list(shot_headers.get(td, ()))
                                    )
                                    if not dh or dh[-1] != hdr_clean:
                                        dh.append(hdr_clean)

                    if kw_re is not None:
                        kw_hit = kw_re.search(body_bytes) is not None
                    else:
                        kw_hit = (
                            (kw_bytes in body_bytes)
                            if case_sensitive
                            else (kw_lower in body_bytes.lower())
                        )

                    if kw_hit:
                        kind_ch = chr(kind_b)
                        hit_pairs: list[tuple[Die, tuple[int, int, int, int]]] = []
                        if kind_b in (84, 69):
                            try:
                                key = (int(raw[2:6]), int(raw[7:11]), int(raw[12:16]), td)
                            except ValueError:
                                key = None
                            die = die_map.get(key) if key is not None else None
                            if die is not None and key is not None:
                                hit_pairs.append((die, key))
                        elif include_shot_headers and raw[2:16] == b"----:----,----":
                            for die in td_dies[td]:
                                dkey = (die.sysdut, die.x, die.y, td)
                                if kind_b != 70 and dkey in ended_dies:
                                    continue
                                hit_pairs.append((die, dkey))

                        if hit_pairs:
                            body_text = body_bytes.decode("latin-1")
                            for die, dkey in hit_pairs:
                                # Always increment occ_index before context pruning so jump-to-line lands accurately.
                                occ_key = (die.x, die.y, kind_ch, body_text)
                                occ = occ_counts.get(occ_key, 0)
                                occ_counts[occ_key] = occ + 1

                                timeline = (
                                    die_headers[dkey]
                                    if dkey in die_headers
                                    else shot_headers.get(td, ())
                                )
                                sec_idx = len(timeline) - 1

                                if ctx_active:
                                    if cur_q and (sec_idx < 0 or cur_q not in timeline[sec_idx].lower()):
                                        continue
                                    if ctx.mode == "adjacent":
                                        if prev_q and (
                                            sec_idx < 1 or prev_q not in timeline[sec_idx - 1].lower()
                                        ):
                                            continue
                                    elif prev_q:
                                        found_prev = False
                                        for j in range(sec_idx - 1, -1, -1):
                                            hj = timeline[j].lower()
                                            if prev_q in hj:
                                                found_prev = True
                                                break
                                            if next_q and next_q in hj:
                                                break
                                        if not found_prev:
                                            continue

                                candidates.append(
                                    (die, dkey, kind_ch, body_text, occ, line_start, sec_idx)
                                )
                                if len(candidates) > candidate_cap:
                                    truncated = True
                                    break

                    if kind_b == 69:
                        try:
                            ekey = (int(raw[2:6]), int(raw[7:11]), int(raw[12:16]), td)
                        except ValueError:
                            ekey = None
                        if ekey is not None and ekey in die_map:
                            die_headers.setdefault(ekey, list(shot_headers.get(td, ())))
                            ended_dies.add(ekey)

                    if truncated:
                        break
                if cancel_check is not None and cancel_check():
                    cancelled = True

            for die, dkey, kind_ch, body_text, occ, line_start, sec_idx in candidates:
                td = dkey[3]
                timeline = (
                    die_headers[dkey]
                    if dkey in die_headers
                    else shot_headers.get(td, ())
                )
                if ctx_active and not matches_header_context(timeline, sec_idx, ctx):
                    continue
                cur_hdr = timeline[sec_idx] if 0 <= sec_idx < len(timeline) else ""
                prev_hdr = timeline[sec_idx - 1] if sec_idx >= 1 else ""
                next_hdr = timeline[sec_idx + 1] if 0 <= sec_idx + 1 < len(timeline) else ""
                site_matches.append(
                    KeywordLineMatch(
                        die=die,
                        kind=kind_ch,
                        line_text=body_text,
                        occ_index=occ,
                        file_offset=line_start,
                        prev_header=prev_hdr,
                        test_header=cur_hdr,
                        next_header=next_hdr,
                    )
                )
                if len(site_matches) > max_matches:
                    truncated = True
                    break

            with lock:
                sites_done += 1
                total_found += len(site_matches)
                if total_found > max_matches:
                    truncated = True
                if progress_cb is not None:
                    progress_cb(sites_done, total_sites, min(total_found, max_matches))
            return site, site_matches

        per_site_results: dict[int, list[KeywordLineMatch]] = {}
        workers = min(2, max(1, total_sites))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for site, s_matches in pool.map(
                lambda pair: _scan_site(pair[0], pair[1]),
                sorted(by_site.items()),
            ):
                per_site_results[site] = s_matches

        all_matches: list[KeywordLineMatch] = []
        for site in sorted(per_site_results):
            all_matches.extend(per_site_results[site])
        if len(all_matches) > max_matches:
            all_matches = all_matches[:max_matches]
            truncated = True

        matched_coords = {(m.die.x, m.die.y) for m in all_matches}
        return WaferKeywordScanResult(
            keyword=kw,
            matches=all_matches,
            total_dies=total_dies,
            matched_die_count=len(matched_coords),
            elapsed_sec=time.perf_counter() - t0,
            truncated=truncated,
            cancelled=cancelled,
        )

    def extract_die_and_locate_line(
        self,
        site: int,
        sysdut: int,
        x: int,
        y: int,
        shot: int,
        *,
        target_text: str,
        target_kind: str | None = None,
        occ_index: int = 0,
        find_last: bool = False,
        cancel_check: Callable[[], bool] | None = None,
    ) -> tuple[DatalogExtractResult, int | None]:
        """Extract single-die datalog and return 1-based line number matching target line."""
        res = self.extract_die(
            site,
            sysdut,
            x,
            y,
            shot,
            include_shot_headers=True,
            strip_prefix=True,
            cancel_check=cancel_check,
        )
        located = locate_matching_line(
            res.lines,
            res.line_kinds,
            target_text,
            target_kind=target_kind,
            occ_index=occ_index,
            find_last=find_last,
        )
        return res, located

    def scan_efa_wafer(
        self,
        dies: Iterable[Die],
        keyword: str = "FAIL *",
        *,
        case_sensitive: bool = False,
        max_matches: int = 200_000,
        cancel_check: Callable[[], bool] | None = None,
        progress_cb: Callable[[int, int, int], None] | None = None,
    ) -> WaferEfaScanResult:
        """Scan dies for wildcard keyword lines and pair each hit with its nearest upward #### header."""
        t0 = time.perf_counter()
        kw_display = keyword.strip()
        target_dies = [d for d in dies if d.site > 0]
        total_dies = len(target_dies)
        if not kw_display or total_dies == 0:
            return WaferEfaScanResult(
                keyword=kw_display,
                matches=[],
                total_dies=total_dies,
                matched_die_count=0,
                elapsed_sec=time.perf_counter() - t0,
            )

        try:
            _core_pat, kw_re = compile_wildcard_bytes(kw_display, case_sensitive=case_sensitive)
            anchor = _extract_wildcard_anchor(kw_display)
        except (UnicodeEncodeError, ValueError):
            return WaferEfaScanResult(
                keyword=kw_display,
                matches=[],
                total_dies=total_dies,
                matched_die_count=0,
                elapsed_sec=time.perf_counter() - t0,
            )

        by_site: dict[int, list[Die]] = {}
        for d in target_dies:
            by_site.setdefault(d.site, []).append(d)

        total_sites = len(by_site)
        lock = threading.Lock()
        sites_done = 0
        total_found = 0
        truncated = False
        cancelled = False

        if progress_cb is not None:
            progress_cb(0, total_sites, 0)

        def _scan_site(site: int, site_dies: list[Die]) -> tuple[int, list[EfaLineMatch]]:
            nonlocal sites_done, total_found, truncated, cancelled
            site_matches: list[EfaLineMatch] = []
            if (cancel_check is not None and cancel_check()) or truncated:
                with lock:
                    sites_done += 1
                    if cancel_check is not None and cancel_check():
                        cancelled = True
                    if progress_cb is not None:
                        progress_cb(sites_done, total_sites, min(total_found, max_matches))
                return site, site_matches

            try:
                site_path = locate_site_datalog(self.search_dir, self.lot, site)
            except FileNotFoundError:
                with lock:
                    sites_done += 1
                    if progress_cb is not None:
                        progress_cb(sites_done, total_sites, min(total_found, max_matches))
                return site, site_matches

            die_map: dict[tuple[int, int, int, int], Die] = {}
            td_set: set[int] = set()
            for d in site_dies:
                td = d.shot + 1
                die_map[(d.sysdut, d.x, d.y, td)] = d
                td_set.add(td)

            # Use shot-span subset optimization when all target shots are indexed and strict subset
            spans: list[tuple[int, int]] | None = None
            size = site_path.stat().st_size
            if size > 0:
                idx = self.index_site(site)
                if idx.td_spans and len(td_set) < len(idx.td_spans) and all(t in idx.td_spans for t in td_set):
                    spans = [sp for t in td_set for sp in idx.td_spans[t]]

            last_shot_header: dict[int, str] = {}
            last_die_header: dict[tuple[int, int, int, int], str] = {}
            occ_counts: dict[tuple[int, int, str, str], int] = {}

            if size > 0:
                for line_start, raw in _iter_chunked_dual_find_lines(
                    site_path,
                    b"####",
                    anchor,
                    case_sensitive_b=case_sensitive,
                    cancel_check=lambda: (
                        truncated or (cancel_check is not None and cancel_check())
                    ),
                    spans=spans,
                ):
                    hdr = _parse_datalog_line_header(raw)
                    if hdr is None:
                        continue
                    kind_b, td = hdr
                    if td not in td_set:
                        continue
                    body_bytes = raw[21:]

                    if _EFA_HEADER_RE.search(body_bytes):
                        hdr_text = body_bytes.decode("latin-1").strip()
                        if kind_b in (71, 66, 70) and raw[2:16] == b"----:----,----":
                            last_shot_header[td] = hdr_text
                            stale = [k for k in last_die_header if k[3] == td]
                            for k in stale:
                                del last_die_header[k]
                        elif kind_b in (84, 69):
                            try:
                                hkey = (int(raw[2:6]), int(raw[7:11]), int(raw[12:16]), td)
                            except ValueError:
                                hkey = None
                            if hkey is not None and hkey in die_map:
                                last_die_header[hkey] = hdr_text

                    if kind_b in (84, 69) and kw_re.search(body_bytes) is not None:
                        try:
                            key = (int(raw[2:6]), int(raw[7:11]), int(raw[12:16]), td)
                        except ValueError:
                            continue
                        die = die_map.get(key)
                        if die is None:
                            continue
                        body_text = body_bytes.decode("latin-1")
                        header_str = last_die_header.get(key) or last_shot_header.get(td, "")
                        kind_ch = chr(kind_b)
                        occ_key = (die.x, die.y, kind_ch, body_text)
                        occ = occ_counts.get(occ_key, 0)
                        occ_counts[occ_key] = occ + 1
                        site_matches.append(
                            EfaLineMatch(
                                die=die,
                                kind=kind_ch,
                                test_header=header_str,
                                line_text=body_text,
                                occ_index=occ,
                                file_offset=line_start,
                            )
                        )
                        if len(site_matches) > max_matches:
                            truncated = True
                            break
                if cancel_check is not None and cancel_check():
                    cancelled = True

            with lock:
                sites_done += 1
                total_found += len(site_matches)
                if total_found > max_matches:
                    truncated = True
                if progress_cb is not None:
                    progress_cb(sites_done, total_sites, min(total_found, max_matches))
            return site, site_matches

        per_site_results: dict[int, list[EfaLineMatch]] = {}
        workers = min(2, max(1, total_sites))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for site, s_matches in pool.map(
                lambda pair: _scan_site(pair[0], pair[1]),
                sorted(by_site.items()),
            ):
                per_site_results[site] = s_matches

        all_matches: list[EfaLineMatch] = []
        for site in sorted(per_site_results):
            all_matches.extend(per_site_results[site])
        all_matches.sort(key=lambda m: (m.die.site, m.die.x, m.die.y, m.file_offset))
        if len(all_matches) > max_matches:
            all_matches = all_matches[:max_matches]
            truncated = True

        matched_coords = {(m.die.x, m.die.y) for m in all_matches}
        return WaferEfaScanResult(
            keyword=kw_display,
            matches=all_matches,
            total_dies=total_dies,
            matched_die_count=len(matched_coords),
            elapsed_sec=time.perf_counter() - t0,
            truncated=truncated,
            cancelled=cancelled,
        )

    def scan_param_wafer(
        self,
        dies: Sequence[Die],
        spec: ParamExtractionSpec,
        *,
        cancel_check: Callable[[], bool] | None = None,
        progress_cb: Callable[[int, int, int], None] | None = None,
    ) -> WaferParamScanResult:
        """Scan site datalogs to extract one numeric value per die per `spec`."""
        t0 = time.perf_counter()
        filtered: list[Die] = []
        for d in dies:
            if d.site <= 0:
                continue
            if spec.die_scope == "pass_only" and d.testresult != 1:
                continue
            if spec.die_scope == "fail_only" and d.testresult == 1:
                continue
            if spec.sites is not None and d.site not in spec.sites:
                continue
            if spec.bins is not None and (d.bin is None or d.bin not in spec.bins):
                continue
            filtered.append(d)

        total_dies = len(filtered)
        if total_dies == 0:
            return WaferParamScanResult(
                spec=spec,
                values=[],
                total_dies=0,
                stats=None,
                elapsed_sec=time.perf_counter() - t0,
            )

        sig_re = compile_line_signature_regex(spec.line_signature)
        anchor = extract_fast_anchor_bytes(spec)
        hdr_filter = spec.header_filter.strip().lower()

        by_site: dict[int, list[Die]] = {}
        for d in filtered:
            by_site.setdefault(d.site, []).append(d)

        total_sites = len(by_site)
        lock = threading.Lock()
        sites_done = 0
        dies_matched_total = 0
        cancelled = False

        if progress_cb is not None:
            progress_cb(0, total_sites, 0)

        def _scan_site(site: int, site_dies: list[Die]) -> dict[tuple[int, int, int, int], list[tuple[float, str]]]:
            nonlocal sites_done, dies_matched_total, cancelled
            per_die_raw: dict[tuple[int, int, int, int], list[tuple[float, str]]] = {}
            if cancel_check is not None and cancel_check():
                with lock:
                    sites_done += 1
                    cancelled = True
                    if progress_cb is not None:
                        progress_cb(sites_done, total_sites, dies_matched_total)
                return per_die_raw

            try:
                site_path = locate_site_datalog(self.search_dir, self.lot, site)
            except FileNotFoundError:
                with lock:
                    sites_done += 1
                    if progress_cb is not None:
                        progress_cb(sites_done, total_sites, dies_matched_total)
                return per_die_raw

            die_map: dict[tuple[int, int, int, int], Die] = {}
            td_set: set[int] = set()
            for d in site_dies:
                td = d.shot + 1
                die_map[(d.sysdut, d.x, d.y, td)] = d
                td_set.add(td)

            spans: list[tuple[int, int]] | None = None
            size = site_path.stat().st_size
            if size > 0:
                idx = self.index_site(site)
                if idx.td_spans and len(td_set) < len(idx.td_spans) and all(t in idx.td_spans for t in td_set):
                    spans = [sp for t in td_set for sp in idx.td_spans[t]]

            last_shot_hdr: dict[int, str] = {}
            last_die_hdr: dict[tuple[int, int, int, int], str] = {}
            if size > 0:
                for _off, raw in _iter_chunked_dual_find_lines(
                    site_path,
                    b"####",
                    anchor,
                    case_sensitive_b=False,
                    cancel_check=cancel_check,
                    spans=spans,
                ):
                    hdr = _parse_datalog_line_header(raw)
                    if hdr is None:
                        continue
                    kind_b, td = hdr
                    if td not in td_set:
                        continue
                    body_bytes = raw[21:]

                    if hdr_filter and _EFA_HEADER_RE.search(body_bytes):
                        clean_hdr = extract_clean_header(body_bytes.decode("latin-1")).lower()
                        if kind_b in (71, 66, 70) and raw[2:16] == b"----:----,----":
                            last_shot_hdr[td] = clean_hdr
                            stale = [k for k in last_die_hdr if k[3] == td]
                            for k in stale:
                                del last_die_hdr[k]
                        elif kind_b in (84, 69):
                            try:
                                hkey = (int(raw[2:6]), int(raw[7:11]), int(raw[12:16]), td)
                            except ValueError:
                                hkey = None
                            if hkey is not None and hkey in die_map:
                                last_die_hdr[hkey] = clean_hdr
                        continue

                    if kind_b not in (84, 69):
                        continue
                    try:
                        key = (int(raw[2:6]), int(raw[7:11]), int(raw[12:16]), td)
                    except ValueError:
                        continue
                    if key not in die_map:
                        continue
                    if spec.aggregation == "first" and key in per_die_raw:
                        continue

                    if hdr_filter:
                        cur_hdr = last_die_hdr.get(key) or last_shot_hdr.get(td, "")
                        if cur_hdr != hdr_filter:
                            continue

                    if sig_re.search(body_bytes) is None:
                        continue
                    line_txt = body_bytes.decode("latin-1")
                    val = extract_value_from_line(line_txt, spec)
                    if val is None:
                        continue
                    per_die_raw.setdefault(key, []).append((val, line_txt))

                if cancel_check is not None and cancel_check():
                    cancelled = True

            with lock:
                sites_done += 1
                dies_matched_total += len(per_die_raw)
                if progress_cb is not None:
                    progress_cb(sites_done, total_sites, dies_matched_total)
            return per_die_raw

        collected: dict[tuple[int, int, int, int], list[tuple[float, str]]] = {}
        workers = min(2, max(1, total_sites))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for site_res in pool.map(
                lambda pair: _scan_site(pair[0], pair[1]),
                sorted(by_site.items()),
            ):
                collected.update(site_res)

        out_vals: list[DieParamValue] = []
        for d in filtered:
            key = (d.sysdut, d.x, d.y, d.shot + 1)
            hits = collected.get(key)
            if not hits:
                continue
            nums = [v for v, _ln in hits]
            if spec.aggregation == "first":
                agg_val = nums[0]
                sample = hits[0][1]
            elif spec.aggregation == "min":
                idx_m = min(range(len(nums)), key=nums.__getitem__)
                agg_val = nums[idx_m]
                sample = hits[idx_m][1]
            elif spec.aggregation == "avg":
                agg_val = sum(nums) / len(nums)
                sample = hits[0][1]
            else:
                idx_m = max(range(len(nums)), key=nums.__getitem__)
                agg_val = nums[idx_m]
                sample = hits[idx_m][1]
            out_vals.append(
                DieParamValue(
                    die=d,
                    value=agg_val,
                    raw_count=len(nums),
                    sample_line=sample,
                )
            )

        stats = compute_param_stats([v.value for v in out_vals], total_dies)
        return WaferParamScanResult(
            spec=spec,
            values=out_vals,
            total_dies=total_dies,
            stats=stats,
            elapsed_sec=time.perf_counter() - t0,
            cancelled=cancelled,
        )

    def scan_total_test_time_wafer(
        self,
        sites: Sequence[int],
        *,
        progress_cb: Callable[[int, int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> PerSiteTestTimeMatrix:
        """Scan Site x Shot `Total Test Time` (with `Current DUT Test Time` fallback)."""
        req_sites = sorted({int(s) for s in sites})
        with self._lock:
            cached = self._test_time_cache
        if cached is not None and (not req_sites or set(req_sites).issubset(set(cached.sites))):
            return cached

        discovered = discover_all_site_datalogs(self.search_dir, self.lot)
        if not req_sites:
            req_sites = sorted(discovered.keys())
        total_sites = len(req_sites)
        if total_sites == 0:
            return build_test_time_matrix([], {})

        prog_lock = threading.Lock()
        done_count = 0
        cancelled = False

        def _scan_one_site(site: int) -> tuple[int, dict[int, float], bool]:
            nonlocal done_count, cancelled
            if cancel_check is not None and cancel_check():
                cancelled = True
                return site, {}, False

            try:
                if site in discovered:
                    with self._lock:
                        idx = self._indices.get(site)
                    if idx is None:
                        idx = SiteDatalogIndex.build(discovered[site], exact=False)
                        with self._lock:
                            self._indices[site] = idx
                else:
                    idx = self.index_site(site, exact=False)
            except (FileNotFoundError, OSError):
                with prog_lock:
                    done_count += 1
                    if progress_cb is not None:
                        progress_cb(done_count, total_sites)
                return site, {}, False

            primary_hits: dict[int, float] = {}
            fallback_hits: dict[int, float] = {}
            try:
                with idx.path.open("rb") as fh:
                    for td, spans in idx.td_spans.items():
                        if cancel_check is not None and cancel_check():
                            cancelled = True
                            break
                        found_td = False
                        for s, e in spans:
                            tail_start = max(s, e - 65_536)
                            fh.seek(tail_start)
                            data = fh.read(e - tail_start)
                            for m in _TOTAL_TEST_TIME_RE.finditer(data):
                                primary_hits[int(m.group(1))] = float(m.group(2))
                                found_td = True
                            if found_td:
                                break
                            # Full-span chunk scan only if shot didn't have Total Test Time in tail 64 KB
                            if (e - s) > 65_536:
                                for _off, line_b in _iter_chunked_matching_lines(
                                    idx.path,
                                    b"Total Test Time",
                                    case_sensitive=False,
                                    cancel_check=cancel_check,
                                    spans=[(s, e)],
                                ):
                                    m = _TOTAL_TEST_TIME_RE.match(line_b.strip())
                                    if m:
                                        primary_hits[int(m.group(1))] = float(m.group(2))
                                        found_td = True
                                if found_td:
                                    break
                            for m in _DUT_TEST_TIME_RE.finditer(data):
                                m_td = int(m.group(1))
                                val = float(m.group(2))
                                prev = fallback_hits.get(m_td)
                                if prev is None or val > prev:
                                    fallback_hits[m_td] = val
            except OSError:
                pass

            used_primary = bool(primary_hits)
            merged = dict(fallback_hits)
            merged.update(primary_hits)

            with prog_lock:
                done_count += 1
                if progress_cb is not None:
                    progress_cb(done_count, total_sites)
            return site, merged, used_primary

        per_site_map: dict[int, dict[int, float]] = {}
        any_primary = False
        workers = min(4, max(1, total_sites))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for site, s_map, used_p in pool.map(_scan_one_site, req_sites):
                if s_map:
                    per_site_map[site] = s_map
                if used_p:
                    any_primary = True

        source = "Total Test Time" if (any_primary or not per_site_map) else "Current DUT Test Time"
        matrix = build_test_time_matrix(
            req_sites,
            per_site_map,
            unit="s",
            source=source,
        )
        if not cancelled and matrix.times:
            with self._lock:
                self._test_time_cache = matrix
        return matrix

    def scan_repair_info_wafer(
        self,
        dies: Iterable[Die],
        *,
        cancel_check: Callable[[], bool] | None = None,
        progress_cb: Callable[[int, int, int], None] | None = None,
    ) -> WaferRepairScanResult:
        """Scan site datalogs bottom-to-top to collect per-die RBLK & ReadBack_CAM repair info."""
        t0 = time.perf_counter()
        target_dies = [d for d in dies if d.site > 0]
        total_dies = len(target_dies)
        if total_dies == 0:
            return WaferRepairScanResult(
                dies=[],
                total_dies=0,
                repaired_die_count=0,
                rblk_die_count=0,
                mismatch_die_count=0,
                elapsed_sec=time.perf_counter() - t0,
            )

        by_site: dict[int, list[Die]] = {}
        for d in target_dies:
            by_site.setdefault(d.site, []).append(d)

        total_sites = len(by_site)
        lock = threading.Lock()
        sites_done = 0
        repaired_found = 0
        cancelled = False

        if progress_cb is not None:
            progress_cb(0, total_sites, 0)

        needles = (
            b"####",
            b"<<< test time",
            b"rblk_cam_used_no",
            b"ra=",
            b"ra_block",
            b"cam_no",
        )

        def _scan_site(site: int, site_dies: list[Die]) -> dict[tuple[int, int, int, int], DieRepairInfo]:
            nonlocal sites_done, repaired_found, cancelled
            site_out: dict[tuple[int, int, int, int], DieRepairInfo] = {}
            if cancel_check is not None and cancel_check():
                with lock:
                    sites_done += 1
                    cancelled = True
                    if progress_cb is not None:
                        progress_cb(sites_done, total_sites, repaired_found)
                return site_out

            try:
                site_path = locate_site_datalog(self.search_dir, self.lot, site)
            except FileNotFoundError:
                for d in site_dies:
                    dkey = (d.sysdut, d.x, d.y, d.shot + 1)
                    site_out[dkey] = DieRepairInfo(die=d)
                with lock:
                    sites_done += 1
                    if progress_cb is not None:
                        progress_cb(sites_done, total_sites, repaired_found)
                return site_out

            td_dies: dict[int, dict[tuple[int, int, int, int], Die]] = {}
            for d in site_dies:
                td = d.shot + 1
                td_dies.setdefault(td, {})[(d.sysdut, d.x, d.y, td)] = d

            size = site_path.stat().st_size
            idx = self.index_site(site) if size > 0 else None
            if idx is not None and any(t not in idx.td_spans for t in td_dies) and not idx.exact:
                idx = self.index_site(site, exact=True)

            site_repaired_count = 0
            for td in sorted(td_dies):
                if cancel_check is not None and cancel_check():
                    cancelled = True
                    break
                shot_die_map = td_dies[td]
                shot_die_keys = list(shot_die_map.keys())
                spans = idx.td_spans.get(td) if idx is not None else None

                rblk_used: dict[tuple[int, int, int, int], str] = {}
                locked_rb: set[tuple[int, int, int, int]] = set()
                locked_rblk: set[tuple[int, int, int, int]] = set()
                shot_rb_locked = False
                shot_rblk_locked = False

                cur_ra: dict[tuple[int, int, int, int], list[tuple[int, str, str, str, bool]]] = {}
                cur_cam_no: dict[tuple[int, int, int, int], list[tuple[str, str, bool]]] = {}
                cur_rblk: dict[tuple[int, int, int, int], list[RblkRepairEntry]] = {}
                pending_test_no: str | None = None

                final_ra: dict[tuple[int, int, int, int], list[tuple[int, str, str, str, bool]]] = {}
                final_cam_no: dict[tuple[int, int, int, int], list[tuple[str, str, bool]]] = {}
                final_rb_hdr: dict[tuple[int, int, int, int], str] = {}
                final_rblk: dict[tuple[int, int, int, int], list[RblkRepairEntry]] = {}
                final_rblk_hdr: dict[tuple[int, int, int, int], str] = {}

                if size > 0 and (spans is None or spans):
                    for raw in _iter_reverse_chunked_multi_find_lines(
                        site_path,
                        needles,
                        cancel_check=cancel_check,
                        spans=spans,
                    ):
                        hdr = _parse_datalog_line_header(raw)
                        if hdr is None:
                            continue
                        kind_b, raw_td = hdr
                        if raw_td != td:
                            continue
                        body_bytes = raw[21:]
                        body_l = body_bytes.lower()

                        if b"rblk_cam_used_no" in body_l and kind_b in (84, 69):
                            try:
                                dkey = (int(raw[2:6]), int(raw[7:11]), int(raw[12:16]), td)
                            except ValueError:
                                dkey = None
                            if dkey is not None and dkey in shot_die_map and dkey not in rblk_used:
                                val = parse_rblk_cam_used_no(body_bytes.decode("latin-1"))
                                if val is not None:
                                    rblk_used[dkey] = val

                        if b"<<< test time" in body_l:
                            cur_ra.clear()
                            cur_cam_no.clear()
                            cur_rblk.clear()
                            pending_test_no = None
                            if (
                                shot_rb_locked
                                and shot_rblk_locked
                                and len(rblk_used) == len(shot_die_keys)
                            ):
                                break
                            continue

                        if b"####" in body_bytes and _TEST_HEADER_BYTES_RE.search(body_bytes):
                            raw_hdr = body_bytes.decode("latin-1").strip()
                            clean_hdr = extract_clean_header(raw_hdr)
                            clean_l = clean_hdr.lower()
                            is_shot_hdr = (
                                kind_b in (71, 66, 70) and raw[2:16] == b"----:----,----"
                            )
                            if is_shot_hdr:
                                affected = shot_die_keys
                            elif kind_b in (84, 69):
                                try:
                                    hk = (int(raw[2:6]), int(raw[7:11]), int(raw[12:16]), td)
                                except ValueError:
                                    hk = None
                                affected = [hk] if (hk is not None and hk in shot_die_map) else []
                            else:
                                affected = []

                            if "readback_cam" in clean_l:
                                for k in affected:
                                    if k not in locked_rb:
                                        locked_rb.add(k)
                                        final_ra[k] = list(reversed(cur_ra.get(k, ())))
                                        final_cam_no[k] = list(reversed(cur_cam_no.get(k, ())))
                                        final_rb_hdr[k] = raw_hdr
                                if is_shot_hdr:
                                    shot_rb_locked = True
                                    cur_ra.clear()
                                    cur_cam_no.clear()
                                    pending_test_no = None
                                else:
                                    for k in affected:
                                        cur_ra.pop(k, None)
                                        cur_cam_no.pop(k, None)
                                    if len(locked_rb) == len(shot_die_keys):
                                        shot_rb_locked = True
                            elif "rblk_repair_analysis" in clean_l:
                                for k in affected:
                                    if k not in locked_rblk:
                                        locked_rblk.add(k)
                                        final_rblk[k] = list(reversed(cur_rblk.get(k, ())))
                                        final_rblk_hdr[k] = raw_hdr
                                if is_shot_hdr:
                                    shot_rblk_locked = True
                                    cur_rblk.clear()
                                    pending_test_no = None
                                else:
                                    for k in affected:
                                        cur_rblk.pop(k, None)
                                    if len(locked_rblk) == len(shot_die_keys):
                                        shot_rblk_locked = True
                            else:
                                hdr_tno = extract_header_test_no(clean_hdr)
                                if hdr_tno is not None and (cur_ra or cur_cam_no or cur_rblk):
                                    if pending_test_no is None:
                                        pending_test_no = hdr_tno
                                    elif pending_test_no != hdr_tno:
                                        cur_ra.clear()
                                        cur_cam_no.clear()
                                        cur_rblk.clear()
                                        pending_test_no = None
                                else:
                                    cur_ra.clear()
                                    cur_cam_no.clear()
                                    cur_rblk.clear()
                                    pending_test_no = None
                            if (
                                shot_rb_locked
                                and shot_rblk_locked
                                and len(rblk_used) == len(shot_die_keys)
                            ):
                                break
                            continue

                        if kind_b in (84, 69):
                            try:
                                key = (int(raw[2:6]), int(raw[7:11]), int(raw[12:16]), td)
                            except ValueError:
                                continue
                            if key not in shot_die_map:
                                continue
                            body_text = body_bytes.decode("latin-1")
                            if not shot_rb_locked and key not in locked_rb:
                                if b"ra=" in body_l:
                                    parsed_ra = parse_ra_after_before_line(body_text)
                                    if parsed_ra is not None:
                                        cur_ra.setdefault(key, []).append(parsed_ra)
                                if b"cam_no" in body_l:
                                    parsed_cn = parse_cam_no_line(body_text)
                                    if parsed_cn is not None:
                                        cur_cam_no.setdefault(key, []).append(parsed_cn)
                            if not shot_rblk_locked and key not in locked_rblk:
                                if b"ra_block" in body_l and b"repairable" in body_l:
                                    parsed_rb = parse_rblk_repairable_line(body_text)
                                    if parsed_rb is not None:
                                        cur_rblk.setdefault(key, []).append(parsed_rb)

                    if cancel_check is not None and cancel_check():
                        cancelled = True

                for dkey, die in shot_die_map.items():
                    cam_entries = build_cam_repair_entries(final_ra.get(dkey, ()))
                    cam_no_list = final_cam_no.get(dkey, ())
                    cam_no_after = ""
                    cam_no_before = ""
                    cam_no_mismatch = False
                    for ca, cb, cm in cam_no_list:
                        cam_no_after, cam_no_before = ca, cb
                        if cm:
                            cam_no_mismatch = True
                            break
                    info = DieRepairInfo(
                        die=die,
                        rblk_cam_used_no=rblk_used.get(dkey, ""),
                        rblk_repairs=tuple(final_rblk.get(dkey, ())),
                        cam_repairs=cam_entries,
                        cam_no_after=cam_no_after,
                        cam_no_before=cam_no_before,
                        cam_no_mismatch=cam_no_mismatch,
                        readback_header=final_rb_hdr.get(dkey, ""),
                        rblk_header=final_rblk_hdr.get(dkey, ""),
                    )
                    site_out[dkey] = info
                    if info.has_repair:
                        site_repaired_count += 1

            with lock:
                sites_done += 1
                repaired_found += site_repaired_count
                if progress_cb is not None:
                    progress_cb(sites_done, total_sites, repaired_found)
            return site_out

        merged: dict[tuple[int, int, int, int], DieRepairInfo] = {}
        workers = min(2, max(1, total_sites))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for s_map in pool.map(
                lambda pair: _scan_site(pair[0], pair[1]),
                sorted(by_site.items()),
            ):
                merged.update(s_map)

        ordered: list[DieRepairInfo] = []
        for d in target_dies:
            key = (d.sysdut, d.x, d.y, d.shot + 1)
            ordered.append(merged.get(key, DieRepairInfo(die=d)))

        repaired_die_count = sum(1 for r in ordered if r.has_repair)
        rblk_die_count = sum(1 for r in ordered if r.rblk_repairs)
        mismatch_die_count = sum(1 for r in ordered if r.has_mismatch)
        return WaferRepairScanResult(
            dies=ordered,
            total_dies=total_dies,
            repaired_die_count=repaired_die_count,
            rblk_die_count=rblk_die_count,
            mismatch_die_count=mismatch_die_count,
            elapsed_sec=time.perf_counter() - t0,
            cancelled=cancelled,
        )
