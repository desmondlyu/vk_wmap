"""CP datalog noise filtering, test-header outline, and click-to-extract parametric engine."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from ..core.model import Die

DatalogViewMode = Literal["all", "clean", "fail_headers"]
ParamMatchMode = Literal["exact_line", "aggregate"]
ParamAggregation = Literal["max", "min", "avg", "first"]
ParamDieScope = Literal["all", "pass_only", "fail_only"]

_HEADER_HASH_RE = re.compile(r"#+\s*([^#\r\n]+?)\s*#+")
_WS_RUN_RE = re.compile(r"\s+")

# Dominant CP datalog noise patterns observed in T5830 production logs
_NOISE_PATTERNS = (
    re.compile(r"^\*DUT\d+\s+Pass\.?$", re.I),
    re.compile(r"^Device\s+PowerDown!*$", re.I),
    re.compile(r"^FAIL:[-\s]+$", re.I),
    re.compile(r"^I\[\d+\]\[[^\]]+\]", re.I),
    re.compile(r"^RED_COL_USED\[\d+\]", re.I),
    re.compile(r"^\*\*\s*d\d+=", re.I),
    re.compile(r"^[\*=\-]{5,}$"),
)

_FALSE_FAIL_ZERO_RE = re.compile(r"\bfail(?:\s+count)?\s*[:=]\s*0\b", re.I)
_REAL_FAIL_RE = re.compile(r"\bfail\b|\bng\b|\*f\*|\(f\)|\berror\b", re.I)

_KNOWN_UNITS_RE = re.compile(
    r"^(?:uA|mA|nA|pA|uV|mV|V|kV|uS|us|ms|ns|ps|sec|MHz|kHz|Hz|GHz|Ohm|ohm|kOhm|MOhm|%)$"
)
_RAW_PREFIX_RE = re.compile(r"^[TEFBG]:.{4}:.{4},.{4}:\d{3}:")
# Matches `Key=Number[Unit]` or `Key = Number (Unit)` while rejecting hex tokens like 0x3fff
_KV_NUM_RE = re.compile(
    r"(?:^|[;,(\[\s])"
    r"(@?[A-Za-z_][A-Za-z0-9_ \[\]:.-]{0,36}?)"
    r"\s*=\s*"
    r"(?!0[xX][0-9a-fA-F]+)"
    r"([-+]?\d+(?:\.\d+)?)"
    r"(?:\s*\(\s*([A-Za-z%]{1,8})\s*\)|(\s*[A-Za-z%]{1,8}))?"
    r"(?=$|[;,)\]\s])"
)

_CONDITION_KEYS = frozenset(
    {
        "vcc",
        "vhh",
        "vdd",
        "vpp",
        "vref",
        "cs",
        "gate",
        "pin",
        "dut",
        "td",
        "block",
        "row",
        "col",
        "site",
        "@bin",
        "bin",
        "tspec",
        "x",
        "y",
    }
)

DEFAULT_AGGREGATE_KEYS: tuple[str, ...] = (
    "Row",
    "Block",
    "Blk",
    "Site",
    "Pin",
    "CH",
    "X",
)
DEFAULT_AGGREGATE_KEYS_TEXT: str = ", ".join(DEFAULT_AGGREGATE_KEYS)


def parse_aggregate_keys(raw: Sequence[str] | str) -> tuple[str, ...]:
    """Parse user-entered wildcard keys (comma/slash/semicolon separated, allowing multi-word keys)."""
    tokens: list[str]
    if isinstance(raw, str):
        tokens = re.split(r"[,/;]+", raw)
    else:
        tokens = [str(item) for item in raw]
    out: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        cleaned = _WS_RUN_RE.sub(" ", tok).strip().rstrip("*=").strip()
        if not cleaned:
            continue
        low = cleaned.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append(cleaned)
    return tuple(out)


def apply_wildcard_keys(text: str, keys: Sequence[str] | str) -> str:
    """Replace numeric / hex values following any `keys` in `text` with `*` wildcards."""
    parsed = parse_aggregate_keys(keys)
    out = text
    for tok in sorted(parsed, key=len, reverse=True):
        esc = r"\s+".join(re.escape(part) for part in tok.split())
        if not esc:
            continue
        if tok.startswith("_"):
            out = re.sub(rf"({esc})\d+\b", r"\1*", out)
        else:
            prefix = r"\b" if tok[0].isalnum() else ""
            out = re.sub(
                rf"{prefix}({esc})\s*=\s*0[xX][0-9a-fA-F]+",
                r"\1=0x*",
                out,
                flags=re.I,
            )
            out = re.sub(
                rf"{prefix}({esc})\s*=\s*(?!0[xX])[0-9a-fA-F]+(?=$|[;,)\]\s])",
                r"\1=*",
                out,
                flags=re.I,
            )
            out = re.sub(
                rf"{prefix}({esc})\s*=\s*(?!0[xX])[-+]?\d+(?:\.\d+)?",
                r"\1=*",
                out,
                flags=re.I,
            )
            out = re.sub(
                rf"{prefix}({esc})(\s*#?\s*)0[xX][0-9a-fA-F]+",
                r"\g<1>\g<2>0x*",
                out,
                flags=re.I,
            )
            out = re.sub(
                rf"{prefix}({esc})(\s*#?\s*)(?!0[xX])\d+",
                r"\g<1>\g<2>*",
                out,
                flags=re.I,
            )
    return out


@dataclass(slots=True, frozen=True)
class ParsedParamField:
    """Single numeric `Key=Value` field parsed from a datalog line."""

    key: str
    value: float
    raw_value: str
    unit: str
    start: int
    end: int
    field_index: int


@dataclass(slots=True, frozen=True)
class ParamExtractionSpec:
    """User-confirmed rule describing how to extract a numeric value per die."""

    name: str
    header_filter: str
    field_key: str
    unit: str
    match_mode: ParamMatchMode
    line_signature: str
    ignore_pass_fail: bool = True
    aggregation: ParamAggregation = "max"
    die_scope: ParamDieScope = "all"
    bins: frozenset[int] | None = None
    sites: frozenset[int] | None = None


@dataclass(slots=True, frozen=True)
class DieParamValue:
    """Aggregated parametric measurement bound to one wafer die."""

    die: Die
    value: float
    raw_count: int = 1
    sample_line: str = ""


@dataclass(slots=True, frozen=True)
class ParamSummaryStats:
    """Descriptive statistics across matched dies."""

    count: int
    missing: int
    mean: float
    median: float
    std: float
    vmin: float
    p1: float
    p5: float
    p95: float
    p99: float
    vmax: float


@dataclass(slots=True)
class WaferParamScanResult:
    """Result of wafer-wide parametric datalog extraction."""

    spec: ParamExtractionSpec
    values: list[DieParamValue]
    total_dies: int
    stats: ParamSummaryStats | None
    elapsed_sec: float
    cancelled: bool = False


def extract_clean_header(raw_header: str) -> str:
    """Strip `#` borders and normalize whitespace in a `### ... ###` test header."""
    m = _HEADER_HASH_RE.search(raw_header)
    inner = m.group(1) if m else raw_header.strip(" #\t\r\n")
    cleaned = _WS_RUN_RE.sub(" ", inner).strip(" #\t\r\n")
    return cleaned if cleaned else "(No Header)"


def extract_test_headers(lines: Sequence[str]) -> list[tuple[int, str]]:
    """Return `(1-based line_no, clean_header)` for every test section header in `lines`."""
    out: list[tuple[int, str]] = []
    for idx, raw in enumerate(lines, 1):
        m = _HEADER_HASH_RE.search(raw)
        if m is None:
            continue
        clean = extract_clean_header(raw)
        if clean != "(No Header)" and any(ch.isalnum() for ch in clean):
            out.append((idx, clean))
    return out


def is_noise_line(line: str) -> bool:
    """Return True if `line` is repetitive CP log boilerplate/noise."""
    s = _RAW_PREFIX_RE.sub("", line).strip()
    if not s:
        return True
    if set(s) <= {"-", "*", "=", "#", " ", ":"}:
        return True
    return any(pat.match(s) is not None for pat in _NOISE_PATTERNS)


def is_real_fail_line(line: str) -> bool:
    """Return True for genuine fail lines, excluding zero-count summaries and blanks."""
    s = line.strip()
    if not s or is_noise_line(s):
        return False
    if _FALSE_FAIL_ZERO_RE.search(s):
        return False
    return _REAL_FAIL_RE.search(s) is not None


def filter_datalog_lines(
    lines: Sequence[str],
    line_kinds: Sequence[str] | None,
    mode: DatalogViewMode,
) -> tuple[list[str], list[int]]:
    """Filter datalog lines according to `mode`, returning `(visible_lines, orig_1based_lines)`."""
    if mode == "all":
        return list(lines), list(range(1, len(lines) + 1))

    vis_lines: list[str] = []
    orig_nums: list[int] = []
    for idx, ln in enumerate(lines, 1):
        kind = line_kinds[idx - 1] if line_kinds and idx - 1 < len(line_kinds) else ""
        if mode == "clean":
            if kind == "E" or _HEADER_HASH_RE.search(ln) or not is_noise_line(ln):
                vis_lines.append(ln)
                orig_nums.append(idx)
        elif mode == "fail_headers":
            if (
                kind == "E"
                or ln.startswith("SHOT_START")
                or _HEADER_HASH_RE.search(ln) is not None
                or is_real_fail_line(ln)
            ):
                vis_lines.append(ln)
                orig_nums.append(idx)
    return vis_lines, orig_nums


def parse_numeric_fields(line: str) -> list[ParsedParamField]:
    """Parse all `Key=Value[Unit]` numeric fields from a datalog line."""
    fields: list[ParsedParamField] = []
    for m in _KV_NUM_RE.finditer(line):
        key = _WS_RUN_RE.sub(" ", m.group(1).strip())
        if not key:
            continue
        raw_val = m.group(2)
        unit_paren = m.group(3)
        unit_inline = m.group(4)
        unit = ""
        if unit_paren:
            unit = unit_paren.strip()
        elif unit_inline:
            cand = unit_inline.strip()
            has_leading_space = unit_inline[:1].isspace()
            if has_leading_space or _KNOWN_UNITS_RE.match(cand):
                unit = cand
            else:
                # Token like `OPT[0:3]=1A` (no space, non-unit alpha suffix) is hex/code
                continue
        try:
            num_val = float(raw_val)
        except ValueError:
            continue
        # Span covering `key=...value...` inside line
        k_start = line.find(m.group(1).strip(), m.start())
        fields.append(
            ParsedParamField(
                key=key,
                value=num_val,
                raw_value=raw_val,
                unit=unit,
                start=max(0, k_start),
                end=m.end(),
                field_index=len(fields),
            )
        )
    return fields


def suggest_default_field_index(fields: Sequence[ParsedParamField]) -> int:
    """Choose the best default field index (prefer last non-condition measurement)."""
    if not fields:
        return -1
    for f in reversed(fields):
        if f.key.strip().lower() not in _CONDITION_KEYS:
            return f.field_index
    return len(fields) - 1


def _strip_pass_fail_prefix(line: str) -> str:
    return re.sub(r"^\s*(?:Pass|Fail)\s+", "", line, count=1, flags=re.I)


def infer_param_spec_from_line(
    line: str,
    enclosing_header: str,
    selected_field: ParsedParamField,
    *,
    match_mode: ParamMatchMode = "exact_line",
    ignore_pass_fail: bool = True,
    aggregation: ParamAggregation = "max",
    header_filter: str | None = None,
    die_scope: ParamDieScope = "all",
    bins: frozenset[int] | None = None,
    sites: frozenset[int] | None = None,
    name: str | None = None,
    aggregate_keys: Sequence[str] | str | None = None,
) -> ParamExtractionSpec:
    """Build a reusable `ParamExtractionSpec` from an example datalog line and chosen field."""
    raw = line.strip()
    target_key = selected_field.key

    # Replace selected field's numeric value with a wildcard marker before normalizing prefix
    val_pat = re.compile(
        re.escape(target_key) + r"\s*=\s*" + re.escape(selected_field.raw_value)
    )
    sig = val_pat.sub(f"{target_key}=*", raw, count=1)

    if ignore_pass_fail:
        sig = _strip_pass_fail_prefix(sig)

    # Always normalize per-die DUT index and end-line @Bin so multi-site/multi-bin match
    sig = re.sub(r"\bDUT\s*#?\s*\d+", "DUT*", sig, flags=re.I)
    sig = re.sub(r"@Bin\s*=\s*-?\d+", "@Bin=*", sig, flags=re.I)

    if match_mode == "aggregate":
        if aggregate_keys is None:
            keys: Sequence[str] | str = DEFAULT_AGGREGATE_KEYS
            sig = re.sub(r"_([UL])(\d+)\b", r"_\1*", sig)
        else:
            keys = aggregate_keys
        sig = apply_wildcard_keys(sig, keys)

    sig = _WS_RUN_RE.sub(" ", sig).strip()
    if not sig.startswith("*"):
        sig = f"*{sig}"
    if not sig.endswith("*"):
        sig = f"{sig}*"

    clean_hdr = extract_clean_header(enclosing_header) if enclosing_header else ""
    eff_hdr = (clean_hdr if header_filter is None else header_filter).strip()
    unit_suffix = f" ({selected_field.unit})" if selected_field.unit else ""
    auto_name = name or (
        f"{eff_hdr} :: {target_key}{unit_suffix}"
        if eff_hdr
        else f"{target_key}{unit_suffix}"
    )
    return ParamExtractionSpec(
        name=auto_name,
        header_filter=eff_hdr,
        field_key=target_key,
        unit=selected_field.unit,
        match_mode=match_mode,
        line_signature=sig,
        ignore_pass_fail=ignore_pass_fail,
        aggregation=aggregation,
        die_scope=die_scope,
        bins=bins,
        sites=sites,
    )


def compile_line_signature_regex(signature: str) -> re.Pattern[bytes]:
    """Compile a Latin-1 `*`-wildcard `line_signature` allowing flexible whitespace around `=`."""
    parts: list[bytes] = []
    tokens = signature.strip().split("*")
    for i, seg in enumerate(tokens):
        if seg:
            eq_chunks: list[bytes] = []
            for eq_part in seg.split("="):
                words = [s for s in _WS_RUN_RE.split(eq_part.strip()) if s]
                eq_chunks.append(rb"\s*".join(re.escape(w.encode("latin-1")) for w in words))
            parts.append(rb"\s*=\s*".join(eq_chunks))
        if i < len(tokens) - 1:
            parts.append(b"[^\r\n]*")
    return re.compile(b"".join(parts), re.IGNORECASE)


def extract_fast_anchor_bytes(spec: ParamExtractionSpec) -> bytes:
    """Pick the longest fixed ASCII literal from `spec.line_signature` for chunk prefilter."""
    segs = [
        s.strip()
        for tok in spec.line_signature.split("*")
        for s in _WS_RUN_RE.split(tok.strip())
        if len(s.strip()) >= 2
    ]
    if not segs:
        segs = [s.strip() for s in _WS_RUN_RE.split(spec.field_key) if s.strip()]
    best = max(segs, key=len) if segs else spec.field_key
    return best.encode("latin-1", errors="ignore")


def extract_value_from_line(line: str, spec: ParamExtractionSpec) -> float | None:
    """Extract `spec.field_key`'s numeric value from a candidate datalog line."""
    target_l = spec.field_key.strip().lower()
    for fld in parse_numeric_fields(line):
        if fld.key.strip().lower() == target_l:
            return fld.value
    return None


def _percentile(sorted_vals: Sequence[float], pct: float) -> float:
    n = len(sorted_vals)
    if n == 0:
        return 0.0
    if n == 1:
        return sorted_vals[0]
    pos = (pct / 100.0) * (n - 1)
    lo = int(math.floor(pos))
    hi = min(n - 1, lo + 1)
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def compute_param_stats(
    values: Sequence[float], total_dies: int
) -> ParamSummaryStats | None:
    """Compute min/max/percentiles/mean/std over extracted values."""
    n = len(values)
    if n == 0:
        return None
    s_vals = sorted(values)
    mean = sum(s_vals) / n
    var = sum((v - mean) ** 2 for v in s_vals) / n
    return ParamSummaryStats(
        count=n,
        missing=max(0, total_dies - n),
        mean=mean,
        median=_percentile(s_vals, 50.0),
        std=math.sqrt(var),
        vmin=s_vals[0],
        p1=_percentile(s_vals, 1.0),
        p5=_percentile(s_vals, 5.0),
        p95=_percentile(s_vals, 95.0),
        p99=_percentile(s_vals, 99.0),
        vmax=s_vals[-1],
    )
