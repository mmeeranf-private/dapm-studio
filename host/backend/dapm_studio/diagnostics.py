# SPDX-License-Identifier: MIT
"""Diagnostics engine: Path Tracer ('Why is it Off?'), Snapshot Diff, and Script Export."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .models import CardSnapshot, ControlBinding, ControlInfo, HealthIssue, RouteEdge, WidgetType


@dataclass
class PathBlocker:
    """Single reason preventing an audio path from powering on."""

    kind: str  # "disconnected_edge" | "inactive_stream" | "endpoint_off" | "disabled_pin" | "missing_supply"
    node_id: str | None
    edge_id: str | None
    summary: str
    suggested_control: str | None = None
    suggested_value: Any = None


@dataclass
class PathDiagnosis:
    """Result of tracing a path from source widget to sink widget."""

    src_id: str
    dst_id: str
    found: bool
    is_fully_active: bool
    path_widget_ids: list[str] = field(default_factory=list)
    path_edge_ids: list[str] = field(default_factory=list)
    blockers: list[PathBlocker] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "src_id": self.src_id,
            "dst_id": self.dst_id,
            "found": self.found,
            "is_fully_active": self.is_fully_active,
            "path_widget_ids": self.path_widget_ids,
            "path_edge_ids": self.path_edge_ids,
            "blockers": [
                {
                    "kind": b.kind,
                    "node_id": b.node_id,
                    "edge_id": b.edge_id,
                    "summary": b.summary,
                    "suggested_control": b.suggested_control,
                    "suggested_value": b.suggested_value,
                }
                for b in self.blockers
            ],
        }


def diagnose_path(snapshot: CardSnapshot, src_id: str, dst_id: str) -> PathDiagnosis:
    """Find best path from src_id to dst_id and report exact DAPM power/routing blockers."""
    if src_id not in snapshot.widgets or dst_id not in snapshot.widgets:
        return PathDiagnosis(
            src_id=src_id,
            dst_id=dst_id,
            found=False,
            is_fully_active=False,
            blockers=[
                PathBlocker(
                    kind="endpoint_off",
                    node_id=src_id if src_id not in snapshot.widgets else dst_id,
                    edge_id=None,
                    summary="Selected source or sink widget does not exist in current snapshot.",
                )
            ],
        )

    # Prefer active -> connected -> learned_inactive paths using 0-1-10 weighted shortest search (BFS layers via cost)
    adj: dict[str, list[RouteEdge]] = {wid: [] for wid in snapshot.widgets}
    for edge in snapshot.edges.values():
        if edge.is_dependency:
            continue
        if edge.src_id in adj:
            adj[edge.src_id].append(edge)

    # Simple Dijkstra with small weights so active edges are always chosen over inactive ones
    state_cost = {"active": 1, "connected": 10, "learned_inactive": 100}
    dist: dict[str, int] = {src_id: 0}
    prev_edge: dict[str, RouteEdge] = {}
    queue: deque[str] = deque([src_id])

    while queue:
        cur = queue.popleft()
        cur_d = dist[cur]
        for edge in adj.get(cur, []):
            w = state_cost.get(edge.state, 50)
            nd = cur_d + w
            if nd < dist.get(edge.dst_id, 10**9):
                dist[edge.dst_id] = nd
                prev_edge[edge.dst_id] = edge
                queue.append(edge.dst_id)

    if dst_id not in prev_edge and src_id != dst_id:
        return PathDiagnosis(
            src_id=src_id,
            dst_id=dst_id,
            found=False,
            is_fully_active=False,
            blockers=[
                PathBlocker(
                    kind="disconnected_edge",
                    node_id=dst_id,
                    edge_id=None,
                    summary=(
                        f"No connected or learned route reaches {dst_id} from {src_id}. "
                        "A MUX or Mixer switch may currently be turned off (hidden by kernel debugfs)."
                    ),
                )
            ],
        )

    # Reconstruct path
    path_edges: list[RouteEdge] = []
    cur = dst_id
    while cur != src_id:
        e = prev_edge[cur]
        path_edges.append(e)
        cur = e.src_id
    path_edges.reverse()
    path_widgets = [src_id] + [e.dst_id for e in path_edges]

    ctl_map = {c.name: c for c in snapshot.controls}
    edge_binding: dict[str, ControlBinding] = {b.edge_id: b for b in snapshot.bindings if b.edge_id}

    blockers: list[PathBlocker] = []
    for wid in path_widgets:
        w = snapshot.widgets[wid]
        if w.stream_name and not w.stream_active:
            blockers.append(
                PathBlocker(
                    kind="inactive_stream",
                    node_id=wid,
                    edge_id=None,
                    summary=f"Stream '{w.stream_name}' on {w.name} is inactive (open PCM playback/capture).",
                )
            )
        elif not w.power:
            if w.in_count == 0 and w.out_count > 0:
                reason = f"{w.name} is Off (no active input endpoint / pin disabled)."
            elif w.out_count == 0 and w.in_count > 0:
                reason = f"{w.name} is Off (no active output endpoint / pin disabled)."
            else:
                reason = f"{w.name} is Off (in={w.in_count}, out={w.out_count})."
            blockers.append(
                PathBlocker(
                    kind="endpoint_off",
                    node_id=wid,
                    edge_id=None,
                    summary=reason,
                )
            )

    for edge in path_edges:
        if edge.state == "learned_inactive":
            b = edge_binding.get(edge.id)
            if b:
                suggested_ctl: str | None = b.control_name
            elif edge.control_name in ctl_map:
                suggested_ctl = edge.control_name
            else:
                suggested_ctl = None
            suggested_val: Any = True if suggested_ctl else None
            if b and b.control_name in ctl_map:
                ctl = ctl_map[b.control_name]
                if ctl.ctl_type == "ENUM" and b.enum_item:
                    suggested_val = b.enum_item
            blockers.append(
                PathBlocker(
                    kind="disconnected_edge",
                    node_id=edge.dst_id,
                    edge_id=edge.id,
                    summary=f"Route '{edge.control_name}' from {edge.src_widget} -> {edge.dst_widget} is disconnected.",
                    suggested_control=suggested_ctl,
                    suggested_value=suggested_val,
                )
            )

    # Check supply/clock dependencies of path widgets
    for edge in snapshot.edges.values():
        if edge.is_dependency and edge.dst_id in path_widgets:
            sup = snapshot.widgets.get(edge.src_id)
            if sup and not sup.power:
                blockers.append(
                    PathBlocker(
                        kind="missing_supply",
                        node_id=sup.id,
                        edge_id=edge.id,
                        summary=f"Dependency {sup.name} feeding {edge.dst_widget} is Off.",
                    )
                )

    all_active = not blockers and all(snapshot.widgets[wid].power for wid in path_widgets)
    return PathDiagnosis(
        src_id=src_id,
        dst_id=dst_id,
        found=True,
        is_fully_active=all_active,
        path_widget_ids=path_widgets,
        path_edge_ids=[e.id for e in path_edges],
        blockers=blockers,
    )


def diff_snapshots(snap_a: CardSnapshot, snap_b: CardSnapshot) -> dict[str, Any]:
    """Compare two CardSnapshots and return changed widgets, edges, bias levels, and controls."""
    widget_changes: list[dict[str, Any]] = []
    all_wids = sorted(set(snap_a.widgets.keys()) | set(snap_b.widgets.keys()))
    for wid in all_wids:
        wa = snap_a.widgets.get(wid)
        wb = snap_b.widgets.get(wid)
        if wa is None and wb is not None:
            widget_changes.append({"id": wid, "change": "added", "after": {"power": wb.power}})
        elif wb is None and wa is not None:
            widget_changes.append({"id": wid, "change": "removed", "before": {"power": wa.power}})
        elif wa is not None and wb is not None:
            reg_a = wa.reg.raw if wa.reg else None
            reg_b = wb.reg.raw if wb.reg else None
            if (
                wa.power != wb.power
                or wa.stream_active != wb.stream_active
                or reg_a != reg_b
                or wa.in_count != wb.in_count
                or wa.out_count != wb.out_count
            ):
                widget_changes.append(
                    {
                        "id": wid,
                        "name": wb.name,
                        "component": wb.component,
                        "change": "modified",
                        "before": {
                            "power": wa.power,
                            "stream_active": wa.stream_active,
                            "in_count": wa.in_count,
                            "out_count": wa.out_count,
                            "reg": reg_a,
                        },
                        "after": {
                            "power": wb.power,
                            "stream_active": wb.stream_active,
                            "in_count": wb.in_count,
                            "out_count": wb.out_count,
                            "reg": reg_b,
                        },
                    }
                )

    edge_changes: list[dict[str, Any]] = []
    all_eids = sorted(set(snap_a.edges.keys()) | set(snap_b.edges.keys()))
    for eid in all_eids:
        ea = snap_a.edges.get(eid)
        eb = snap_b.edges.get(eid)
        sa = ea.state if ea else None
        sb = eb.state if eb else None
        if sa != sb:
            edge_changes.append({"id": eid, "before_state": sa, "after_state": sb})

    ctl_a = {c.name: c.values for c in snap_a.controls}
    ctl_b = {c.name: c.values for c in snap_b.controls}
    control_changes: list[dict[str, Any]] = []
    for cname in sorted(set(ctl_a.keys()) | set(ctl_b.keys())):
        if ctl_a.get(cname) != ctl_b.get(cname):
            control_changes.append(
                {"name": cname, "before": ctl_a.get(cname), "after": ctl_b.get(cname)}
            )

    bias_changes: list[dict[str, Any]] = []
    for comp in sorted(set(snap_a.bias_levels.keys()) | set(snap_b.bias_levels.keys())):
        if snap_a.bias_levels.get(comp) != snap_b.bias_levels.get(comp):
            bias_changes.append(
                {
                    "component": comp,
                    "before": snap_a.bias_levels.get(comp),
                    "after": snap_b.bias_levels.get(comp),
                }
            )

    return {
        "card_a": snap_a.card_name,
        "card_b": snap_b.card_name,
        "widget_changes": widget_changes,
        "edge_changes": edge_changes,
        "control_changes": control_changes,
        "bias_changes": bias_changes,
    }


def _format_amixer_val(ctl: ControlInfo) -> str:
    formatted: list[str] = []
    for v in ctl.values:
        if ctl.ctl_type == "BOOL":
            formatted.append("on" if v else "off")
        elif ctl.ctl_type == "ENUM":
            formatted.append(f"'{v}'")
        else:
            formatted.append(str(v))
    return ",".join(formatted)


def export_amixer_script(snapshot: CardSnapshot) -> str:
    """Export writable controls from a snapshot as a reproducible POSIX amixer script."""
    card_idx = snapshot.alsa_index if snapshot.alsa_index is not None else 0
    lines = [
        "#!/bin/sh",
        f"# Reproducible ALSA mixer state for card: {snapshot.card_name}",
        "set -e",
        f'CARD="{card_idx}"',
        "",
    ]
    for ctl in snapshot.controls:
        if not ctl.is_writable or not ctl.values:
            continue
        val_str = _format_amixer_val(ctl)
        lines.append(f"amixer -c \"$CARD\" cset name='{ctl.name}' {val_str}")
    lines.append("")
    return "\n".join(lines)


def export_ucm_sequence(snapshot: CardSnapshot) -> str:
    """Export an ALSA Use Case Manager (UCM) EnableSequence block from current controls."""
    lines = ["EnableSequence ["]
    for ctl in snapshot.controls:
        if not ctl.is_writable or not ctl.values:
            continue
        val_str = _format_amixer_val(ctl)
        lines.append(f'\tcset "name=\'{ctl.name}\' {val_str}"')
    lines.append("]")
    return "\n".join(lines)


def _dot_esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def export_dot_graph(snapshot: CardSnapshot) -> str:
    """Export the DAPM graph as Graphviz DOT compatible with offline `dot -Tsvg` rendering."""
    safe_card = _dot_esc(snapshot.card_name)
    lines = [
        f'digraph "{safe_card}" {{',
        '  rankdir=LR;',
        '  node [shape=box, style=filled, fontname="monospace", fontsize=10];',
    ]
    for w in sorted(snapshot.widgets.values(), key=lambda x: x.id):
        color = "#34d399" if w.power else "#64748b"
        fill = "#182420" if w.power else "#1c1f26"
        lbl = _dot_esc(f"{w.name}\\n({w.component} | {w.widget_type.value})")
        lines.append(f'  "{_dot_esc(w.id)}" [label="{lbl}", color="{color}", fillcolor="{fill}", fontcolor="#e6e7eb"];')
    for e in sorted(snapshot.edges.values(), key=lambda x: x.id):
        style = "dashed" if (e.is_dependency or e.state == "learned_inactive") else "solid"
        color = "#eab308" if e.is_dependency else ("#34d399" if e.state == "active" else "#4d7bb8")
        lbl = "" if e.is_static else f' label="{_dot_esc(e.control_name)}",'
        lines.append(f'  "{_dot_esc(e.src_id)}" -> "{_dot_esc(e.dst_id)}" [{lbl} style={style}, color="{color}"];')
    lines.append("}")
    return "\n".join(lines)


def export_ucm_delta(snap_a: CardSnapshot, snap_b: CardSnapshot) -> str:
    """Export minimal ALSA UCM EnableSequence/DisableSequence from only controls modified A -> B."""
    ctl_a = {c.name: c for c in snap_a.controls}
    enable_lines = ["EnableSequence ["]
    disable_lines = ["DisableSequence ["]
    changed_count = 0

    for ctl_b in snap_b.controls:
        if not ctl_b.is_writable or not ctl_b.values:
            continue
        prev = ctl_a.get(ctl_b.name)
        if prev is not None and prev.values == ctl_b.values:
            continue
        changed_count += 1
        enable_lines.append(f"\tcset \"name='{ctl_b.name}' {_format_amixer_val(ctl_b)}\"")
        if prev is not None and prev.values:
            disable_lines.append(f"\tcset \"name='{prev.name}' {_format_amixer_val(prev)}\"")

    enable_lines.append("]")
    disable_lines.append("]")
    if changed_count == 0:
        return "# No writable control differences between Snapshot A and Snapshot B.\n"
    return "\n".join([f"# Delta UCM sequences ({changed_count} control(s) changed)", *enable_lines, "", *disable_lines, ""])


def analyze_card_health(snapshot: CardSnapshot) -> list[HealthIssue]:
    """Run automated Linux ASoC bring-up & silent-path root-cause analysis."""
    issues: list[HealthIssue] = []

    for warn in snapshot.probe_warnings:
        issues.append(
            HealthIssue(
                severity="error",
                category="probe_error",
                title="Kernel ASoC/DAPM Probe Warning",
                detail=warn,
            )
        )

    for diag in snapshot.diagnostics[:12]:
        issues.append(
            HealthIssue(
                severity="warn",
                category="asymmetric_route",
                title="Asymmetric DebugFS Route",
                detail=diag,
            )
        )

    for link in snapshot.dpcm_links:
        if link.state.upper() in ("OPEN", "HW_PARAMS", "PREPARE", "START") and not link.be_names:
            issues.append(
                HealthIssue(
                    severity="error",
                    category="dpcm",
                    title=f"DPCM FE '{link.fe_name}' has no active Back-End",
                    detail=f"Front-End DAI state is {link.state} ({link.direction}) with 0 linked BEs; audio cannot reach a codec/amplifier.",
                )
            )

    active_streams = [
        s for s in snapshot.streams if s.state.upper() in ("RUNNING", "PREPARED", "DRAINING")
    ]
    out_pins = [w for w in snapshot.widgets.values() if w.widget_type == WidgetType.OUTPUT_PIN]
    in_pins = [w for w in snapshot.widgets.values() if w.widget_type == WidgetType.INPUT_PIN]
    active_out_pins = [w for w in out_pins if w.power]
    active_in_pins = [w for w in in_pins if w.power]

    # Check if active playback stream / playback AIF is blocked from all OUTPUT_PIN sinks
    playback_running = any(s.direction == "playback" for s in active_streams) or any(
        w.stream_active and w.widget_type in (WidgetType.AIF_IN, WidgetType.DAC)
        for w in snapshot.widgets.values()
    )
    if playback_running and out_pins and not active_out_pins:
        pb_sources = [
            w for w in snapshot.widgets.values()
            if (w.stream_active and w.widget_type in (WidgetType.AIF_IN, WidgetType.DAC))
            or (w.widget_type == WidgetType.AIF_IN and w.out_count > 0)
        ]
        detail_msg = "Playback stream is active, but every OUTPUT_PIN remains Off (broken route, muted switch, or closed MUX)."
        first_blocker = None
        if pb_sources:
            for sink in out_pins[:5]:
                res = diagnose_path(snapshot, pb_sources[0].id, sink.id)
                if res.blockers:
                    chosen = next((b for b in res.blockers if b.suggested_control), res.blockers[0])
                    if first_blocker is None or (chosen.suggested_control and not first_blocker.suggested_control):
                        first_blocker = chosen
                        detail_msg = f"Playback cannot reach {sink.name}: {chosen.summary}"
                    if first_blocker.suggested_control:
                        break
        suggested_ctl = first_blocker.suggested_control if first_blocker else None
        suggested_val = first_blocker.suggested_value if first_blocker else None
        if suggested_ctl is None:
            muted_ctl = next(
                (
                    c for c in snapshot.controls
                    if c.is_writable
                    and c.ctl_type == "BOOL"
                    and c.values
                    and all(v is False for v in c.values)
                    and any(tok in c.name.lower() for tok in ("playback switch", "dac switch", "headphone", "speaker"))
                ),
                None,
            )
            if muted_ctl is not None:
                suggested_ctl = muted_ctl.name
                suggested_val = True
                detail_msg = f"{detail_msg} Muted control '{muted_ctl.name}' is currently OFF."
        issues.append(
            HealthIssue(
                severity="error",
                category="silent_stream",
                title="Active Playback Reaches No Powered Output Pin",
                detail=detail_msg,
                node_id=first_blocker.node_id if first_blocker else None,
                edge_id=first_blocker.edge_id if first_blocker else None,
                suggested_control=suggested_ctl,
                suggested_value=suggested_val,
            )
        )

    capture_running = any(s.direction == "capture" for s in active_streams) or any(
        w.stream_active and w.widget_type in (WidgetType.AIF_OUT, WidgetType.ADC)
        for w in snapshot.widgets.values()
    )
    if capture_running and in_pins and not active_in_pins:
        cap_sinks = [
            w for w in snapshot.widgets.values()
            if (w.stream_active and w.widget_type in (WidgetType.AIF_OUT, WidgetType.ADC))
            or (w.widget_type == WidgetType.AIF_OUT and w.in_count > 0)
        ]
        detail_msg = "Capture stream is active, but every INPUT_PIN remains Off (ADC/input MUX may be unrouted)."
        first_blocker = None
        if cap_sinks:
            for src in in_pins[:5]:
                res = diagnose_path(snapshot, src.id, cap_sinks[0].id)
                if res.blockers:
                    chosen = next((b for b in res.blockers if b.suggested_control), res.blockers[0])
                    if first_blocker is None or (chosen.suggested_control and not first_blocker.suggested_control):
                        first_blocker = chosen
                        detail_msg = f"{src.name} cannot reach {cap_sinks[0].name}: {chosen.summary}"
                    if first_blocker.suggested_control:
                        break
        issues.append(
            HealthIssue(
                severity="error",
                category="silent_stream",
                title="Active Capture Receives No Powered Input Pin",
                detail=detail_msg,
                node_id=first_blocker.node_id if first_blocker else None,
                edge_id=first_blocker.edge_id if first_blocker else None,
                suggested_control=first_blocker.suggested_control if first_blocker else None,
                suggested_value=first_blocker.suggested_value if first_blocker else None,
            )
        )

    return issues
