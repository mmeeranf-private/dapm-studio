# SPDX-License-Identifier: MIT
"""Shared collector interface and NDJSON payload fusion helpers."""

from __future__ import annotations

import time
from typing import Any, Protocol

from ..classifier import classify_widgets_and_edges
from ..ctl_parser import parse_amixer_contents, parse_dapmd_controls, parse_tinymix_contents
from ..debugfs_parser import build_edges_from_widgets, parse_dpcm_text, parse_widget_text
from ..diagnostics import analyze_card_health
from ..models import CardSnapshot, ControlInfo, DpcmLinkInfo, PcmStreamInfo, WidgetNode
from ..resolver import resolve_controls
from ..topology_cache import TopologyCache


class BaseCollector(Protocol):
    """Abstract interface implemented by every DAPM snapshot/control provider."""

    mode: str

    def list_cards(self) -> list[dict[str, Any]]:
        ...

    def get_snapshot(self, card_name: str | None = None) -> CardSnapshot:
        ...

    def set_control(
        self,
        *,
        name: str | None = None,
        numid: int | None = None,
        values: list[Any],
    ) -> ControlInfo:
        ...


def fuse_raw_payload(
    *,
    card_name: str,
    alsa_index: int | None,
    collector_mode: str,
    raw_widgets: list[dict[str, str]],
    bias_levels: dict[str, str],
    controls: list[ControlInfo],
    streams: list[PcmStreamInfo] | None = None,
    dpcm_links: list[DpcmLinkInfo] | None = None,
    probe_warnings: list[str] | None = None,
    cache: TopologyCache | None = None,
) -> CardSnapshot:
    """Run canonical parsing, control resolution, classification, cache merging, and health triage."""
    widgets: dict[str, WidgetNode] = {}
    for w in raw_widgets:
        node = parse_widget_text(w.get("component"), w["name"], w["raw"])
        widgets[node.id] = node

    live_edges, diagnostics = build_edges_from_widgets(widgets)
    edges = live_edges
    if cache is not None:
        edges = cache.learn_and_merge(card_name, widgets, live_edges)

    bindings = resolve_controls(widgets, edges, controls)
    classify_widgets_and_edges(widgets, edges, controls, bindings)

    snap = CardSnapshot(
        card_name=card_name,
        alsa_index=alsa_index,
        timestamp_ms=int(time.time() * 1000),
        collector_mode=collector_mode,
        bias_levels=bias_levels,
        widgets=widgets,
        edges=edges,
        controls=controls,
        bindings=bindings,
        streams=streams or [],
        diagnostics=diagnostics,
        dpcm_links=dpcm_links or [],
        probe_warnings=probe_warnings or [],
    )
    snap.health_issues = analyze_card_health(snap)
    return snap


def _parse_controls_payload(msg: dict[str, Any]) -> list[ControlInfo]:
    fmt = msg.get("controls_format", "dapmd_json")
    raw_ctls = msg.get("controls", [])
    if fmt == "dapmd_json" and isinstance(raw_ctls, list):
        return parse_dapmd_controls(raw_ctls)
    if fmt == "amixer_text" and isinstance(raw_ctls, str):
        return parse_amixer_contents(raw_ctls)
    if fmt == "tinymix_text" and isinstance(raw_ctls, str):
        return parse_tinymix_contents(raw_ctls)
    return []


def _parse_streams_payload(msg: dict[str, Any]) -> list[PcmStreamInfo]:
    return [
        PcmStreamInfo(
            device=int(s.get("device", 0)),
            subdevice=int(s.get("subdevice", 0)),
            direction=str(s.get("direction", "playback")),
            name=str(s.get("name", "")),
            state=str(s.get("state", "UNKNOWN")),
            owner_pid=s.get("owner_pid"),
            rate=s.get("rate"),
            format=s.get("format"),
            channels=s.get("channels"),
        )
        for s in msg.get("streams", [])
    ]


def parse_ndjson_snapshot(msg: dict[str, Any], cache: TopologyCache | None = None) -> CardSnapshot:
    """Convert an NDJSON 'snapshot' message from dapmd or collector_sh into a CardSnapshot."""
    dpcm_raw = msg.get("dpcm_raw", "")
    dpcm_links = parse_dpcm_text(dpcm_raw) if isinstance(dpcm_raw, str) and dpcm_raw.strip() else []
    probe_warns = [str(x) for x in msg.get("probe_warnings", []) if str(x).strip()]
    return fuse_raw_payload(
        card_name=str(msg["card"]),
        alsa_index=msg.get("alsa_index"),
        collector_mode=str(msg.get("collector", "target")),
        raw_widgets=msg.get("widgets", []),
        bias_levels=dict(msg.get("bias_levels", {})),
        controls=_parse_controls_payload(msg),
        streams=_parse_streams_payload(msg),
        dpcm_links=dpcm_links,
        probe_warnings=probe_warns,
        cache=cache,
    )
