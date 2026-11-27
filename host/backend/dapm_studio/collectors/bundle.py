# SPDX-License-Identifier: MIT
"""Read-only collector loading exported DAPM Studio JSON or NDJSON diagnostic bundles."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from ..diagnostics import analyze_card_health
from ..models import (
    CardSnapshot,
    ControlBinding,
    ControlInfo,
    DbScale,
    DpcmLinkInfo,
    PcmStreamInfo,
    RegisterInfo,
    RouteEdge,
    WidgetNode,
    WidgetType,
)
from ..topology_cache import TopologyCache
from .base import parse_ndjson_snapshot


def snapshot_from_payload(payload: dict[str, Any], cache: TopologyCache | None = None) -> CardSnapshot:
    """Load either a raw NDJSON target snapshot or an exported CardSnapshot JSON bundle."""
    if payload.get("type") == "snapshot" and "card" in payload:
        return parse_ndjson_snapshot(payload, cache=cache)

    if "card_name" not in payload or not isinstance(payload.get("widgets"), list):
        raise ValueError("Unsupported bundle JSON format (expected card_name/widgets or snapshot NDJSON)")

    widgets: dict[str, WidgetNode] = {}
    for wd in payload.get("widgets", []):
        reg_d = wd.get("reg")
        reg = (
            RegisterInfo(
                raw=str(reg_d.get("raw", "")),
                reg=reg_d.get("reg"),
                reg_hex=reg_d.get("reg_hex"),
                val=reg_d.get("val"),
                mask=reg_d.get("mask"),
                shift=reg_d.get("shift"),
                invert=reg_d.get("invert"),
            )
            if isinstance(reg_d, dict)
            else None
        )
        wt_str = str(wd.get("widget_type", "UNKNOWN"))
        try:
            wt = WidgetType(wt_str)
        except ValueError:
            wt = WidgetType.UNKNOWN
        wid = str(wd["id"])
        widgets[wid] = WidgetNode(
            id=wid,
            component=str(wd.get("component", "__ROOT__")),
            name=str(wd.get("name", wid)),
            power=bool(wd.get("power", False)),
            forced=bool(wd.get("forced", False)),
            in_count=int(wd.get("in_count", 0)),
            out_count=int(wd.get("out_count", 0)),
            stream_name=wd.get("stream_name"),
            stream_active=bool(wd.get("stream_active", False)),
            reg=reg,
            widget_type=wt,
            type_confidence=float(wd.get("type_confidence", 0.5)),
            flow_rank=int(wd.get("flow_rank", 2)),
            raw_lines=list(wd.get("raw_lines", [])),
        )

    edges: dict[str, RouteEdge] = {}
    for ed in payload.get("edges", []):
        eid = str(ed["id"])
        edges[eid] = RouteEdge(
            id=eid,
            src_id=str(ed["src_id"]),
            dst_id=str(ed["dst_id"]),
            src_component=str(ed.get("src_component", "")),
            src_widget=str(ed.get("src_widget", "")),
            dst_component=str(ed.get("dst_component", "")),
            dst_widget=str(ed.get("dst_widget", "")),
            control_name=str(ed.get("control_name", "static")),
            state=str(ed.get("state", "connected")),
            is_static=bool(ed.get("is_static", False)),
            is_dependency=bool(ed.get("is_dependency", False)),
        )

    controls: list[ControlInfo] = []
    for cd in payload.get("controls", []):
        dbs = cd.get("db_scale")
        db_scale = (
            DbScale(min_db=float(dbs["min_db"]), step_db=float(dbs["step_db"]), mute=bool(dbs.get("mute", False)))
            if isinstance(dbs, dict) and "min_db" in dbs and "step_db" in dbs
            else None
        )
        controls.append(
            ControlInfo(
                name=str(cd["name"]),
                ctl_type=str(cd.get("ctl_type", "INT")),
                count=int(cd.get("count", len(cd.get("values", [])))),
                values=list(cd.get("values", [])),
                numid=cd.get("numid"),
                iface=str(cd.get("iface", "MIXER")),
                index=int(cd.get("index", 0)),
                min_val=cd.get("min_val"),
                max_val=cd.get("max_val"),
                step=cd.get("step"),
                items=list(cd.get("items", [])),
                db_scale=db_scale,
                access=list(cd.get("access", ["READ"])),
                inactive=bool(cd.get("inactive", False)),
                volatile=bool(cd.get("volatile", False)),
            )
        )

    bindings = [
        ControlBinding(
            control_name=str(bd["control_name"]),
            match_tier=str(bd.get("match_tier", "exact")),
            confidence=float(bd.get("confidence", 0.9)),
            edge_id=bd.get("edge_id"),
            widget_id=bd.get("widget_id"),
            control_numid=bd.get("control_numid"),
            channel_index=bd.get("channel_index"),
            enum_item=bd.get("enum_item"),
        )
        for bd in payload.get("bindings", [])
    ]

    streams = [
        PcmStreamInfo(
            device=int(sd.get("device", 0)),
            subdevice=int(sd.get("subdevice", 0)),
            direction=str(sd.get("direction", "playback")),
            name=str(sd.get("name", "")),
            state=str(sd.get("state", "UNKNOWN")),
            owner_pid=sd.get("owner_pid"),
            rate=sd.get("rate"),
            format=sd.get("format"),
            channels=sd.get("channels"),
        )
        for sd in payload.get("streams", [])
    ]

    dpcm_links = [
        DpcmLinkInfo(
            fe_name=str(dd.get("fe_name", "")),
            direction=str(dd.get("direction", "unknown")),
            state=str(dd.get("state", "UNKNOWN")),
            be_names=list(dd.get("be_names", [])),
            raw=str(dd.get("raw", "")),
        )
        for dd in payload.get("dpcm_links", [])
    ]

    snap = CardSnapshot(
        card_name=str(payload["card_name"]),
        alsa_index=payload.get("alsa_index"),
        timestamp_ms=int(payload.get("timestamp_ms") or time.time() * 1000),
        collector_mode="bundle",
        bias_levels=dict(payload.get("bias_levels", {})),
        widgets=widgets,
        edges=edges,
        controls=controls,
        bindings=bindings,
        streams=streams,
        diagnostics=list(payload.get("diagnostics", [])),
        dpcm_links=dpcm_links,
        probe_warnings=list(payload.get("probe_warnings", [])),
    )
    snap.health_issues = analyze_card_health(snap)
    return snap


class BundleCollector:
    """Read-only collector inspecting saved JSON/NDJSON diagnostic bundles."""

    mode = "bundle"

    def __init__(self, bundle_path: str | Path, cache: TopologyCache | None = None) -> None:
        self.bundle_path = Path(bundle_path)
        self.cache = cache
        self._snapshot = self._load_file(self.bundle_path)

    def _load_file(self, path: Path) -> CardSnapshot:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                break
            if isinstance(obj, dict) and obj.get("type") == "snapshot":
                return snapshot_from_payload(obj, cache=self.cache)
        return snapshot_from_payload(json.loads(text), cache=self.cache)

    def load_payload(self, payload: dict[str, Any]) -> CardSnapshot:
        self._snapshot = snapshot_from_payload(payload, cache=self.cache)
        return self._snapshot

    def list_cards(self) -> list[dict[str, Any]]:
        return [
            {
                "debugfs_name": self._snapshot.card_name,
                "alsa_index": self._snapshot.alsa_index,
                "alsa_id": self._snapshot.card_name,
                "longname": str(self.bundle_path),
            }
        ]

    def get_snapshot(self, card_name: str | None = None) -> CardSnapshot:
        return self._snapshot

    def set_control(
        self,
        *,
        name: str | None = None,
        numid: int | None = None,
        values: list[Any],
    ) -> ControlInfo:
        raise PermissionError("Diagnostic bundle mode is read-only")
