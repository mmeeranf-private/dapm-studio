// SPDX-License-Identifier: MIT
import { expect, test } from "bun:test";
import {
  bezierControlPoints,
  computeNeighbors,
  computeTransitiveTrace,
  hitTestLayout,
  pointToSegmentDist,
} from "../src/canvas/geometry";
import type { SchematicLayout } from "../src/layout";
import type { RouteEdgeData, WidgetNodeData } from "../src/types";

function makeWidget(id: string, component: string, name: string, power = true): WidgetNodeData {
  return {
    id,
    component,
    name,
    power,
    forced: false,
    in_count: 1,
    out_count: 1,
    stream_name: null,
    stream_active: false,
    reg: null,
    widget_type: "MIXER",
    type_confidence: 0.9,
    flow_rank: 2,
    is_power_rail: false,
    raw_lines: [],
  };
}

function makeEdge(srcId: string, dstId: string, state: "active" | "connected" = "active"): RouteEdgeData {
  const [sc, sw] = srcId.split("::");
  const [dc, dw] = dstId.split("::");
  return {
    id: `${srcId}--[static]-->${dstId}`,
    src_id: srcId,
    dst_id: dstId,
    src_component: sc,
    src_widget: sw,
    dst_component: dc,
    dst_widget: dw,
    control_name: "static",
    state,
    is_static: true,
    is_dependency: false,
  };
}

const mockLayout: SchematicLayout = {
  groups: [
    {
      id: "g_c0",
      component: "codec.0",
      biasLevel: "On",
      totalCount: 2,
      activeCount: 2,
      collapsed: false,
      x: 10,
      y: 10,
      width: 400,
      height: 120,
    },
  ],
  widgets: [
    {
      id: "codec.0::A",
      groupId: "g_c0",
      widget: makeWidget("codec.0::A", "codec.0", "A"),
      inlineControl: null,
      inlineChannel: null,
      inPortYs: [20],
      outPortYs: [20],
      x: 20,
      y: 40,
      width: 150,
      height: 40,
    },
    {
      id: "codec.0::B",
      groupId: "g_c0",
      widget: makeWidget("codec.0::B", "codec.0", "B"),
      inlineControl: null,
      inlineChannel: null,
      inPortYs: [20],
      outPortYs: [20],
      x: 250,
      y: 40,
      width: 150,
      height: 40,
    },
  ],
  edges: [
    {
      id: "e_ab",
      srcId: "codec.0::A",
      dstId: "codec.0::B",
      edge: makeEdge("codec.0::A", "codec.0::B"),
      aggregated: false,
      binding: null,
      control: null,
      points: [
        { x: 170, y: 60 },
        { x: 250, y: 60 },
      ],
      junctions: [],
      labelPos: { x: 210, y: 60 },
    },
  ],
  bounds: { minX: 10, minY: 10, maxX: 410, maxY: 130 },
  signature: "test",
};

test("pointToSegmentDist & bezierControlPoints geometry", () => {
  expect(pointToSegmentDist(5, 3, 0, 0, 10, 0)).toBeCloseTo(3);
  expect(pointToSegmentDist(15, 0, 0, 0, 10, 0)).toBeCloseTo(5);

  const right = bezierControlPoints({ x: 0, y: 10 }, { x: 100, y: 50 }, "RIGHT");
  expect(right.c1.x).toBeGreaterThan(0);
  expect(right.c1.y).toBe(10);
  expect(right.c2.x).toBeLessThan(100);
  expect(right.c2.y).toBe(50);

  const down = bezierControlPoints({ x: 10, y: 0 }, { x: 50, y: 100 }, "DOWN");
  expect(down.c1.x).toBe(10);
  expect(down.c1.y).toBeGreaterThan(0);
  expect(down.c2.x).toBe(50);
  expect(down.c2.y).toBeLessThan(100);
});

test("hitTestLayout detects widgets, wires, group headers, and empty canvas", () => {
  const hitW = hitTestLayout(mockLayout, 60, 55, 1.0, "bezier", "RIGHT");
  expect(hitW.widget?.id).toBe("codec.0::A");

  const hitE = hitTestLayout(mockLayout, 210, 60, 1.0, "bezier", "RIGHT");
  expect(hitE.edge?.id).toBe("e_ab");

  const hitG = hitTestLayout(mockLayout, 25, 20, 1.0, "bezier", "RIGHT");
  expect(hitG.group?.component).toBe("codec.0");

  const hitEmpty = hitTestLayout(mockLayout, 900, 900, 1.0, "ortho", "RIGHT");
  expect(hitEmpty.widget).toBeNull();
  expect(hitEmpty.edge).toBeNull();
  expect(hitEmpty.group).toBeNull();
});

test("computeTransitiveTrace and computeNeighbors traverse signal paths cleanly", () => {
  const trace = computeTransitiveTrace("codec.0::A", mockLayout.edges);
  expect(Array.from(trace.nodes).sort()).toEqual(["codec.0::A", "codec.0::B"]);
  expect(Array.from(trace.edges)).toEqual(["e_ab"]);

  const nA = computeNeighbors("codec.0::A", mockLayout.edges);
  expect(nA.upstream).toEqual([]);
  expect(nA.downstream).toEqual([{ id: "codec.0::B", label: "B", active: true }]);

  const nB = computeNeighbors("codec.0::B", mockLayout.edges);
  expect(nB.upstream).toEqual([{ id: "codec.0::A", label: "A", active: true }]);
  expect(nB.downstream).toEqual([]);
});
