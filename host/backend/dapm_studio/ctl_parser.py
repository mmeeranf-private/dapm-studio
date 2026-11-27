# SPDX-License-Identifier: MIT
"""Parsers for ALSA control dumps (amixer contents, tinymix contents, dapmd JSON)."""

from __future__ import annotations

import re
from typing import Any

from .models import ControlInfo, DbScale


_AMIXER_HDR_RE = re.compile(
    r"numid=(?P<numid>\d+),iface=(?P<iface>[^,]+),name='(?P<name>.*?)'(?:,index=(?P<index>\d+))?"
)
_AMIXER_TYPE_RE = re.compile(
    r";\s*type=(?P<type>[A-Z0-9_]+),access=(?P<access>[^,]+),values=(?P<count>\d+)"
    r"(?:,min=(?P<min>-?\d+))?(?:,max=(?P<max>-?\d+))?(?:,step=(?P<step>\d+))?"
    r"(?:,items=(?P<items>\d+))?"
)
_AMIXER_ITEM_RE = re.compile(r";\s*Item\s+#(?P<idx>\d+)\s+'(?P<label>.*)'\s*$")
_AMIXER_DB_RE = re.compile(
    r"dBscale-min=(?P<min>-?\d+(?:\.\d+)?)dB,step=(?P<step>-?\d+(?:\.\d+)?)dB,mute=(?P<mute>[01])"
)
_AMIXER_DBMINMAX_RE = re.compile(
    r"dBminmax-min=(?P<min>-?\d+(?:\.\d+)?)dB,max=(?P<max>-?\d+(?:\.\d+)?)dB"
)

_TINYMIX_ROW_RE = re.compile(
    r"^(?P<ctl>\d+)\s+(?P<type>BOOL|INT|INT64|ENUM|BYTE)\s+(?P<num>\d+)\s+(?P<rest>.+)$"
)
_TINYMIX_RANGE_RE = re.compile(r"\(range\s+(?P<min>-?\d+)->(?P<max>-?\d+)\)")

_TYPE_MAP = {
    "BOOLEAN": "BOOL",
    "BOOL": "BOOL",
    "INTEGER": "INT",
    "INT": "INT",
    "INTEGER64": "INT64",
    "INT64": "INT64",
    "ENUMERATED": "ENUM",
    "ENUM": "ENUM",
    "BYTES": "BYTES",
    "BYTE": "BYTES",
    "IEC958": "IEC958",
}


def _parse_access_flags(access_str: str) -> tuple[list[str], bool, bool]:
    """Decode amixer's 'rw---R--' style access mask."""
    flags: list[str] = []
    if "r" in access_str:
        flags.append("READ")
    if "w" in access_str:
        flags.append("WRITE")
    if "R" in access_str:
        flags.append("TLV_READ")
    inactive = "i" in access_str or "I" in access_str
    volatile = "v" in access_str
    return flags, inactive, volatile


def _coerce_values(raw_vals: str, ctl_type: str, items: dict[int, str]) -> list[Any]:
    parts = [p.strip() for p in raw_vals.split(",") if p.strip() != ""]
    out: list[Any] = []
    for part in parts:
        if ctl_type == "BOOL":
            out.append(part.lower() in ("on", "1", "true"))
        elif ctl_type in ("INT", "INT64"):
            try:
                out.append(int(part, 0))
            except ValueError:
                out.append(part)
        elif ctl_type == "ENUM":
            if part.startswith("'") and part.endswith("'"):
                out.append(part[1:-1])
            elif part.isdigit() and int(part) in items:
                out.append(items[int(part)])
            else:
                out.append(part)
        else:
            out.append(part)
    return out


def parse_amixer_contents(text: str) -> list[ControlInfo]:
    """Parse `amixer -c <N> contents` output into structured ControlInfo objects."""
    controls: list[ControlInfo] = []
    current: dict[str, Any] | None = None

    def _flush() -> None:
        if current is None:
            return
        items_dict: dict[int, str] = current["items"]
        ordered_items = [items_dict[k] for k in sorted(items_dict.keys())]
        ctl_type = current["ctl_type"]
        values = _coerce_values(current.get("raw_values", ""), ctl_type, items_dict)
        controls.append(
            ControlInfo(
                numid=current["numid"],
                iface=current["iface"],
                name=current["name"],
                index=current["index"],
                ctl_type=ctl_type,
                count=current["count"],
                values=values,
                min_val=current.get("min_val"),
                max_val=current.get("max_val"),
                step=current.get("step"),
                items=ordered_items,
                db_scale=current.get("db_scale"),
                access=current["access"],
                inactive=current["inactive"],
                volatile=current["volatile"],
            )
        )

    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r\n")
        m_hdr = _AMIXER_HDR_RE.match(line.strip())
        if m_hdr:
            _flush()
            current = {
                "numid": int(m_hdr.group("numid")),
                "iface": m_hdr.group("iface"),
                "name": m_hdr.group("name"),
                "index": int(m_hdr.group("index") or 0),
                "ctl_type": "INT",
                "count": 1,
                "access": ["READ"],
                "inactive": False,
                "volatile": False,
                "items": {},
            }
            continue

        if current is None:
            continue

        stripped = line.strip()
        m_type = _AMIXER_TYPE_RE.match(stripped)
        if m_type:
            current["ctl_type"] = _TYPE_MAP.get(m_type.group("type"), m_type.group("type"))
            access, inactive, volatile = _parse_access_flags(m_type.group("access"))
            current["access"] = access
            current["inactive"] = inactive
            current["volatile"] = volatile
            current["count"] = int(m_type.group("count"))
            if m_type.group("min") is not None:
                current["min_val"] = int(m_type.group("min"))
            if m_type.group("max") is not None:
                current["max_val"] = int(m_type.group("max"))
            if m_type.group("step") is not None:
                current["step"] = int(m_type.group("step"))
            continue

        m_item = _AMIXER_ITEM_RE.match(stripped)
        if m_item:
            current["items"][int(m_item.group("idx"))] = m_item.group("label")
            continue

        if stripped.startswith(": values="):
            current["raw_values"] = stripped.split("=", 1)[1].strip()
            continue

        m_db = _AMIXER_DB_RE.search(stripped)
        if m_db:
            current["db_scale"] = DbScale(
                min_db=float(m_db.group("min")),
                step_db=float(m_db.group("step")),
                mute=(m_db.group("mute") == "1"),
            )
            continue

        m_dbmm = _AMIXER_DBMINMAX_RE.search(stripped)
        if m_dbmm:
            min_db = float(m_dbmm.group("min"))
            max_db = float(m_dbmm.group("max"))
            cmin = current.get("min_val")
            cmax = current.get("max_val")
            span = (cmax - cmin) if (cmin is not None and cmax is not None and cmax > cmin) else 0
            step_db = ((max_db - min_db) / span) if span > 0 else 0.0
            current["db_scale"] = DbScale(min_db=min_db, step_db=step_db, mute=False)

    _flush()
    return controls


def parse_tinymix_contents(text: str) -> list[ControlInfo]:
    """Parse `tinymix contents` output from TinyALSA targets."""
    controls: list[ControlInfo] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        m = _TINYMIX_ROW_RE.match(line)
        if not m:
            continue
        numid = int(m.group("ctl"))
        ctl_type = _TYPE_MAP.get(m.group("type"), m.group("type"))
        count = int(m.group("num"))
        rest = m.group("rest")

        # Separate columns by two or more spaces (tinymix aligns columns with spaces/tabs)
        parts = re.split(r"\t+|\s{2,}", rest, maxsplit=1)
        if len(parts) == 2:
            name, val_part = parts[0].strip(), parts[1].strip()
        else:
            name, val_part = rest.strip(), ""

        min_val: int | None = None
        max_val: int | None = None
        items: list[str] = []
        values: list[Any] = []

        if ctl_type == "BOOL":
            values = [v.strip().lower() in ("on", "1", "true") for v in val_part.split(",") if v.strip()]
        elif ctl_type in ("INT", "INT64"):
            m_rng = _TINYMIX_RANGE_RE.search(val_part)
            if m_rng:
                min_val = int(m_rng.group("min"))
                max_val = int(m_rng.group("max"))
                val_part = _TINYMIX_RANGE_RE.sub("", val_part).strip()
            for v in val_part.split(","):
                v = v.strip()
                if v:
                    try:
                        values.append(int(v, 0))
                    except ValueError:
                        values.append(v)
        elif ctl_type == "ENUM":
            # Format: "> ItemA, ItemB, ItemC" or "ItemA, > ItemB"
            for tok in val_part.split(","):
                tok = tok.strip()
                if tok.startswith(">"):
                    label = tok[1:].strip()
                    items.append(label)
                    values = [label]
                elif tok:
                    items.append(tok)
        else:
            if val_part:
                values = [val_part]

        controls.append(
            ControlInfo(
                numid=numid,
                iface="MIXER",
                name=name,
                index=0,
                ctl_type=ctl_type,
                count=count,
                values=values,
                min_val=min_val,
                max_val=max_val,
                items=items,
            )
        )
    return controls


def parse_dapmd_controls(raw_controls: list[dict[str, Any]]) -> list[ControlInfo]:
    """Convert pre-structured JSON controls from dapmd into ControlInfo objects."""
    controls: list[ControlInfo] = []
    for item in raw_controls:
        db = None
        if isinstance(item.get("db_scale"), dict):
            ds = item["db_scale"]
            db = DbScale(
                min_db=float(ds.get("min_db", 0.0)),
                step_db=float(ds.get("step_db", 0.0)),
                mute=bool(ds.get("mute", False)),
            )
        controls.append(
            ControlInfo(
                numid=item.get("numid"),
                iface=item.get("iface", "MIXER"),
                name=item["name"],
                index=int(item.get("index", 0)),
                ctl_type=_TYPE_MAP.get(str(item.get("type", "INT")).upper(), str(item.get("type", "INT"))),
                count=int(item.get("count", 1)),
                values=list(item.get("values", [])),
                min_val=item.get("min"),
                max_val=item.get("max"),
                step=item.get("step"),
                items=list(item.get("items", [])),
                db_scale=db,
                access=list(item.get("access", ["READ", "WRITE"])),
                inactive=bool(item.get("inactive", False)),
                volatile=bool(item.get("volatile", False)),
            )
        )
    return controls
