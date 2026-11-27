// SPDX-License-Identifier: MIT
import { expect, test } from "bun:test";
import { computeSchematicLayout } from "../src/layout";
import { discoverPipelines } from "../src/pipelines";
import type { CardSnapshot } from "../src/types";

const sampleSnapshot: CardSnapshot = {
  card_name: "Demo",
  alsa_index: 0,
  timestamp_ms: 1,
  collector_mode: "simulator",
  bias_levels: {
    "soc-i2s": "On",
    "codec.0": "On",
    __ROOT__: "Standby",
  },
  widgets: [
    {
      id: "soc-i2s::AIF1 Playback",
      component: "soc-i2s",
      name: "AIF1 Playback",
      power: true,
      forced: false,
      in_count: 1,
      out_count: 1,
      stream_name: "HiFi Playback",
      stream_active: true,
      reg: null,
      widget_type: "AIF_IN",
      type_confidence: 0.95,
      flow_rank: 1,
      is_power_rail: false,
      raw_lines: [],
    },
    {
      id: "codec.0::SYSCLK",
      component: "codec.0",
      name: "SYSCLK",
      power: true,
      forced: false,
      in_count: 0,
      out_count: 0,
      stream_name: null,
      stream_active: false,
      reg: null,
      widget_type: "CLOCK",
      type_confidence: 0.95,
      flow_rank: 0,
      is_power_rail: true,
      raw_lines: [],
    },
    {
      id: "codec.0::HP Mux",
      component: "codec.0",
      name: "HP Mux",
      power: true,
      forced: false,
      in_count: 1,
      out_count: 1,
      stream_name: null,
      stream_active: false,
      reg: null,
      widget_type: "MUX",
      type_confidence: 0.95,
      flow_rank: 2,
      is_power_rail: false,
      raw_lines: [],
    },
    {
      id: "__ROOT__::Headphone",
      component: "__ROOT__",
      name: "Headphone",
      power: true,
      forced: false,
      in_count: 1,
      out_count: 0,
      stream_name: null,
      stream_active: false,
      reg: null,
      widget_type: "OUTPUT_PIN",
      type_confidence: 0.95,
      flow_rank: 4,
      is_power_rail: false,
      raw_lines: [],
    },
  ],
  edges: [
    {
      id: "e1",
      src_id: "soc-i2s::AIF1 Playback",
      dst_id: "codec.0::HP Mux",
      src_component: "soc-i2s",
      src_widget: "AIF1 Playback",
      dst_component: "codec.0",
      dst_widget: "HP Mux",
      control_name: "static",
      state: "active",
      is_static: true,
      is_dependency: false,
    },
    {
      id: "e_clk",
      src_id: "codec.0::SYSCLK",
      dst_id: "codec.0::HP Mux",
      src_component: "codec.0",
      src_widget: "SYSCLK",
      dst_component: "codec.0",
      dst_widget: "HP Mux",
      control_name: "static",
      state: "active",
      is_static: true,
      is_dependency: true,
    },
    {
      id: "e2",
      src_id: "codec.0::HP Mux",
      dst_id: "__ROOT__::Headphone",
      src_component: "codec.0",
      src_widget: "HP Mux",
      dst_component: "__ROOT__",
      dst_widget: "Headphone",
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

test("Flat & Grouped ELK layouts, pipeline discovery, and 1-hop/chain isolation", async () => {
  // Pipeline discovery finds AIF1 Playback -> Headphone
  const pipes = discoverPipelines(sampleSnapshot);
  expect(pipes.length).toBe(1);
  expect(pipes[0].activeWidgetCount).toBe(3);
  expect(pipes[0].label).toBe("AIF1 Playback → Headphone");

  // Flat flow mode (default): zero container bloat, crisp left-to-right nodes
  const { layout: flat } = await computeSchematicLayout(sampleSnapshot, {
    groupByChip: false,
    flowDirection: "RIGHT",
    showPowerRails: false,
    activeOnly: true,
    showLearnedInactive: true,
    collapsedComponents: new Set(),
    focusComponent: null,
    focusWidgetId: null,
    focusMode: "none",
    pipelineWidgetIds: null,
  });
  expect(flat.groups.length).toBe(0);
  expect(flat.widgets.length).toBe(3);
  expect(flat.edges.length).toBe(2);
  const aifR = flat.widgets.find((w) => w.id === "soc-i2s::AIF1 Playback")!;
  const hpR = flat.widgets.find((w) => w.id === "__ROOT__::Headphone")!;
  expect(hpR.x).toBeGreaterThan(aifR.x);

  // Top-to-bottom flow mode
  const { layout: flatDown } = await computeSchematicLayout(sampleSnapshot, {
    groupByChip: false,
    flowDirection: "DOWN",
    showPowerRails: false,
    activeOnly: true,
    showLearnedInactive: true,
    collapsedComponents: new Set(),
    focusComponent: null,
    focusWidgetId: null,
    focusMode: "none",
    pipelineWidgetIds: null,
  });
  const aifD = flatDown.widgets.find((w) => w.id === "soc-i2s::AIF1 Playback")!;
  const hpD = flatDown.widgets.find((w) => w.id === "__ROOT__::Headphone")!;
  expect(hpD.y).toBeGreaterThan(aifD.y);

  // Grouped mode creates 3 chip containers
  const { layout: grouped } = await computeSchematicLayout(sampleSnapshot, {
    groupByChip: true,
    showPowerRails: false,
    activeOnly: false,
    showLearnedInactive: true,
    collapsedComponents: new Set(),
    focusComponent: null,
    focusWidgetId: null,
    focusMode: "none",
    pipelineWidgetIds: null,
  });
  expect(grouped.groups.length).toBe(3);
  expect(grouped.widgets.length).toBe(3);

  // 1-Hop neighborhood around soc-i2s
  const { layout: hop1 } = await computeSchematicLayout(sampleSnapshot, {
    groupByChip: false,
    showPowerRails: false,
    activeOnly: false,
    showLearnedInactive: true,
    collapsedComponents: new Set(),
    focusComponent: "soc-i2s",
    focusWidgetId: null,
    focusMode: "1hop",
    pipelineWidgetIds: null,
  });
  expect(hop1.widgets.map((w) => w.id).sort()).toEqual([
    "codec.0::HP Mux",
    "soc-i2s::AIF1 Playback",
  ]);
});

test("ELK schematic layout handles 120-widget topology fast and reuses cached geometry", async () => {
  const widgets = [];
  const edges = [];
  const comps = ["soc-dsp", "codec-a", "amp-b"];
  for (let i = 0; i < 120; i++) {
    const comp = comps[Math.floor(i / 40)];
    widgets.push({
      id: `${comp}::W${i}`,
      component: comp,
      name: `W${i}`,
      power: i % 2 === 0,
      forced: false,
      in_count: 1,
      out_count: 1,
      stream_name: null,
      stream_active: false,
      reg: null,
      widget_type: "MIXER" as const,
      type_confidence: 0.9,
      flow_rank: 2,
      is_power_rail: false,
      raw_lines: [],
    });
    if (i > 0) {
      const prevComp = comps[Math.floor((i - 1) / 40)];
      edges.push({
        id: `e${i}`,
        src_id: `${prevComp}::W${i - 1}`,
        dst_id: `${comp}::W${i}`,
        src_component: prevComp,
        src_widget: `W${i - 1}`,
        dst_component: comp,
        dst_widget: `W${i}`,
        control_name: "static",
        state: "active" as const,
        is_static: true,
        is_dependency: false,
      });
    }
  }

  const largeSnap: CardSnapshot = {
    card_name: "LargeBoard",
    alsa_index: 0,
    timestamp_ms: 1,
    collector_mode: "dapmd",
    bias_levels: { "soc-dsp": "On", "codec-a": "On", "amp-b": "On" },
    widgets,
    edges,
    controls: [],
    bindings: [],
    streams: [],
    diagnostics: [],
  };

  const t0 = performance.now();
  const first = await computeSchematicLayout(largeSnap, {
    groupByChip: false,
    showPowerRails: true,
    activeOnly: false,
    showLearnedInactive: true,
    collapsedComponents: new Set(),
    focusComponent: null,
    focusWidgetId: null,
    focusMode: "none",
    pipelineWidgetIds: null,
  });
  const elapsed = performance.now() - t0;

  expect(first.layout.widgets.length).toBe(120);
  expect(elapsed).toBeLessThan(2000);

  const flipped: CardSnapshot = {
    ...largeSnap,
    widgets: largeSnap.widgets.map((w) => ({ ...w, power: !w.power })),
  };
  const t1 = performance.now();
  const second = await computeSchematicLayout(
    flipped,
    {
      groupByChip: false,
      showPowerRails: true,
      activeOnly: false,
      showLearnedInactive: true,
      collapsedComponents: new Set(),
      focusComponent: null,
      focusWidgetId: null,
      focusMode: "none",
      pipelineWidgetIds: null,
    },
    first.nextCache
  );
  const cacheElapsed = performance.now() - t1;
  expect(second.layout.widgets[5].x).toBe(first.layout.widgets[5].x);
  expect(second.layout.widgets[5].y).toBe(first.layout.widgets[5].y);
  expect(cacheElapsed).toBeLessThan(25);
});
