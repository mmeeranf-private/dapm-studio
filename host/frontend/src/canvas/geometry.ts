// SPDX-License-Identifier: MIT
import type { LayoutEdge, LayoutGroup, LayoutWidget, Point2D, SchematicLayout } from "../layout";

export interface HitResult {
  widget: LayoutWidget | null;
  edge: LayoutEdge | null;
  group: LayoutGroup | null;
}

export interface NeighborRef {
  id: string;
  label: string;
  active: boolean;
}

export function pointToSegmentDist(
  px: number,
  py: number,
  ax: number,
  ay: number,
  bx: number,
  by: number
): number {
  const dx = bx - ax;
  const dy = by - ay;
  const lenSq = dx * dx + dy * dy;
  if (lenSq === 0) return Math.hypot(px - ax, py - ay);
  const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / lenSq));
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
}

export function bezierControlPoints(
  p0: Point2D,
  pEnd: Point2D,
  flowDirection: "RIGHT" | "DOWN"
): { c1: Point2D; c2: Point2D } {
  if (flowDirection === "DOWN") {
    const dy = Math.max(20, Math.abs(pEnd.y - p0.y) * 0.48);
    return {
      c1: { x: p0.x, y: p0.y + dy },
      c2: { x: pEnd.x, y: pEnd.y - dy },
    };
  }
  const dx = Math.max(20, Math.abs(pEnd.x - p0.x) * 0.48);
  return {
    c1: { x: p0.x + dx, y: p0.y },
    c2: { x: pEnd.x - dx, y: pEnd.y },
  };
}

export function computeTransitiveTrace(
  seedWidgetId: string,
  edges: LayoutEdge[]
): { nodes: Set<string>; edges: Set<string> } {
  const nodes = new Set<string>([seedWidgetId]);
  const tracedEdges = new Set<string>();
  const fwd = new Map<string, LayoutEdge[]>();
  const rev = new Map<string, LayoutEdge[]>();
  for (const e of edges) {
    (fwd.get(e.srcId) ?? fwd.set(e.srcId, []).get(e.srcId)!).push(e);
    (rev.get(e.dstId) ?? rev.set(e.dstId, []).get(e.dstId)!).push(e);
  }
  const walk = (adj: Map<string, LayoutEdge[]>, dir: "src" | "dst") => {
    const q = [seedWidgetId];
    const vis = new Set<string>([seedWidgetId]);
    while (q.length > 0) {
      const cur = q.shift()!;
      for (const e of adj.get(cur) ?? []) {
        tracedEdges.add(e.id);
        const nxt = dir === "dst" ? e.dstId : e.srcId;
        if (!vis.has(nxt)) {
          vis.add(nxt);
          nodes.add(nxt);
          q.push(nxt);
        }
      }
    }
  };
  walk(fwd, "dst");
  walk(rev, "src");
  return { nodes, edges: tracedEdges };
}

export function computeNeighbors(
  selectedWidgetId: string | null,
  edges: LayoutEdge[]
): { upstream: NeighborRef[]; downstream: NeighborRef[] } {
  if (!selectedWidgetId) return { upstream: [], downstream: [] };
  const upstream: NeighborRef[] = [];
  const downstream: NeighborRef[] = [];
  for (const e of edges) {
    if (e.dstId === selectedWidgetId) {
      upstream.push({ id: e.srcId, label: e.edge.src_widget, active: e.edge.state === "active" });
    }
    if (e.srcId === selectedWidgetId) {
      downstream.push({ id: e.dstId, label: e.edge.dst_widget, active: e.edge.state === "active" });
    }
  }
  return { upstream, downstream };
}

export function hitTestLayout(
  layout: SchematicLayout,
  wx: number,
  wy: number,
  scale: number,
  wireStyle: "bezier" | "ortho",
  flowDirection: "RIGHT" | "DOWN"
): HitResult {
  for (let i = layout.widgets.length - 1; i >= 0; i--) {
    const w = layout.widgets[i];
    if (wx >= w.x && wx <= w.x + w.width && wy >= w.y && wy <= w.y + w.height) {
      return { widget: w, edge: null, group: null };
    }
  }

  const tol = 8 / Math.max(scale, 0.05);
  for (const le of layout.edges) {
    if (wireStyle === "bezier" && le.points.length >= 2) {
      const p0 = le.points[0];
      const pEnd = le.points[le.points.length - 1];
      const { c1, c2 } = bezierControlPoints(p0, pEnd, flowDirection);
      let prev = p0;
      for (let s = 1; s <= 10; s++) {
        const t = s / 10;
        const mt = 1 - t;
        const cur = {
          x: mt * mt * mt * p0.x + 3 * mt * mt * t * c1.x + 3 * mt * t * t * c2.x + t * t * t * pEnd.x,
          y: mt * mt * mt * p0.y + 3 * mt * mt * t * c1.y + 3 * mt * t * t * c2.y + t * t * t * pEnd.y,
        };
        if (pointToSegmentDist(wx, wy, prev.x, prev.y, cur.x, cur.y) <= tol) {
          return { widget: null, edge: le, group: null };
        }
        prev = cur;
      }
    } else {
      for (let i = 0; i + 1 < le.points.length; i++) {
        if (
          pointToSegmentDist(wx, wy, le.points[i].x, le.points[i].y, le.points[i + 1].x, le.points[i + 1].y) <= tol
        ) {
          return { widget: null, edge: le, group: null };
        }
      }
    }
  }

  for (let i = layout.groups.length - 1; i >= 0; i--) {
    const g = layout.groups[i];
    const hdrH = g.collapsed ? g.height : 24;
    if (wx >= g.x && wx <= g.x + g.width && wy >= g.y && wy <= g.y + hdrH) {
      return { widget: null, edge: null, group: g };
    }
  }

  return { widget: null, edge: null, group: null };
}
