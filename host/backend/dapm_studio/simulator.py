# SPDX-License-Identifier: MIT
"""Interactive multi-component ASoC DAPM simulator for offline development and testing."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from .classifier import classify_widgets_and_edges
from .debugfs_parser import build_edges_from_widgets, parse_widget_text
from .diagnostics import analyze_card_health
from .models import (
    ROOT_COMPONENT,
    CardSnapshot,
    ControlInfo,
    DbScale,
    PcmStreamInfo,
    WidgetNode,
    make_widget_id,
)
from .resolver import resolve_controls
from .topology_cache import TopologyCache


@dataclass
class _SimRoute:
    src_comp: str
    src_name: str
    dst_comp: str
    dst_name: str
    ctl_label: str  # "static" or control token
    control_name: str | None = None
    channel: int | None = None
    enum_match: str | None = None
    is_supply: bool = False


@dataclass
class _SimWidgetDef:
    comp: str
    name: str
    kind: str  # "ep_source" | "ep_sink" | "stream_source" | "stream_sink" | "supply" | "node"
    reg: str | None = None
    stream_name: str | None = None
    pin_enabled: bool = True


class DapmSimulator:
    """Simulates a realistic Embedded SoC + CS42L51 Codec + Board Pins audio card."""

    def __init__(self, cache: TopologyCache | None = None) -> None:
        self.card_name = "Embedded-Audio-DK"
        self.alsa_index = 0
        self.cache = cache
        self.streams_active: dict[str, bool] = {
            "HiFi Playback": True,
            "HiFi Capture": False,
        }
        self.controls: list[ControlInfo] = [
            ControlInfo(
                numid=1,
                name="Left Output Mixer DAC Switch",
                ctl_type="BOOL",
                count=1,
                values=[True],
            ),
            ControlInfo(
                numid=2,
                name="Right Output Mixer DAC Switch",
                ctl_type="BOOL",
                count=1,
                values=[True],
            ),
            ControlInfo(
                numid=3,
                name="Left Output Mixer Line Bypass Switch",
                ctl_type="BOOL",
                count=1,
                values=[False],
            ),
            ControlInfo(
                numid=4,
                name="Right Output Mixer Line Bypass Switch",
                ctl_type="BOOL",
                count=1,
                values=[False],
            ),
            ControlInfo(
                numid=5,
                name="HP Mux",
                ctl_type="ENUM",
                count=1,
                values=["Output Mixer"],
                items=["Output Mixer", "DAC Direct", "Mic Monitor"],
            ),
            ControlInfo(
                numid=6,
                name="Speaker Mux",
                ctl_type="ENUM",
                count=1,
                values=["None"],
                items=["None", "Output Mixer", "DAC Direct"],
            ),
            ControlInfo(
                numid=7,
                name="Headphone Playback Switch",
                ctl_type="BOOL",
                count=2,
                values=[True, True],
            ),
            ControlInfo(
                numid=8,
                name="Headphone Playback Volume",
                ctl_type="INT",
                count=2,
                values=[48, 48],
                min_val=0,
                max_val=63,
                step=1,
                db_scale=DbScale(min_db=-51.5, step_db=1.0, mute=True),
            ),
            ControlInfo(
                numid=9,
                name="Speaker Playback Volume",
                ctl_type="INT",
                count=1,
                values=[38],
                min_val=0,
                max_val=63,
                step=1,
                db_scale=DbScale(min_db=-40.0, step_db=1.0, mute=True),
            ),
            ControlInfo(
                numid=10,
                name="ADC Mux",
                ctl_type="ENUM",
                count=1,
                values=["Internal Mic"],
                items=["Internal Mic", "Line In"],
            ),
            ControlInfo(
                numid=11,
                name="Capture Volume",
                ctl_type="INT",
                count=2,
                values=[24, 24],
                min_val=0,
                max_val=40,
                step=1,
                db_scale=DbScale(min_db=-12.0, step_db=1.0, mute=False),
            ),
            ControlInfo(
                numid=12,
                name="Headphone Jack Switch",
                ctl_type="BOOL",
                count=1,
                values=[True],
            ),
            ControlInfo(
                numid=13,
                name="Speaker Pin Switch",
                ctl_type="BOOL",
                count=1,
                values=[True],
            ),
        ]
        self._ctl_by_name = {c.name: c for c in self.controls}
        self._ctl_by_numid = {c.numid: c for c in self.controls if c.numid is not None}

        c_dsp = "soc-i2s-dsp"
        c_codec = "cs42l51.0-004a"
        c_root = ROOT_COMPONENT

        self._widgets: list[_SimWidgetDef] = [
            # Supplies & clocks
            _SimWidgetDef(c_codec, "SYSCLK", "supply", reg="R1(0x1) mask 0x1"),
            _SimWidgetDef(c_codec, "VMID", "supply", reg="R2(0x2) mask 0x4"),
            _SimWidgetDef(c_codec, "Mic Bias", "supply", reg="R3(0x3) mask 0x8"),
            # SoC DSP / AIF
            _SimWidgetDef(c_dsp, "AIF1 Playback", "stream_source", stream_name="HiFi Playback"),
            _SimWidgetDef(c_dsp, "DSP Playback", "node"),
            _SimWidgetDef(c_dsp, "DSP Capture", "node"),
            _SimWidgetDef(c_dsp, "AIF1 Capture", "stream_sink", stream_name="HiFi Capture"),
            # Codec Playback path
            _SimWidgetDef(c_codec, "Left DAC", "node", reg="R4(0x4) mask 0x1"),
            _SimWidgetDef(c_codec, "Right DAC", "node", reg="R4(0x4) mask 0x2"),
            _SimWidgetDef(c_codec, "Left Output Mixer", "node", reg="R5(0x5) mask 0x1"),
            _SimWidgetDef(c_codec, "Right Output Mixer", "node", reg="R5(0x5) mask 0x2"),
            _SimWidgetDef(c_codec, "HP Mux", "node"),
            _SimWidgetDef(c_codec, "Speaker Mux", "node"),
            _SimWidgetDef(c_codec, "Left Headphone PGA", "node", reg="R6(0x6) mask 0x1"),
            _SimWidgetDef(c_codec, "Right Headphone PGA", "node", reg="R6(0x6) mask 0x2"),
            _SimWidgetDef(c_codec, "Speaker PGA", "node", reg="R7(0x7) mask 0x1"),
            # Codec Capture path
            _SimWidgetDef(c_codec, "ADC Mux", "node"),
            _SimWidgetDef(c_codec, "Capture PGA", "node", reg="R8(0x8) mask 0x1"),
            _SimWidgetDef(c_codec, "Left ADC", "node", reg="R9(0x9) mask 0x1"),
            # Board Pins
            _SimWidgetDef(c_root, "Headphone Jack", "ep_sink"),
            _SimWidgetDef(c_root, "Speaker", "ep_sink"),
            _SimWidgetDef(c_root, "Internal Mic", "ep_source"),
            _SimWidgetDef(c_root, "Line In", "ep_source"),
        ]

        self._routes: list[_SimRoute] = [
            # Supplies
            _SimRoute(c_codec, "SYSCLK", c_codec, "Left DAC", "static", is_supply=True),
            _SimRoute(c_codec, "SYSCLK", c_codec, "Right DAC", "static", is_supply=True),
            _SimRoute(c_codec, "SYSCLK", c_codec, "Left ADC", "static", is_supply=True),
            _SimRoute(c_codec, "VMID", c_codec, "Left Output Mixer", "static", is_supply=True),
            _SimRoute(c_codec, "VMID", c_codec, "Right Output Mixer", "static", is_supply=True),
            _SimRoute(c_codec, "Mic Bias", c_root, "Internal Mic", "static", is_supply=True),
            # DSP -> Codec
            _SimRoute(c_dsp, "AIF1 Playback", c_dsp, "DSP Playback", "static"),
            _SimRoute(c_dsp, "DSP Playback", c_codec, "Left DAC", "static"),
            _SimRoute(c_dsp, "DSP Playback", c_codec, "Right DAC", "static"),
            # Output Mixers
            _SimRoute(c_codec, "Left DAC", c_codec, "Left Output Mixer", "DAC Switch", control_name="Left Output Mixer DAC Switch"),
            _SimRoute(c_codec, "Right DAC", c_codec, "Right Output Mixer", "DAC Switch", control_name="Right Output Mixer DAC Switch"),
            _SimRoute(c_root, "Line In", c_codec, "Left Output Mixer", "Line Bypass Switch", control_name="Left Output Mixer Line Bypass Switch"),
            _SimRoute(c_root, "Line In", c_codec, "Right Output Mixer", "Line Bypass Switch", control_name="Right Output Mixer Line Bypass Switch"),
            # HP Mux
            _SimRoute(c_codec, "Left Output Mixer", c_codec, "HP Mux", "Output Mixer", control_name="HP Mux", enum_match="Output Mixer"),
            _SimRoute(c_codec, "Right Output Mixer", c_codec, "HP Mux", "Output Mixer", control_name="HP Mux", enum_match="Output Mixer"),
            _SimRoute(c_codec, "Left DAC", c_codec, "HP Mux", "DAC Direct", control_name="HP Mux", enum_match="DAC Direct"),
            _SimRoute(c_root, "Internal Mic", c_codec, "HP Mux", "Mic Monitor", control_name="HP Mux", enum_match="Mic Monitor"),
            # Speaker Mux
            _SimRoute(c_codec, "Left Output Mixer", c_codec, "Speaker Mux", "Output Mixer", control_name="Speaker Mux", enum_match="Output Mixer"),
            _SimRoute(c_codec, "Left DAC", c_codec, "Speaker Mux", "DAC Direct", control_name="Speaker Mux", enum_match="DAC Direct"),
            # PGAs -> Output Pins
            _SimRoute(c_codec, "HP Mux", c_codec, "Left Headphone PGA", "Playback Switch", control_name="Headphone Playback Switch", channel=0),
            _SimRoute(c_codec, "HP Mux", c_codec, "Right Headphone PGA", "Playback Switch", control_name="Headphone Playback Switch", channel=1),
            _SimRoute(c_codec, "Left Headphone PGA", c_root, "Headphone Jack", "static"),
            _SimRoute(c_codec, "Right Headphone PGA", c_root, "Headphone Jack", "static"),
            _SimRoute(c_codec, "Speaker Mux", c_codec, "Speaker PGA", "static"),
            _SimRoute(c_codec, "Speaker PGA", c_root, "Speaker", "static"),
            # Capture path
            _SimRoute(c_root, "Internal Mic", c_codec, "ADC Mux", "Internal Mic", control_name="ADC Mux", enum_match="Internal Mic"),
            _SimRoute(c_root, "Line In", c_codec, "ADC Mux", "Line In", control_name="ADC Mux", enum_match="Line In"),
            _SimRoute(c_codec, "ADC Mux", c_codec, "Capture PGA", "static"),
            _SimRoute(c_codec, "Capture PGA", c_codec, "Left ADC", "static"),
            _SimRoute(c_codec, "Left ADC", c_dsp, "DSP Capture", "static"),
            _SimRoute(c_dsp, "DSP Capture", c_dsp, "AIF1 Capture", "static"),
        ]

    def _is_route_connected(self, route: _SimRoute) -> bool:
        if not route.control_name:
            return True
        ctl = self._ctl_by_name.get(route.control_name)
        if ctl is None:
            return False
        if ctl.ctl_type == "BOOL":
            idx = route.channel if route.channel is not None else 0
            return bool(ctl.values[idx]) if idx < len(ctl.values) else False
        if ctl.ctl_type == "ENUM":
            cur = ctl.values[0] if ctl.values else None
            return cur == route.enum_match
        return True

    def _is_pin_enabled(self, wid: str) -> bool:
        if wid == make_widget_id(ROOT_COMPONENT, "Headphone Jack"):
            return bool(self._ctl_by_name["Headphone Jack Switch"].values[0])
        if wid == make_widget_id(ROOT_COMPONENT, "Speaker"):
            return bool(self._ctl_by_name["Speaker Pin Switch"].values[0])
        return True

    def _evaluate_power(self) -> tuple[dict[str, bool], dict[str, int], dict[str, int]]:
        """Run kernel-faithful DAPM input/output endpoint reachability + supply propagation."""
        w_by_id = {make_widget_id(w.comp, w.name): w for w in self._widgets}
        connected_routes = [r for r in self._routes if self._is_route_connected(r)]

        audio_in: dict[str, list[str]] = {wid: [] for wid in w_by_id}
        audio_out: dict[str, list[str]] = {wid: [] for wid in w_by_id}
        supply_for: dict[str, list[str]] = {wid: [] for wid in w_by_id}

        for r in connected_routes:
            s_id = make_widget_id(r.src_comp, r.src_name)
            d_id = make_widget_id(r.dst_comp, r.dst_name)
            if r.is_supply:
                supply_for[d_id].append(s_id)
            else:
                audio_in[d_id].append(s_id)
                audio_out[s_id].append(d_id)

        # Compute reachable from active sources (ep_source or active stream_source)
        def _count_reachable(start_ids: set[str], adj: dict[str, list[str]]) -> dict[str, int]:
            counts: dict[str, int] = {wid: 0 for wid in w_by_id}
            for src in start_ids:
                visited = {src}
                stack = [src]
                while stack:
                    cur = stack.pop()
                    counts[cur] += 1
                    for nxt in adj.get(cur, []):
                        if nxt not in visited:
                            visited.add(nxt)
                            stack.append(nxt)
            return counts

        active_sources = {
            wid
            for wid, w in w_by_id.items()
            if (w.kind == "ep_source" and self._is_pin_enabled(wid))
            or (w.kind == "stream_source" and self.streams_active.get(w.stream_name or "", False))
        }
        active_sinks = {
            wid
            for wid, w in w_by_id.items()
            if (w.kind == "ep_sink" and self._is_pin_enabled(wid))
            or (w.kind == "stream_sink" and self.streams_active.get(w.stream_name or "", False))
        }

        in_counts = _count_reachable(active_sources, audio_out)
        out_counts = _count_reachable(active_sinks, audio_in)

        power: dict[str, bool] = {}
        for wid, w in w_by_id.items():
            if w.kind == "supply":
                power[wid] = False
            elif w.kind in ("ep_source", "stream_source"):
                power[wid] = wid in active_sources and out_counts[wid] > 0
            elif w.kind in ("ep_sink", "stream_sink"):
                power[wid] = wid in active_sinks and in_counts[wid] > 0
            else:
                power[wid] = in_counts[wid] > 0 and out_counts[wid] > 0

        # Propagate supplies needed by any powered widget
        changed = True
        while changed:
            changed = False
            for wid, is_on in list(power.items()):
                if not is_on:
                    continue
                for sup_id in supply_for.get(wid, []):
                    if not power.get(sup_id, False):
                        power[sup_id] = True
                        changed = True

        return power, in_counts, out_counts

    def set_control(
        self,
        *,
        name: str | None = None,
        numid: int | None = None,
        values: list[Any],
    ) -> ControlInfo:
        """Update a simulated ALSA kcontrol and validate value range/type."""
        ctl = None
        if numid is not None:
            ctl = self._ctl_by_numid.get(numid)
        if ctl is None and name is not None:
            ctl = self._ctl_by_name.get(name)
        if ctl is None:
            raise KeyError(f"Unknown control: name={name!r} numid={numid!r}")
        if not ctl.is_writable:
            raise PermissionError(f"Control {ctl.name!r} is read-only")

        new_vals: list[Any] = []
        for idx in range(ctl.count):
            raw = values[idx] if idx < len(values) else values[0]
            if ctl.ctl_type == "BOOL":
                if isinstance(raw, str):
                    new_vals.append(raw.lower() in ("on", "1", "true"))
                else:
                    new_vals.append(bool(raw))
            elif ctl.ctl_type == "ENUM":
                if isinstance(raw, int) and 0 <= raw < len(ctl.items):
                    new_vals.append(ctl.items[raw])
                elif str(raw) in ctl.items:
                    new_vals.append(str(raw))
                else:
                    raise ValueError(f"Invalid enum value {raw!r} for {ctl.name!r}: {ctl.items}")
            elif ctl.ctl_type in ("INT", "INT64"):
                ival = int(raw)
                if ctl.min_val is not None:
                    ival = max(ctl.min_val, ival)
                if ctl.max_val is not None:
                    ival = min(ctl.max_val, ival)
                new_vals.append(ival)
            else:
                new_vals.append(raw)

        ctl.values = new_vals
        return ctl

    def set_stream_active(self, stream_name: str, active: bool) -> None:
        if stream_name not in self.streams_active:
            raise KeyError(f"Unknown simulated stream: {stream_name!r}")
        self.streams_active[stream_name] = active

    def render_debugfs_texts(self) -> dict[tuple[str, str], str]:
        """Generate kernel-authentic debugfs text for every widget (omitting disconnected routes)."""
        power, in_counts, out_counts = self._evaluate_power()
        connected_routes = [r for r in self._routes if self._is_route_connected(r)]
        out: dict[tuple[str, str], str] = {}

        for w in self._widgets:
            wid = make_widget_id(w.comp, w.name)
            p_str = "On" if power[wid] else "Off"
            header = f"{w.name}: {p_str} in {in_counts[wid]} out {out_counts[wid]}"
            if w.reg:
                header += f" - {w.reg}"
            lines = [header]
            if w.stream_name:
                st = "active" if self.streams_active.get(w.stream_name, False) else "inactive"
                lines.append(f" stream {w.stream_name} {st}")
            for r in connected_routes:
                s_id = make_widget_id(r.src_comp, r.src_name)
                d_id = make_widget_id(r.dst_comp, r.dst_name)
                if d_id == wid:
                    comp_label = "(null)" if r.src_comp == ROOT_COMPONENT else r.src_comp
                    lines.append(f' in  "{r.ctl_label}" "{r.src_name}" "{comp_label}"')
                if s_id == wid:
                    comp_label = "(null)" if r.dst_comp == ROOT_COMPONENT else r.dst_comp
                    lines.append(f' out "{r.ctl_label}" "{r.dst_name}" "{comp_label}"')
            out[(w.comp, w.name)] = "\n".join(lines) + "\n"
        return out

    def build_snapshot(self) -> CardSnapshot:
        """Build a full fused CardSnapshot identical in pipeline to a live target."""
        power, _, _ = self._evaluate_power()
        texts = self.render_debugfs_texts()
        widgets: dict[str, WidgetNode] = {}
        for (comp, name), content in texts.items():
            node = parse_widget_text(comp, name, content)
            widgets[node.id] = node

        live_edges, diagnostics = build_edges_from_widgets(widgets)
        controls = [
            ControlInfo(
                numid=c.numid,
                iface=c.iface,
                name=c.name,
                index=c.index,
                ctl_type=c.ctl_type,
                count=c.count,
                values=list(c.values),
                min_val=c.min_val,
                max_val=c.max_val,
                step=c.step,
                items=list(c.items),
                db_scale=c.db_scale,
                access=list(c.access),
                inactive=c.inactive,
                volatile=c.volatile,
            )
            for c in self.controls
        ]
        bindings = resolve_controls(widgets, live_edges, controls)
        classify_widgets_and_edges(widgets, live_edges, controls, bindings)

        edges = live_edges
        if self.cache is not None:
            edges = self.cache.learn_and_merge(self.card_name, widgets, live_edges)
            # Re-bind controls onto learned_inactive edges too
            bindings = resolve_controls(widgets, edges, controls)
            classify_widgets_and_edges(widgets, edges, controls, bindings)

        # Component bias levels derived from powered widgets
        bias_levels: dict[str, str] = {}
        for comp in {w.component for w in widgets.values()}:
            comp_on = any(w.power for w in widgets.values() if w.component == comp)
            bias_levels[comp] = "On" if comp_on else "Standby"

        streams = [
            PcmStreamInfo(
                device=0,
                subdevice=0,
                direction="playback",
                name="HiFi Playback",
                state="RUNNING" if self.streams_active["HiFi Playback"] else "CLOSED",
                rate=48000 if self.streams_active["HiFi Playback"] else None,
                format="S24_LE" if self.streams_active["HiFi Playback"] else None,
                channels=2 if self.streams_active["HiFi Playback"] else None,
            ),
            PcmStreamInfo(
                device=0,
                subdevice=0,
                direction="capture",
                name="HiFi Capture",
                state="RUNNING" if self.streams_active["HiFi Capture"] else "CLOSED",
                rate=48000 if self.streams_active["HiFi Capture"] else None,
                format="S16_LE" if self.streams_active["HiFi Capture"] else None,
                channels=2 if self.streams_active["HiFi Capture"] else None,
            ),
        ]

        snap = CardSnapshot(
            card_name=self.card_name,
            alsa_index=self.alsa_index,
            timestamp_ms=int(time.time() * 1000),
            collector_mode="simulator",
            bias_levels=bias_levels,
            widgets=widgets,
            edges=edges,
            controls=controls,
            bindings=bindings,
            streams=streams,
            diagnostics=diagnostics,
        )
        snap.health_issues = analyze_card_health(snap)
        return snap
