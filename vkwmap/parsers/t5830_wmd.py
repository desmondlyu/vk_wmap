"""T5830 `.wmd` streaming XML parser reproducing VK_WMap.exe compat/full grid rules."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from ..core.model import Die, GridSpec, RangeMode, WaferMap
from .base import CommonMap

MAX_GRID_CELLS = 0x100000  # 1,048,576 cells (disasm 0x426b95)


def _to_int(text: str | None, default: int = 0) -> int:
    if text is None:
        return default
    s = text.strip()
    return int(s) if s else default


def _to_opt_int(text: str | None) -> int | None:
    if text is None:
        return None
    s = text.strip()
    return int(s) if s else None


def _to_epoch_dt(text: str | None) -> datetime | None:
    val = _to_int(text, 0)
    if val <= 0:
        return None
    return datetime.fromtimestamp(val, tz=timezone.utc)


def _compute_grid(xs_ys: list[tuple[int, int]]) -> GridSpec:
    if not xs_ys:
        raise ValueError("No dies available to compute wafer grid bounds.")
    minx = maxx = xs_ys[0][0]
    miny = maxy = xs_ys[0][1]
    for x, y in xs_ys[1:]:
        if x < minx:
            minx = x
        elif x > maxx:
            maxx = x
        if y < miny:
            miny = y
        elif y > maxy:
            maxy = y
    xorg = minx - 1
    yorg = miny - 1
    xsize = maxx - minx + 3
    ysize = maxy - miny + 3
    if xsize * ysize > MAX_GRID_CELLS:
        raise ValueError(f"Array too large!\r\nXSIZE={xsize}, YSIZE={ysize}")
    return GridSpec(xorg=xorg, yorg=yorg, xsize=xsize, ysize=ysize)


def read_wmd_header(path: Path) -> dict[str, str]:
    """Fast header metadata scan for Wafers list without parsing all diedata elements."""
    meta: dict[str, str] = {
        "revision": "",
        "lotno": "",
        "waferno": "",
        "programname": "",
        "endtime": "",
        "sort": "0",
    }
    wanted = set(meta.keys())
    with path.open("rb") as fh:
        chunk = fh.read(8192).decode("utf-8", errors="replace")
    # Parse up to first </diedata> if present; fallback to iterparse if header spans further.
    for tag in wanted:
        start_tag = f"<{tag}>"
        end_tag = f"</{tag}>"
        i = chunk.find(start_tag)
        if i != -1:
            j = chunk.find(end_tag, i + len(start_tag))
            if j != -1:
                meta[tag] = chunk[i + len(start_tag) : j].strip()
    return meta


class WMapT5830(CommonMap):
    """Parser for T5830 XML `.wmd` wafer map files."""

    name = "WMap_T5830"

    @classmethod
    def sniff(cls, path: Path) -> bool:
        if path.suffix.lower() == ".wmd":
            return True
        if not path.is_file():
            return False
        try:
            with path.open("rb") as fh:
                head = fh.read(512)
            return b"<wfmp_waferdata_file" in head
        except OSError:
            return False

    def load(self, path: Path, mode: RangeMode = "compat") -> WaferMap:
        if mode not in ("compat", "full"):
            raise ValueError(f"Unsupported mode: {mode!r}")

        p = Path(path)
        revision = ""
        stationno = 0
        oriflaangle = 0
        program = ""
        lot = ""
        wafer = ""
        waferid = ""
        shotcount = 0
        maxstndut = 0
        start_dt: datetime | None = None
        end_dt: datetime | None = None
        wafer_sort = 0
        dies: list[Die] = []

        # Stream-parse while keeping document order (required by compat §2.1 rule).
        try:
            for _, elem in ET.iterparse(str(p), events=("end",)):
                tag = elem.tag
                if tag == "diedata":
                    addr = (elem.findtext("address") or "").strip()
                    if "," not in addr:
                        raise ValueError(f"Invalid <address> value: {addr!r}")
                    xs, ys = addr.split(",", 1)
                    x = int(xs.strip())
                    y = int(ys.strip())
                    tr = _to_int(elem.findtext("testresult"), 0)
                    cat = _to_opt_int(elem.findtext("categories"))
                    site = _to_int(elem.findtext("site"), 0)
                    sitedut = _to_int(elem.findtext("sitedut"), 0)
                    sysdut = _to_int(elem.findtext("sysdut"), 0)
                    shot = _to_int(elem.findtext("shot"), 0)
                    sort_val = _to_int(elem.findtext("sort"), 0)
                    if not dies:
                        wafer_sort = sort_val
                    userdata: dict[str, str] = {}
                    for ud in elem.findall("userdata"):
                        k = (ud.findtext("dataname") or "").strip()
                        v = (ud.findtext("datavalue") or "").strip()
                        if k:
                            userdata[k] = v
                    dies.append(
                        Die(
                            x=x,
                            y=y,
                            bin=cat,
                            testresult=tr,
                            site=site,
                            sitedut=sitedut,
                            sysdut=sysdut,
                            shot=shot,
                            order=len(dies),
                            sort=sort_val,
                            userdata=userdata,
                        )
                    )
                    elem.clear()
                elif tag == "revision":
                    revision = (elem.text or "").strip()
                elif tag == "stationno":
                    stationno = _to_int(elem.text, 0)
                elif tag == "oriflaangle":
                    oriflaangle = _to_int(elem.text, 0)
                elif tag == "programname":
                    program = (elem.text or "").strip()
                elif tag == "lotno":
                    lot = (elem.text or "").strip()
                elif tag == "waferno":
                    wafer = (elem.text or "").strip()
                elif tag == "waferid":
                    waferid = (elem.text or "").strip()
                elif tag == "shotcount":
                    shotcount = _to_int(elem.text, 0)
                elif tag == "starttime":
                    start_dt = _to_epoch_dt(elem.text)
                elif tag == "endtime":
                    end_dt = _to_epoch_dt(elem.text)
                elif tag == "maxstndut":
                    maxstndut = _to_int(elem.text, 0)
        except ET.ParseError as exc:
            raise ValueError(f"XML Parsing error: {p}") from exc

        if not dies:
            raise ValueError(f"No <diedata> entries found in {p}")

        # Plan §2.1 compat grid rule: scan in document order and stop at FIRST testresult == 0.
        compat_coords: list[tuple[int, int]] = []
        for d in dies:
            if d.testresult == 0:
                break
            compat_coords.append((d.x, d.y))
        if not compat_coords:
            raise ValueError("No tested die found before first testresult=0 in compat mode.")

        compat_grid = _compute_grid(compat_coords)
        full_grid = _compute_grid([(d.x, d.y) for d in dies])
        active_grid = compat_grid if mode == "compat" else full_grid

        return WaferMap(
            source=p,
            fmt=self.name,
            lot=lot,
            wafer=wafer,
            program=program,
            sort=wafer_sort,
            device="",  # VK_WMap.exe does not read external .PLN files
            start=start_dt,
            end=end_dt,
            grid=active_grid,
            compat_grid=compat_grid,
            full_grid=full_grid,
            mode=mode,
            dies=dies,
            revision=revision,
            stationno=stationno,
            oriflaangle=oriflaangle,
            waferid=waferid,
            shotcount=shotcount,
            maxstndut=maxstndut,
            default_bin_type_name="Categories",
        )
