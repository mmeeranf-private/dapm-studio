# SPDX-License-Identifier: MIT
"""Multi-signal classifier for DAPM widgets and signal-flow layout ranks."""

from __future__ import annotations

import re

from .models import ControlBinding, ControlInfo, RouteEdge, WidgetNode, WidgetType


_SUPPLY_RE = re.compile(r"\b(supply|ldo|reg|regulator|vdd|vcc|pwr|power|bias|micbias)\b", re.I)
_CLOCK_RE = re.compile(r"\b(clk|clock|mclk|bclk|lrclk|pll|fll|osc|sysclk)\b", re.I)
_VMID_RE = re.compile(r"\b(vmid|vref)\b", re.I)
_OUTPUT_PIN_RE = re.compile(r"\b(spk|speaker|hp|headphone|ear|earpiece|rcv|receiver|lineout|line out|line-out)\b", re.I)
_INPUT_PIN_RE = re.compile(r"\b(mic|dmic|amic|linein|line in|line-in|aux)\b", re.I)
_AIF_RE = re.compile(r"\b(aif\d*|i2s|tdm|pcm|dai|fe|be|ssp|sai\d*|spdif|hdmi|a2b\d*|trx[ab]|dnslots|upslots|ldnslots|lupslots|dnmask\d*|upmask\d*|rx\d*|tx\d*|in\d+|out\d+)\b", re.I)
_DSP_RE = re.compile(r"\b(dsp|decoder|encoder|asrc|biquad|drc|eq|filter|autodisable)\b", re.I)
_DAC_RE = re.compile(r"\bdac\b", re.I)
_ADC_RE = re.compile(r"\badc\b", re.I)
_MUX_RE = re.compile(r"\b(mux|sel|select|source)\b", re.I)
_MIXER_RE = re.compile(r"\b(mixer|mix)\b", re.I)
_PGA_RE = re.compile(r"\b(pga|amp|gain|vol|volume)\b", re.I)
_SWITCH_RE = re.compile(r"\b(switch|enable|en|mute|pre)\b", re.I)


def classify_widgets_and_edges(
    widgets: dict[str, WidgetNode],
    edges: dict[str, RouteEdge],
    controls: list[ControlInfo],
    bindings: list[ControlBinding],
) -> None:
    """Classify each WidgetNode's role, flow_rank (0..4), and dependency edges in place."""
    ctl_by_name = {c.name: c for c in controls}
    in_edges_by_w: dict[str, list[RouteEdge]] = {wid: [] for wid in widgets}
    out_edges_by_w: dict[str, list[RouteEdge]] = {wid: [] for wid in widgets}

    for edge in edges.values():
        if edge.dst_id in in_edges_by_w:
            in_edges_by_w[edge.dst_id].append(edge)
        if edge.src_id in out_edges_by_w:
            out_edges_by_w[edge.src_id].append(edge)

    widget_bindings: dict[str, list[ControlBinding]] = {wid: [] for wid in widgets}
    for b in bindings:
        if b.widget_id and b.widget_id in widget_bindings:
            widget_bindings[b.widget_id].append(b)

    for w in widgets.values():
        name = w.name
        w_in = in_edges_by_w[w.id]
        w_out = out_edges_by_w[w.id]
        w_ctls = [ctl_by_name[b.control_name] for b in widget_bindings[w.id] if b.control_name in ctl_by_name]

        has_enum = any(c.ctl_type == "ENUM" for c in w_ctls)
        has_int = any(c.ctl_type in ("INT", "INT64") for c in w_ctls)
        controlled_in_count = sum(1 for e in w_in if not e.is_static)

        # 1. Power/Clock/Bias rails
        if _VMID_RE.search(name):
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.VMID, 0.95, 0
        elif _CLOCK_RE.search(name):
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.CLOCK, 0.92, 0
        elif _SUPPLY_RE.search(name):
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.SUPPLY, 0.92, 0
        # 2. Stream endpoints (AIF / DAC / ADC)
        elif w.stream_name:
            if _DAC_RE.search(name):
                w.widget_type, w.type_confidence, w.flow_rank = WidgetType.DAC, 0.95, 2
            elif _ADC_RE.search(name):
                w.widget_type, w.type_confidence, w.flow_rank = WidgetType.ADC, 0.95, 2
            elif _AIF_RE.search(name):
                if len(w_in) == 0 and len(w_out) > 0:
                    w.widget_type, w.type_confidence, w.flow_rank = WidgetType.AIF_IN, 0.92, 1
                else:
                    w.widget_type, w.type_confidence, w.flow_rank = WidgetType.AIF_OUT, 0.92, 4
            elif "capture" in w.stream_name.lower():
                w.widget_type, w.type_confidence, w.flow_rank = WidgetType.AIF_OUT, 0.85, 4
            else:
                w.widget_type, w.type_confidence, w.flow_rank = WidgetType.AIF_IN, 0.85, 1
        # 3. Endpoints / Pins (leaf inputs or outputs)
        elif _OUTPUT_PIN_RE.search(name) and len(w_out) == 0:
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.OUTPUT_PIN, 0.95, 4
        elif _INPUT_PIN_RE.search(name) and len(w_in) == 0:
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.INPUT_PIN, 0.95, 0
        # 4. Functional routing / processing blocks
        elif has_enum or _MUX_RE.search(name):
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.MUX, 0.9, 2
        elif _MIXER_RE.search(name) or controlled_in_count > 1:
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.MIXER, 0.88, 2
        elif _DAC_RE.search(name):
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.DAC, 0.88, 2
        elif _ADC_RE.search(name):
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.ADC, 0.88, 2
        elif _DSP_RE.search(name):
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.DSP, 0.86, 2
        elif _PGA_RE.search(name) or has_int:
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.PGA, 0.85, 3
        elif _SWITCH_RE.search(name):
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.SWITCH, 0.8, 2
        elif _AIF_RE.search(name):
            if len(w_in) == 0 and len(w_out) > 0:
                w.widget_type, w.type_confidence, w.flow_rank = WidgetType.AIF_IN, 0.82, 1
            elif len(w_out) == 0 and len(w_in) > 0:
                w.widget_type, w.type_confidence, w.flow_rank = WidgetType.AIF_OUT, 0.82, 4
            else:
                w.widget_type, w.type_confidence, w.flow_rank = WidgetType.AIF_IN, 0.78, 2
        elif _OUTPUT_PIN_RE.search(name):
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.OUTPUT_PIN, 0.75, 4
        elif _INPUT_PIN_RE.search(name):
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.INPUT_PIN, 0.75, 0
        elif len(w_in) == 0 and len(w_out) > 0:
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.INPUT_PIN, 0.6, 0
        elif len(w_out) == 0 and len(w_in) > 0:
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.OUTPUT_PIN, 0.6, 4
        else:
            w.widget_type, w.type_confidence, w.flow_rank = WidgetType.UNKNOWN, 0.4, 2

    # Mark edges sourced by power/clock/bias widgets as dependency edges
    for edge in edges.values():
        src_w = widgets.get(edge.src_id)
        if src_w and src_w.widget_type.is_power_rail:
            edge.is_dependency = True
