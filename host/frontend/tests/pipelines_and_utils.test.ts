// SPDX-License-Identifier: MIT
import { expect, test } from "bun:test";
import { discoverPipelines } from "../src/pipelines";
import type { CardSnapshot, ControlInfo, WidgetNodeData } from "../src/types";
import { formatAmixerCset, formatControlDb } from "../src/utils";

function wNode(
  component: string,
  name: string,
  widget_type: WidgetNodeData["widget_type"],
  power = true,
  stream_name: string | null = null
): WidgetNodeData {
  return {
    id: `${component}::${name}`,
    component,
    name,
    power,
    forced: false,
    in_count: 1,
    out_count: 1,
    stream_name,
    stream_active: Boolean(stream_name),
    reg: null,
    widget_type,
    type_confidence: 0.9,
    flow_rank: 2,
    is_power_rail: false,
    raw_lines: [],
  };
}

test("discoverPipelines ranks real audio endpoints above DSP trigger side-nodes and formats (+N)", () => {
  const snap: CardSnapshot = {
    card_name: "MultiBusCard",
    alsa_index: 2,
    timestamp_ms: 1,
    collector_mode: "ssh_shell",
    bias_levels: {},
    widgets: [
      wNode("dsp.0", "Side Trigger DSP", "DSP", true, null),
      wNode("__ROOT__", "Mic1", "INPUT_PIN", true, null),
      wNode("__ROOT__", "Mic2", "INPUT_PIN", true, null),
      wNode("__ROOT__", "LineIn", "INPUT_PIN", true, null),
      wNode("soc-i2s", "I2S Capture", "AIF_OUT", true, "CPU Capture"),
    ],
    edges: [
      {
        id: "e0",
        src_id: "dsp.0::Side Trigger DSP",
        dst_id: "soc-i2s::I2S Capture",
        src_component: "dsp.0",
        src_widget: "Side Trigger DSP",
        dst_component: "soc-i2s",
        dst_widget: "I2S Capture",
        control_name: "static",
        state: "active",
        is_static: true,
        is_dependency: false,
      },
      {
        id: "e1",
        src_id: "__ROOT__::Mic1",
        dst_id: "soc-i2s::I2S Capture",
        src_component: "__ROOT__",
        src_widget: "Mic1",
        dst_component: "soc-i2s",
        dst_widget: "I2S Capture",
        control_name: "static",
        state: "active",
        is_static: true,
        is_dependency: false,
      },
      {
        id: "e2",
        src_id: "__ROOT__::Mic2",
        dst_id: "soc-i2s::I2S Capture",
        src_component: "__ROOT__",
        src_widget: "Mic2",
        dst_component: "soc-i2s",
        dst_widget: "I2S Capture",
        control_name: "static",
        state: "active",
        is_static: true,
        is_dependency: false,
      },
      {
        id: "e3",
        src_id: "__ROOT__::LineIn",
        dst_id: "soc-i2s::I2S Capture",
        src_component: "__ROOT__",
        src_widget: "LineIn",
        dst_component: "soc-i2s",
        dst_widget: "I2S Capture",
        control_name: "static",
        state: "active",
        is_static: true,
        is_dependency: false,
      },
    ],
    controls: [],
    bindings: [],
    streams: [],
    diagnostics: [],
  };

  const pipes = discoverPipelines(snap);
  expect(pipes.length).toBe(1);
  expect(pipes[0].label).toBe("LineIn, Mic1 (+1) → I2S Capture");
  expect(pipes[0].activeWidgetCount).toBe(5);
});

test("formatControlDb and formatAmixerCset format MUTE, dB gain, and cset strings", () => {
  const volCtl: ControlInfo = {
    numid: 10,
    iface: "MIXER",
    name: "Speaker Playback Volume",
    index: 0,
    ctl_type: "INT",
    count: 2,
    values: [0, 31],
    min_val: 0,
    max_val: 31,
    step: 1,
    items: [],
    db_scale: { min_db: -46.5, step_db: 1.5, mute: true },
    access: ["READ", "WRITE"],
    inactive: false,
    volatile: false,
    is_writable: true,
  };
  expect(formatControlDb(volCtl, 0)).toBe("MUTE");
  expect(formatControlDb(volCtl, 31)).toBe("0.0 dB");
  expect(formatAmixerCset(2, volCtl)).toBe("amixer -c 2 cset name='Speaker Playback Volume' 0,31");

  const swCtl: ControlInfo = {
    ...volCtl,
    ctl_type: "BOOL",
    name: "HP Switch",
    values: [true, false],
    db_scale: null,
  };
  expect(formatAmixerCset(null, swCtl)).toBe("amixer -c 0 cset name='HP Switch' on,off");
});
