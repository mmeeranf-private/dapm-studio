# SPDX-License-Identifier: MIT
"""Canonical data models for DAPM Studio graphs, controls, and snapshots."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


ROOT_COMPONENT = "__ROOT__"


def normalize_component(component: str | None) -> str:
    """Normalize kernel '(null)' or empty component names to ROOT_COMPONENT."""
    if not component or component in ("(null)", "null", "ROOT"):
        return ROOT_COMPONENT
    return component


def make_widget_id(component: str | None, name: str) -> str:
    """Return canonical stable node ID for a widget."""
    return f"{normalize_component(component)}::{name}"


def make_edge_id(
    src_component: str | None,
    src_widget: str,
    dst_component: str | None,
    dst_widget: str,
    control_name: str,
) -> str:
    """Return canonical stable edge ID preserving parallel route controls."""
    src_id = make_widget_id(src_component, src_widget)
    dst_id = make_widget_id(dst_component, dst_widget)
    return f"{src_id}--[{control_name}]-->{dst_id}"


class WidgetType(str, Enum):
    """Classified functional role of a DAPM widget."""

    DAC = "DAC"
    ADC = "ADC"
    DSP = "DSP"
    AIF_IN = "AIF_IN"
    AIF_OUT = "AIF_OUT"
    MUX = "MUX"
    MIXER = "MIXER"
    PGA = "PGA"
    SWITCH = "SWITCH"
    SUPPLY = "SUPPLY"
    CLOCK = "CLOCK"
    VMID = "VMID"
    INPUT_PIN = "INPUT_PIN"
    OUTPUT_PIN = "OUTPUT_PIN"
    LINE = "LINE"
    UNKNOWN = "UNKNOWN"

    @property
    def is_power_rail(self) -> bool:
        """True if widget represents a power/clock/bias dependency rather than audio path."""
        return self in (WidgetType.SUPPLY, WidgetType.CLOCK, WidgetType.VMID)


@dataclass
class RegisterInfo:
    """Hardware register diagnostic info parsed from debugfs widget file."""

    raw: str
    reg: str | None = None
    reg_hex: str | None = None
    val: str | None = None
    mask: str | None = None
    shift: int | None = None
    invert: bool | None = None


@dataclass
class RawRouteRef:
    """Raw directional link extracted from a widget debugfs file."""

    direction: str  # "in" or "out"
    control_name: str
    peer_widget: str
    peer_component: str
    peer_component_explicit: bool = True


@dataclass
class WidgetNode:
    """Parsed DAPM widget with inferred role and power state."""

    id: str
    component: str
    name: str
    power: bool
    forced: bool = False
    in_count: int = 0
    out_count: int = 0
    stream_name: str | None = None
    stream_active: bool = False
    reg: RegisterInfo | None = None
    widget_type: WidgetType = WidgetType.UNKNOWN
    type_confidence: float = 0.0
    flow_rank: int = 2
    raw_routes: list[RawRouteRef] = field(default_factory=list)
    raw_lines: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["widget_type"] = self.widget_type.value
        data["is_power_rail"] = self.widget_type.is_power_rail
        return data


@dataclass
class RouteEdge:
    """Directed audio or dependency edge between two DAPM widgets."""

    id: str
    src_id: str
    dst_id: str
    src_component: str
    src_widget: str
    dst_component: str
    dst_widget: str
    control_name: str
    state: str  # "active" | "connected" | "learned_inactive"
    is_static: bool = False
    is_dependency: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DbScale:
    """ALSA TLV dB conversion parameters."""

    min_db: float
    step_db: float
    mute: bool = False


@dataclass
class ControlInfo:
    """ALSA kcontrol metadata and current value(s)."""

    name: str
    ctl_type: str  # "BOOL" | "INT" | "INT64" | "ENUM" | "BYTES" | "IEC958"
    count: int
    values: list[Any]
    numid: int | None = None
    iface: str = "MIXER"
    index: int = 0
    min_val: int | None = None
    max_val: int | None = None
    step: int | None = None
    items: list[str] = field(default_factory=list)
    db_scale: DbScale | None = None
    access: list[str] = field(default_factory=lambda: ["READ", "WRITE"])
    inactive: bool = False
    volatile: bool = False

    @property
    def is_writable(self) -> bool:
        return "WRITE" in self.access and not self.inactive

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["is_writable"] = self.is_writable
        return data


@dataclass
class ControlBinding:
    """Resolved link between a DAPM route/widget and an ALSA kcontrol."""

    control_name: str
    match_tier: str  # "exact" | "widget_prefix" | "truncated_43" | "stereo_split" | "fuzzy"
    confidence: float
    edge_id: str | None = None
    widget_id: str | None = None
    control_numid: int | None = None
    channel_index: int | None = None
    enum_item: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PcmStreamInfo:
    """Active or configured PCM substream parsed from /proc/asound."""

    device: int
    subdevice: int
    direction: str  # "playback" | "capture"
    name: str
    state: str  # "RUNNING" | "PREPARED" | "SETUP" | "CLOSED" | etc.
    owner_pid: int | None = None
    rate: int | None = None
    format: str | None = None
    channels: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DpcmLinkInfo:
    """Dynamic PCM (FE -> BE) link state parsed from debugfs `dpcm`."""

    fe_name: str
    direction: str
    state: str
    be_names: list[str] = field(default_factory=list)
    raw: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class HealthIssue:
    """Actionable audio bring-up or routing problem detected automatically."""

    severity: str  # "error" | "warn"
    category: str  # "silent_stream" | "probe_error" | "dpcm" | "asymmetric_route"
    title: str
    detail: str
    node_id: str | None = None
    edge_id: str | None = None
    suggested_control: str | None = None
    suggested_value: Any = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CardSnapshot:
    """Complete fused state of one ASoC sound card at a point in time."""

    card_name: str
    alsa_index: int | None
    timestamp_ms: int
    collector_mode: str
    bias_levels: dict[str, str] = field(default_factory=dict)
    widgets: dict[str, WidgetNode] = field(default_factory=dict)
    edges: dict[str, RouteEdge] = field(default_factory=dict)
    controls: list[ControlInfo] = field(default_factory=list)
    bindings: list[ControlBinding] = field(default_factory=list)
    streams: list[PcmStreamInfo] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)
    dpcm_links: list[DpcmLinkInfo] = field(default_factory=list)
    probe_warnings: list[str] = field(default_factory=list)
    health_issues: list[HealthIssue] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "card_name": self.card_name,
            "alsa_index": self.alsa_index,
            "timestamp_ms": self.timestamp_ms,
            "collector_mode": self.collector_mode,
            "bias_levels": dict(self.bias_levels),
            "widgets": [w.to_dict() for w in self.widgets.values()],
            "edges": [e.to_dict() for e in self.edges.values()],
            "controls": [c.to_dict() for c in self.controls],
            "bindings": [b.to_dict() for b in self.bindings],
            "streams": [s.to_dict() for s in self.streams],
            "diagnostics": list(self.diagnostics),
            "dpcm_links": [d.to_dict() for d in self.dpcm_links],
            "probe_warnings": list(self.probe_warnings),
            "health_issues": [h.to_dict() for h in self.health_issues],
        }
