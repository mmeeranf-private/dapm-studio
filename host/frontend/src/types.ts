// SPDX-License-Identifier: MIT
export type WidgetType =
  | "DAC"
  | "ADC"
  | "DSP"
  | "AIF_IN"
  | "AIF_OUT"
  | "MUX"
  | "MIXER"
  | "PGA"
  | "SWITCH"
  | "SUPPLY"
  | "CLOCK"
  | "VMID"
  | "INPUT_PIN"
  | "OUTPUT_PIN"
  | "LINE"
  | "UNKNOWN";

export interface RegisterInfo {
  raw: string;
  reg: string | null;
  reg_hex: string | null;
  val: string | null;
  mask: string | null;
  shift: number | null;
  invert: boolean | null;
}

export interface WidgetNodeData {
  id: string;
  component: string;
  name: string;
  power: boolean;
  forced: boolean;
  in_count: number;
  out_count: number;
  stream_name: string | null;
  stream_active: boolean;
  reg: RegisterInfo | null;
  widget_type: WidgetType;
  type_confidence: number;
  flow_rank: number;
  is_power_rail: boolean;
  raw_lines: string[];
}

export interface RouteEdgeData {
  id: string;
  src_id: string;
  dst_id: string;
  src_component: string;
  src_widget: string;
  dst_component: string;
  dst_widget: string;
  control_name: string;
  state: "active" | "connected" | "learned_inactive";
  is_static: boolean;
  is_dependency: boolean;
}

export interface DbScale {
  min_db: number;
  step_db: number;
  mute: boolean;
}

export interface ControlInfo {
  numid: number | null;
  iface: string;
  name: string;
  index: number;
  ctl_type: "BOOL" | "INT" | "INT64" | "ENUM" | "BYTES" | "IEC958";
  count: number;
  values: Array<boolean | number | string>;
  min_val: number | null;
  max_val: number | null;
  step: number | null;
  items: string[];
  db_scale: DbScale | null;
  access: string[];
  inactive: boolean;
  volatile: boolean;
  is_writable: boolean;
}

export interface ControlBinding {
  control_name: string;
  match_tier: string;
  confidence: number;
  edge_id: string | null;
  widget_id: string | null;
  control_numid: number | null;
  channel_index: number | null;
  enum_item: string | null;
}

export interface PcmStreamInfo {
  device: number;
  subdevice: number;
  direction: string;
  name: string;
  state: string;
  owner_pid: number | null;
  rate: number | null;
  format: string | null;
  channels: number | null;
}

export interface DpcmLinkInfo {
  fe_name: string;
  direction: string;
  state: string;
  be_names: string[];
  raw: string;
}

export interface HealthIssue {
  severity: "error" | "warn" | "info" | string;
  category: string;
  title: string;
  detail: string;
  node_id: string | null;
  edge_id: string | null;
  suggested_control: string | null;
  suggested_value: unknown;
}

export interface CardSnapshot {
  card_name: string;
  alsa_index: number | null;
  timestamp_ms: number;
  collector_mode: string;
  read_only?: boolean;
  imported_preview?: boolean;
  bias_levels: Record<string, string>;
  widgets: WidgetNodeData[];
  edges: RouteEdgeData[];
  controls: ControlInfo[];
  bindings: ControlBinding[];
  streams: PcmStreamInfo[];
  diagnostics: string[];
  dpcm_links?: DpcmLinkInfo[];
  probe_warnings?: string[];
  health_issues?: HealthIssue[];
}

export interface PathBlocker {
  kind: string;
  node_id: string | null;
  edge_id: string | null;
  summary: string;
  suggested_control: string | null;
  suggested_value: unknown;
}

export interface PathDiagnosis {
  src_id: string;
  dst_id: string;
  found: boolean;
  is_fully_active: boolean;
  path_widget_ids: string[];
  path_edge_ids: string[];
  blockers: PathBlocker[];
}

export interface SnapshotDiff {
  card_a: string;
  card_b: string;
  widget_changes: Array<{
    id: string;
    name?: string;
    component?: string;
    change: string;
    before?: Record<string, unknown>;
    after?: Record<string, unknown>;
  }>;
  edge_changes: Array<{
    id: string;
    before_state: string | null;
    after_state: string | null;
  }>;
  control_changes: Array<{
    name: string;
    before: unknown;
    after: unknown;
  }>;
  bias_changes: Array<{
    component: string;
    before: string | null;
    after: string | null;
  }>;
}
