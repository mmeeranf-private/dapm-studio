# SPDX-License-Identifier: MIT
"""Control-to-Widget/Route Resolver handling ASoC naming rules and ALSA 43-char truncation."""

from __future__ import annotations

import re

from .models import ControlBinding, ControlInfo, RouteEdge, WidgetNode


ALSA_NAME_MAX_VISIBLE = 43  # SNDRV_CTL_ELEM_ID_NAME_MAXLEN (44) minus NUL


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip()).lower()


def _strip_side_prefix(text: str) -> tuple[str, int | None]:
    """Detect Left/Right prefixes or suffixes to map stereo widgets to 2-channel kcontrols."""
    low = text.strip()
    if low.lower().startswith("left "):
        return low[5:].strip(), 0
    if low.lower().startswith("right "):
        return low[6:].strip(), 1
    if low.lower().startswith("l "):
        return low[2:].strip(), 0
    if low.lower().startswith("r "):
        return low[2:].strip(), 1
    if low.lower().endswith(" left"):
        return low[:-5].strip(), 0
    if low.lower().endswith(" right"):
        return low[:-6].strip(), 1
    return low, None


def _match_control(
    candidate_names: list[str],
    controls_by_norm: dict[str, ControlInfo],
    controls: list[ControlInfo],
    channel_hint: int | None = None,
) -> tuple[ControlInfo, str, float, int | None] | None:
    """Match a list of candidate control names against available ALSA kcontrols."""
    # Tier 1: Exact normalized match
    for idx, cand in enumerate(candidate_names):
        c_norm = _norm(cand)
        if not c_norm:
            continue
        if c_norm in controls_by_norm:
            tier = "exact" if idx == 0 else "widget_prefix"
            conf = 1.0 if idx == 0 else 0.96
            ctl = controls_by_norm[c_norm]
            ch = channel_hint if (channel_hint is not None and ctl.count > channel_hint) else None
            return ctl, tier, conf, ch

    # Tier 2: Kernel 43-character truncation match
    for cand in candidate_names:
        c_norm = _norm(cand)
        if len(c_norm) > ALSA_NAME_MAX_VISIBLE:
            trunc = c_norm[:ALSA_NAME_MAX_VISIBLE]
            if trunc in controls_by_norm:
                ctl = controls_by_norm[trunc]
                ch = channel_hint if (channel_hint is not None and ctl.count > channel_hint) else None
                return ctl, "truncated_43", 0.9, ch

    # Tier 3: Substring / prefix match for truncated or prefixed controls
    for cand in candidate_names:
        c_norm = _norm(cand)
        if len(c_norm) < 8:
            continue
        for ctl in controls:
            k_norm = _norm(ctl.name)
            if k_norm == c_norm[: len(k_norm)] and len(k_norm) >= min(24, len(c_norm)):
                ch = channel_hint if (channel_hint is not None and ctl.count > channel_hint) else None
                return ctl, "truncated_43", 0.85, ch

    return None


def resolve_controls(
    widgets: dict[str, WidgetNode],
    edges: dict[str, RouteEdge],
    controls: list[ControlInfo],
) -> list[ControlBinding]:
    """Bind DAPM routes and widgets to ALSA kcontrols."""
    bindings: list[ControlBinding] = []
    controls_by_norm: dict[str, ControlInfo] = {}
    for c in controls:
        key = _norm(c.name)
        if key not in controls_by_norm or c.index < controls_by_norm[key].index:
            controls_by_norm[key] = c
    bound_edge_ctl: set[tuple[str, str]] = set()
    bound_widget_ctl: set[tuple[str, str]] = set()

    # 1. Edge / Route control resolution
    for edge in edges.values():
        if edge.is_static or not edge.control_name or edge.control_name == "static":
            continue

        dst_w = widgets.get(edge.dst_id)
        dst_name = dst_w.name if dst_w else edge.dst_widget
        ctl_token = edge.control_name

        # Build prioritized candidate names following ASoC soc-dapm.c conventions
        candidates = [
            ctl_token,
            f"{dst_name} {ctl_token}",
            f"{dst_name} {ctl_token} Switch",
        ]
        stripped_dst, ch_hint = _strip_side_prefix(dst_name)
        if ch_hint is not None:
            candidates.append(f"{stripped_dst} {ctl_token}")
            candidates.append(f"{stripped_dst} {ctl_token} Switch")

        matched = _match_control(candidates, controls_by_norm, controls, channel_hint=ch_hint)
        if matched is None:
            # For SND_SOC_DAPM_MUX, debugfs route ctl_token is the enum item label and kcontrol is dst_name
            for mux_cand in (dst_name, f"{dst_name} Mux", stripped_dst, f"{stripped_dst} Mux"):
                mux_ctl = controls_by_norm.get(_norm(mux_cand))
                if mux_ctl and mux_ctl.ctl_type == "ENUM" and ctl_token in mux_ctl.items:
                    matched = (mux_ctl, "enum_item", 0.98, None)
                    break

        if matched is None:
            # Widget name itself equals control name when route ctl_token is a suffix (e.g. TDM0 SLOTS / SLOTS)
            dst_ctl = controls_by_norm.get(_norm(dst_name))
            if dst_ctl and (_norm(ctl_token) in _norm(dst_ctl.name) or dst_ctl.ctl_type == "BOOL"):
                matched = (dst_ctl, "widget_prefix", 0.94, None)
            else:
                # Shared prefix + ctl_token (e.g. 'TDM0 MASK' + 'MASK1' -> 'TDM0 MASK1',
                # or 'Left Headphone PGA' -> 'Headphone Playback Switch')
                bases = [dst_name] + ([stripped_dst] if ch_hint is not None and stripped_dst != dst_name else [])
                for base_name in bases:
                    base_tokens = base_name.split()
                    if len(base_tokens) < 2:
                        continue
                    for prefix_len in range(len(base_tokens) - 1, 0, -1):
                        prefix = " ".join(base_tokens[:prefix_len])
                        pref_ctl = controls_by_norm.get(_norm(f"{prefix} {ctl_token}"))
                        if pref_ctl:
                            ch_res = ch_hint if (ch_hint is not None and pref_ctl.count > ch_hint) else None
                            tier_res = "stereo_split" if ch_res is not None else "widget_prefix"
                            matched = (pref_ctl, tier_res, 0.92, ch_res)
                            break
                        # Shared MUX ENUM control sharing component prefix (e.g. 'I2S OUT0 MUX' -> 'I2S Mux')
                        for suffix in ("Mux", "MUX"):
                            shared_mux = controls_by_norm.get(_norm(f"{prefix} {suffix}"))
                            if shared_mux and shared_mux.ctl_type == "ENUM" and ctl_token in shared_mux.items:
                                matched = (shared_mux, "enum_item", 0.9, None)
                                break
                        if matched:
                            break
                    if matched:
                        break
                dst_tokens = dst_name.split()
                if matched is None and dst_tokens:
                    # Fallback: ENUM control sharing the first token (e.g. TDM0 ...) whose items contain ctl_token
                    first_tok = _norm(dst_tokens[0])
                    if len(first_tok) >= 3:
                        enum_matches = [
                            c
                            for c in controls
                            if c.ctl_type == "ENUM"
                            and _norm(c.name).startswith(first_tok + " ")
                            and ctl_token in c.items
                        ]
                        if len(enum_matches) == 1:
                            matched = (enum_matches[0], "enum_item", 0.86, None)

        if matched:
            ctl, tier, conf, ch = matched
            if ch_hint is not None and ctl.count >= 2 and ch is not None and tier in ("exact", "widget_prefix"):
                # Only tag stereo_split when widget actually stripped Left/Right to match a shared 2ch ctl
                if _norm(ctl.name) != _norm(f"{dst_name} {ctl_token}") and _norm(ctl.name) != _norm(ctl_token):
                    tier = "stereo_split"
                    conf = 0.92
            enum_item = ctl_token if (ctl.ctl_type == "ENUM" and ctl_token in ctl.items) else None
            bindings.append(
                ControlBinding(
                    edge_id=edge.id,
                    widget_id=edge.dst_id,
                    control_name=ctl.name,
                    control_numid=ctl.numid,
                    channel_index=ch,
                    enum_item=enum_item,
                    match_tier=tier,
                    confidence=conf,
                )
            )
            bound_edge_ctl.add((edge.id, ctl.name))
            bound_widget_ctl.add((edge.dst_id, ctl.name))

    # 2. Direct MUX / PGA / Switch widget-level bindings (e.g., Volume sliders, MUX enums)
    for w in widgets.values():
        w_stripped, ch_hint = _strip_side_prefix(w.name)
        candidates = [
            w.name,
            f"{w.name} Mux",
            f"{w.name} Volume",
            f"{w.name} Playback Volume",
            f"{w.name} Capture Volume",
            f"{w.name} Playback Switch",
            f"{w.name} Capture Switch",
            f"{w.name} Switch",
        ]
        if ch_hint is not None:
            candidates.extend(
                [
                    w_stripped,
                    f"{w_stripped} Volume",
                    f"{w_stripped} Playback Volume",
                    f"{w_stripped} Capture Volume",
                    f"{w_stripped} Playback Switch",
                    f"{w_stripped} Capture Switch",
                ]
            )

        # Also check base prefix without "PGA" / "DAC" / "ADC" if exact match fails
        base = re.sub(r"\s+(PGA|DAC|ADC|AMP|Amp)$", "", w.name).strip()
        if base and base != w.name:
            candidates.extend(
                [
                    f"{base} Volume",
                    f"{base} Playback Volume",
                    f"{base} Capture Volume",
                    f"{base} Playback Switch",
                    f"{base} Capture Switch",
                ]
            )
            base_stripped, base_ch = _strip_side_prefix(base)
            if base_ch is not None:
                candidates.extend(
                    [
                        f"{base_stripped} Volume",
                        f"{base_stripped} Playback Volume",
                        f"{base_stripped} Capture Volume",
                        f"{base_stripped} Playback Switch",
                        f"{base_stripped} Capture Switch",
                    ]
                )

        for cand in candidates:
            c_norm = _norm(cand)
            ctl = controls_by_norm.get(c_norm)
            if ctl and (w.id, ctl.name) not in bound_widget_ctl:
                ch = ch_hint if (ch_hint is not None and ctl.count > ch_hint) else None
                tier = "stereo_split" if ch is not None and _norm(ctl.name).startswith(_norm(w_stripped)) else "widget_prefix"
                if _norm(ctl.name) == _norm(w.name):
                    tier = "exact"
                bindings.append(
                    ControlBinding(
                        widget_id=w.id,
                        control_name=ctl.name,
                        control_numid=ctl.numid,
                        channel_index=ch,
                        match_tier=tier,
                        confidence=0.95 if tier == "exact" else 0.88,
                    )
                )
                bound_widget_ctl.add((w.id, ctl.name))

    return bindings
