# SPDX-License-Identifier: MIT
"""Tolerant parser for Linux ASoC debugfs DAPM trees and PCM status files."""

from __future__ import annotations

import os
import re
from pathlib import Path

from .models import (
    ROOT_COMPONENT,
    DpcmLinkInfo,
    PcmStreamInfo,
    RawRouteRef,
    RegisterInfo,
    RouteEdge,
    WidgetNode,
    make_edge_id,
    make_widget_id,
    normalize_component,
)


NON_WIDGET_FILES = {"bias_level", "dapm_pop_time"}

_HEADER_RE = re.compile(
    r"^(?P<name>.+?):\s+(?P<power>On|Off)"
    r"(?:\s+(?P<forced>\(forced\)))?"
    r"\s+in\s+(?P<in_count>\d+)\s+out\s+(?P<out_count>\d+)"
    r"(?:\s*-\s*(?P<reg_tail>.+))?$"
)

_REG_SHORT_RE = re.compile(
    r"R(?P<reg>[0-9a-fA-Fx]+)\((?P<reg_hex>0x[0-9a-fA-Fa-f]+|[0-9a-fA-F]+)\)\s+mask\s+(?P<mask>0x[0-9a-fA-Fa-f]+|[0-9a-fA-F]+)"
)

_REG_LONG_RE = re.compile(
    r"reg\s+(?P<reg>[0-9a-fA-Fx]+),\s*shift\s+(?P<shift>\d+),\s*"
    r"mask\s+(?P<mask>[0-9a-fA-Fx]+),\s*val\s+(?P<val>[0-9a-fA-Fx]+),\s*"
    r"invert\s+(?P<invert>[01])"
)

_STREAM_RE = re.compile(r"^stream\s+(?P<sname>.+?)\s+(?P<state>active|inactive)\s*$")

# Matches 2- or 3-quoted-field lines:
#   in  "control" "peer_widget" "peer_component"
#   out "static" "peer_widget"
_ROUTE_QUOTED_RE = re.compile(
    r'^(?P<dir>in|out)\s+"(?P<ctl>[^"]*)"\s+"(?P<widget>[^"]*)"(?:\s+"(?P<comp>[^"]*)")?\s*$'
)


def _parse_register(text: str) -> RegisterInfo | None:
    text = text.strip()
    if not text:
        return None
    m_short = _REG_SHORT_RE.search(text)
    if m_short:
        return RegisterInfo(
            raw=text,
            reg=m_short.group("reg"),
            reg_hex=m_short.group("reg_hex"),
            mask=m_short.group("mask"),
        )
    m_long = _REG_LONG_RE.search(text)
    if m_long:
        return RegisterInfo(
            raw=text,
            reg=m_long.group("reg"),
            reg_hex=m_long.group("reg"),
            val=m_long.group("val"),
            mask=m_long.group("mask"),
            shift=int(m_long.group("shift")),
            invert=m_long.group("invert") == "1",
        )
    return RegisterInfo(raw=text)


def parse_widget_text(
    component: str | None,
    filename_hint: str,
    content: str,
) -> WidgetNode:
    """Parse one debugfs DAPM widget file into a WidgetNode."""
    comp = normalize_component(component)
    lines = [line.rstrip("\r\n") for line in content.splitlines() if line.strip()]
    if not lines:
        return WidgetNode(
            id=make_widget_id(comp, filename_hint),
            component=comp,
            name=filename_hint,
            power=False,
        )

    header = lines[0].strip()
    m = _HEADER_RE.match(header)
    if m:
        name = m.group("name")
        power = m.group("power") == "On"
        forced = bool(m.group("forced"))
        in_count = int(m.group("in_count"))
        out_count = int(m.group("out_count"))
        reg_info = _parse_register(m.group("reg_tail") or "")
    else:
        name = filename_hint
        power = False
        forced = False
        in_count = 0
        out_count = 0
        reg_info = None

    stream_name: str | None = None
    stream_active = False
    raw_routes: list[RawRouteRef] = []

    for raw_line in lines[1:]:
        line = raw_line.strip()
        if not line:
            continue

        m_stream = _STREAM_RE.match(line)
        if m_stream:
            stream_name = m_stream.group("sname")
            stream_active = m_stream.group("state") == "active"
            continue

        m_route = _ROUTE_QUOTED_RE.match(line)
        if m_route:
            raw_comp = m_route.group("comp")
            peer_comp_explicit = raw_comp is not None
            peer_comp = normalize_component(raw_comp if raw_comp is not None else comp)
            raw_routes.append(
                RawRouteRef(
                    direction=m_route.group("dir"),
                    control_name=m_route.group("ctl") or "static",
                    peer_widget=m_route.group("widget"),
                    peer_component=peer_comp,
                    peer_component_explicit=peer_comp_explicit,
                )
            )
            continue

        if reg_info is None and (line.startswith("reg ") or line.startswith("R")):
            reg_info = _parse_register(line)

    return WidgetNode(
        id=make_widget_id(comp, name),
        component=comp,
        name=name,
        power=power,
        forced=forced,
        in_count=in_count,
        out_count=out_count,
        stream_name=stream_name,
        stream_active=stream_active,
        reg=reg_info,
        raw_routes=raw_routes,
        raw_lines=lines,
    )


def build_edges_from_widgets(
    widgets: dict[str, WidgetNode],
) -> tuple[dict[str, RouteEdge], list[str]]:
    """Construct deduplicated directed edges canonically from widget 'in'/'out' links."""
    edges: dict[str, RouteEdge] = {}
    diagnostics: list[str] = []

    by_name: dict[str, list[WidgetNode]] = {}
    for w in widgets.values():
        by_name.setdefault(w.name, []).append(w)

    def _resolve_peer_component(
        owner: WidgetNode,
        route: RawRouteRef,
    ) -> str:
        if route.peer_component_explicit:
            return route.peer_component
        # 2-field debugfs lines (pre-6.10 kernels) omit peer component: check local first, then global
        same_comp_id = make_widget_id(owner.component, route.peer_widget)
        if same_comp_id in widgets:
            return owner.component
        candidates = by_name.get(route.peer_widget, [])
        if len(candidates) == 1:
            return candidates[0].component
        if len(candidates) > 1:
            # Disambiguate using reciprocal out/in route on candidate
            rec_dir = "out" if route.direction == "in" else "in"
            for cand in candidates:
                for rr in cand.raw_routes:
                    if rr.direction == rec_dir and rr.peer_widget == owner.name and rr.control_name == route.control_name:
                        return cand.component
            return candidates[0].component
        return owner.component

    def _add_edge(
        src_comp: str,
        src_name: str,
        dst_comp: str,
        dst_name: str,
        ctl: str,
    ) -> None:
        src_comp = normalize_component(src_comp)
        dst_comp = normalize_component(dst_comp)
        src_id = make_widget_id(src_comp, src_name)
        dst_id = make_widget_id(dst_comp, dst_name)
        edge_id = make_edge_id(src_comp, src_name, dst_comp, dst_name, ctl)

        src_w = widgets.get(src_id)
        dst_w = widgets.get(dst_id)
        if src_w is None:
            diagnostics.append(f"Route source missing from debugfs widgets: {src_id}")
        if dst_w is None:
            diagnostics.append(f"Route sink missing from debugfs widgets: {dst_id}")

        is_active = bool(src_w and src_w.power and dst_w and dst_w.power)
        edges[edge_id] = RouteEdge(
            id=edge_id,
            src_id=src_id,
            dst_id=dst_id,
            src_component=src_comp,
            src_widget=src_name,
            dst_component=dst_comp,
            dst_widget=dst_name,
            control_name=ctl,
            state="active" if is_active else "connected",
            is_static=(ctl == "static"),
        )

    # Canonical pass over incoming routes on sink widgets.
    for w in widgets.values():
        for route in w.raw_routes:
            if route.direction == "in":
                peer_comp = _resolve_peer_component(w, route)
                _add_edge(
                    peer_comp,
                    route.peer_widget,
                    w.component,
                    w.name,
                    route.control_name,
                )

    # Cross-check outgoing routes to catch any asymmetric entries.
    for w in widgets.values():
        for route in w.raw_routes:
            if route.direction == "out":
                peer_comp = _resolve_peer_component(w, route)
                edge_id = make_edge_id(
                    w.component,
                    w.name,
                    peer_comp,
                    route.peer_widget,
                    route.control_name,
                )
                if edge_id not in edges:
                    _add_edge(
                        w.component,
                        w.name,
                        peer_comp,
                        route.peer_widget,
                        route.control_name,
                    )
                    diagnostics.append(
                        f"Asymmetric 'out' route added without matching 'in': {edge_id}"
                    )

    return edges, diagnostics


def parse_debugfs_directory(
    card_dir: str | Path,
) -> tuple[dict[str, WidgetNode], dict[str, str], dict[str, RouteEdge], list[str]]:
    """Parse an offline or mounted /sys/kernel/debug/asoc/<card> directory."""
    root = Path(card_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"Card debugfs directory does not exist: {card_dir}")

    widgets: dict[str, WidgetNode] = {}
    bias_levels: dict[str, str] = {}
    diagnostics: list[str] = []

    def _scan_dapm_dir(dapm_path: Path, component: str) -> None:
        for entry in sorted(dapm_path.iterdir(), key=lambda p: p.name):
            if not entry.is_file():
                continue
            if entry.name == "bias_level":
                try:
                    bias_levels[component] = entry.read_text(encoding="utf-8", errors="replace").strip()
                except OSError as exc:
                    diagnostics.append(f"Failed reading {entry}: {exc}")
                continue
            if entry.name in NON_WIDGET_FILES:
                continue
            try:
                text = entry.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                diagnostics.append(f"Failed reading widget {entry}: {exc}")
                continue
            node = parse_widget_text(component, entry.name, text)
            widgets[node.id] = node

    # Root-level dapm/ directory (<card>/dapm/*)
    root_dapm = root / "dapm"
    if root_dapm.is_dir():
        _scan_dapm_dir(root_dapm, ROOT_COMPONENT)

    # Root-level bias_level (older/variant kernels)
    root_bias = root / "bias_level"
    if root_bias.is_file() and ROOT_COMPONENT not in bias_levels:
        bias_levels[ROOT_COMPONENT] = root_bias.read_text(encoding="utf-8", errors="replace").strip()

    # Component-level dapm directories (<card>/<component>/dapm/*)
    for child in sorted(root.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or child.name == "dapm":
            continue
        comp_dapm = child / "dapm"
        if comp_dapm.is_dir():
            _scan_dapm_dir(comp_dapm, child.name)
        comp_bias = child / "bias_level"
        if comp_bias.is_file() and child.name not in bias_levels:
            bias_levels[child.name] = comp_bias.read_text(encoding="utf-8", errors="replace").strip()

    edges, edge_diags = build_edges_from_widgets(widgets)
    diagnostics.extend(edge_diags)
    return widgets, bias_levels, edges, diagnostics


def parse_pcm_status_text(
    device: int,
    subdevice: int,
    direction: str,
    status_text: str,
    info_text: str = "",
) -> PcmStreamInfo:
    """Parse /proc/asound/cardX/pcmNp/sub0/status (and optional info) text."""
    name = f"pcm{device}{direction[0]}"
    for line in info_text.splitlines():
        if line.startswith("name:") or line.startswith("id:"):
            val = line.split(":", 1)[1].strip()
            if val:
                name = val
                break

    stripped = status_text.strip()
    if not stripped or stripped.lower() == "closed":
        return PcmStreamInfo(
            device=device,
            subdevice=subdevice,
            direction=direction,
            name=name,
            state="CLOSED",
        )

    state = "UNKNOWN"
    owner_pid: int | None = None
    rate: int | None = None
    fmt: str | None = None
    channels: int | None = None

    for line in stripped.splitlines():
        if ":" not in line:
            continue
        key, val = [part.strip() for part in line.split(":", 1)]
        if key == "state":
            state = val
        elif key == "owner_pid":
            try:
                owner_pid = int(val)
            except ValueError:
                pass
        elif key == "rate":
            m = re.match(r"(\d+)", val)
            if m:
                rate = int(m.group(1))
        elif key == "format":
            fmt = val
        elif key == "channels":
            try:
                channels = int(val)
            except ValueError:
                pass

    return PcmStreamInfo(
        device=device,
        subdevice=subdevice,
        direction=direction,
        name=name,
        state=state,
        owner_pid=owner_pid,
        rate=rate,
        format=fmt,
        channels=channels,
    )


def parse_dpcm_text(dpcm_text: str) -> list[DpcmLinkInfo]:
    """Parse Linux ASoC /sys/kernel/debug/asoc/<card>/dpcm FE <-> BE state text."""
    links: list[DpcmLinkInfo] = []
    cur: DpcmLinkInfo | None = None
    cur_lines: list[str] = []

    def _flush() -> None:
        if cur is not None:
            cur.raw = "\n".join(cur_lines)
            links.append(cur)

    for raw_ln in dpcm_text.splitlines():
        line = raw_ln.rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        stripped = line.strip()

        if indent == 0:
            _flush()
            cur_lines = [line]
            if stripped.lower().startswith("fe:"):
                fe_name = stripped.split(":", 1)[1].strip() or stripped
                direction = "unknown"
                state = "UNKNOWN"
            else:
                parts = [p.strip() for p in stripped.split(":")]
                fe_name = parts[0] if parts else stripped
                direction = parts[1].lower() if len(parts) > 1 else "unknown"
                state = parts[-1] if len(parts) >= 2 else "UNKNOWN"
            cur = DpcmLinkInfo(fe_name=fe_name, direction=direction, state=state, be_names=[])
        elif cur is not None:
            cur_lines.append(line)
            low = stripped.lower()
            if low.startswith("be:") or low.startswith("be "):
                be_part = stripped.split(":", 1)[-1].strip() if ":" in stripped else stripped[3:].strip()
                be_name = be_part.split()[0] if be_part else ""
                if be_name and be_name.lower() not in ("(none)", "none", "no"):
                    cur.be_names.append(be_name)
            elif low.startswith("state:"):
                cur.state = stripped.split(":", 1)[1].strip().upper() or cur.state
            elif low.startswith("stream:"):
                cur.direction = stripped.split(":", 1)[1].strip().lower() or cur.direction
            elif "no be" in low:
                continue
    _flush()
    return links
