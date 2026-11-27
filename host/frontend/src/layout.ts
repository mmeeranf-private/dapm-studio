// SPDX-License-Identifier: MIT
import ELK, { type ElkExtendedEdge, type ElkNode, type ElkPort } from "elkjs/lib/elk.bundled.js";
import type {
  CardSnapshot,
  ControlBinding,
  ControlInfo,
  RouteEdgeData,
  WidgetNodeData,
} from "./types";

function createElkInstance() {
  if (typeof window !== "undefined" && typeof Worker !== "undefined") {
    try {
      return new ELK({
        workerUrl: "./elk-worker.min.js",
        workerFactory: (url) => new Worker(url || "./elk-worker.min.js"),
      });
    } catch {
      return new ELK();
    }
  }
  return new ELK();
}

const elk = createElkInstance();

export type FocusMode = "none" | "1hop" | "2hop" | "chain";

export interface LayoutOptions {
  groupByChip: boolean;
  flowDirection?: "RIGHT" | "DOWN";
  showPowerRails: boolean;
  activeOnly: boolean;
  showLearnedInactive: boolean;
  collapsedComponents: Set<string>;
  focusComponent: string | null;
  focusWidgetId: string | null;
  focusMode: FocusMode;
  pipelineWidgetIds: Set<string> | null;
}

export interface Point2D {
  x: number;
  y: number;
}

export interface LayoutGroup {
  id: string;
  component: string;
  biasLevel: string;
  totalCount: number;
  activeCount: number;
  collapsed: boolean;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface LayoutWidget {
  id: string;
  groupId: string;
  widget: WidgetNodeData;
  inlineControl: ControlInfo | null;
  inlineChannel: number | null;
  inPortYs: number[];
  outPortYs: number[];
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface LayoutEdge {
  id: string;
  srcId: string;
  dstId: string;
  edge: RouteEdgeData;
  aggregated: boolean;
  binding: ControlBinding | null;
  control: ControlInfo | null;
  points: Point2D[];
  junctions: Point2D[];
  labelPos: Point2D;
}

export interface SchematicLayout {
  groups: LayoutGroup[];
  widgets: LayoutWidget[];
  edges: LayoutEdge[];
  bounds: { minX: number; minY: number; maxX: number; maxY: number };
  signature: string;
}

const WIDGET_WIDTH = 156;
const COLLAPSED_WIDTH = 216;
const COLLAPSED_HEIGHT = 52;

export function estimateWidgetHeight(
  widget: WidgetNodeData,
  inPorts: number,
  outPorts: number
): number {
  const base = widget.stream_name ? 46 : 36;
  const maxPorts = Math.max(inPorts, outPorts, 1);
  return Math.max(base, maxPorts * 9 + 14);
}

function buildTopologySignature(
  widgets: WidgetNodeData[],
  edges: RouteEdgeData[],
  collapsed: Set<string>,
  groupByChip: boolean,
  flowDirection: "RIGHT" | "DOWN"
): string {
  const wSig = widgets
    .map((w) => w.id)
    .sort()
    .join(",");
  const eSig = edges
    .map((e) => e.id)
    .sort()
    .join(",");
  const cSig = Array.from(collapsed).sort().join(",");
  return `${groupByChip ? "G" : "F"}:${flowDirection}||${wSig}||${eSig}||${cSig}`;
}

function selectFocusWidgets(
  allWidgets: WidgetNodeData[],
  allEdges: RouteEdgeData[],
  opts: LayoutOptions
): Set<string> {
  const seeds: string[] = [];
  if (opts.focusWidgetId) {
    seeds.push(opts.focusWidgetId);
  } else if (opts.focusComponent) {
    for (const w of allWidgets) {
      if (w.component === opts.focusComponent) seeds.push(w.id);
    }
  }
  const keep = new Set<string>(seeds);
  if (seeds.length === 0) return keep;

  if (opts.focusMode === "chain") {
    const fwd = new Map<string, string[]>();
    const rev = new Map<string, string[]>();
    for (const e of allEdges) {
      (fwd.get(e.src_id) ?? fwd.set(e.src_id, []).get(e.src_id)!).push(e.dst_id);
      (rev.get(e.dst_id) ?? rev.set(e.dst_id, []).get(e.dst_id)!).push(e.src_id);
    }
    const walk = (adj: Map<string, string[]>) => {
      const q = [...seeds];
      const vis = new Set<string>(seeds);
      while (q.length > 0) {
        const cur = q.shift()!;
        for (const nxt of adj.get(cur) ?? []) {
          if (!vis.has(nxt)) {
            vis.add(nxt);
            keep.add(nxt);
            q.push(nxt);
          }
        }
      }
    };
    walk(fwd);
    walk(rev);
    return keep;
  }

  const hops = opts.focusMode === "2hop" ? 2 : 1;
  const adj = new Map<string, string[]>();
  for (const e of allEdges) {
    (adj.get(e.src_id) ?? adj.set(e.src_id, []).get(e.src_id)!).push(e.dst_id);
    (adj.get(e.dst_id) ?? adj.set(e.dst_id, []).get(e.dst_id)!).push(e.src_id);
  }
  let layer = [...seeds];
  for (let h = 0; h < hops; h++) {
    const nxtLayer: string[] = [];
    for (const id of layer) {
      for (const peer of adj.get(id) ?? []) {
        if (!keep.has(peer)) {
          keep.add(peer);
          nxtLayer.push(peer);
        }
      }
    }
    layer = nxtLayer;
  }
  return keep;
}

export interface CachedGeometry {
  signature: string;
  groups: Map<string, { x: number; y: number; width: number; height: number }>;
  widgets: Map<
    string,
    { x: number; y: number; width: number; height: number; inPortYs: number[]; outPortYs: number[] }
  >;
  edges: Map<string, { points: Point2D[]; junctions: Point2D[]; labelPos: Point2D }>;
  bounds: { minX: number; minY: number; maxX: number; maxY: number };
}

export async function computeSchematicLayout(
  snapshot: CardSnapshot,
  opts: LayoutOptions,
  cache?: CachedGeometry | null
): Promise<{ layout: SchematicLayout; nextCache: CachedGeometry }> {
  const ctlByName = new Map<string, ControlInfo>(snapshot.controls.map((c) => [c.name, c]));
  const bindingsByWidget = new Map<string, ControlBinding[]>();
  const bindingsByEdge = new Map<string, ControlBinding[]>();

  for (const b of snapshot.bindings) {
    if (b.widget_id) {
      const arr = bindingsByWidget.get(b.widget_id) ?? [];
      arr.push(b);
      bindingsByWidget.set(b.widget_id, arr);
    }
    if (b.edge_id) {
      const arr = bindingsByEdge.get(b.edge_id) ?? [];
      arr.push(b);
      bindingsByEdge.set(b.edge_id, arr);
    }
  }

  const inlineCtlForWidget = new Map<string, { ctl: ControlInfo; binding: ControlBinding }>();
  for (const w of snapshot.widgets) {
    const wBindings = bindingsByWidget.get(w.id) ?? [];
    let chosen: { ctl: ControlInfo; binding: ControlBinding } | null = null;
    for (const b of wBindings) {
      const ctl = ctlByName.get(b.control_name);
      if (!ctl) continue;
      if (ctl.ctl_type === "ENUM") {
        chosen = { ctl, binding: b };
        break;
      }
      if (ctl.ctl_type === "INT" && !chosen) {
        chosen = { ctl, binding: b };
      }
    }
    if (chosen) inlineCtlForWidget.set(w.id, chosen);
  }

  let candidateWidgets = snapshot.widgets.filter((w) => {
    if (!opts.showPowerRails && w.is_power_rail) return false;
    if (opts.activeOnly && !w.power) return false;
    if (opts.pipelineWidgetIds && !opts.pipelineWidgetIds.has(w.id)) return false;
    return true;
  });

  const candidateWidgetSet = new Set(candidateWidgets.map((w) => w.id));
  let candidateEdges = snapshot.edges.filter((e) => {
    if (!opts.showPowerRails && e.is_dependency) return false;
    if (!opts.showLearnedInactive && e.state === "learned_inactive") return false;
    if (!candidateWidgetSet.has(e.src_id) || !candidateWidgetSet.has(e.dst_id)) return false;
    if (opts.activeOnly && e.state !== "active") return false;
    return true;
  });

  if (opts.focusMode !== "none" && (opts.focusComponent || opts.focusWidgetId)) {
    const keepIds = selectFocusWidgets(candidateWidgets, candidateEdges, opts);
    candidateWidgets = candidateWidgets.filter((w) => keepIds.has(w.id));
    candidateEdges = candidateEdges.filter(
      (e) => keepIds.has(e.src_id) && keepIds.has(e.dst_id)
    );
  }

  const flowDir = opts.flowDirection ?? "RIGHT";
  const visibleWidgets = candidateWidgets;
  const visibleEdges = candidateEdges;
  const signature = buildTopologySignature(
    visibleWidgets,
    visibleEdges,
    opts.collapsedComponents,
    opts.groupByChip,
    flowDir
  );

  const byComponent = new Map<string, WidgetNodeData[]>();
  for (const w of visibleWidgets) {
    const list = byComponent.get(w.component) ?? [];
    list.push(w);
    byComponent.set(w.component, list);
  }

  const groupId = (comp: string) => `group::${comp}`;
  const mapEndpoint = (widgetId: string, comp: string): string =>
    opts.groupByChip && opts.collapsedComponents.has(comp) ? groupId(comp) : widgetId;

  const mappedEdges: Array<{
    id: string;
    src: string;
    dst: string;
    raw: RouteEdgeData;
    aggregated: boolean;
  }> = [];
  const aggSeen = new Set<string>();

  for (const edge of visibleEdges) {
    const src = mapEndpoint(edge.src_id, edge.src_component);
    const dst = mapEndpoint(edge.dst_id, edge.dst_component);
    if (src === dst) continue;
    const isAgg =
      opts.groupByChip &&
      (opts.collapsedComponents.has(edge.src_component) ||
        opts.collapsedComponents.has(edge.dst_component));
    if (isAgg) {
      const key = `${src}->${dst}`;
      if (aggSeen.has(key)) continue;
      aggSeen.add(key);
      mappedEdges.push({ id: `agg::${key}`, src, dst, raw: edge, aggregated: true });
    } else {
      mappedEdges.push({ id: edge.id, src, dst, raw: edge, aggregated: false });
    }
  }

  let geomCache: CachedGeometry;

  if (cache && cache.signature === signature) {
    geomCache = cache;
  } else {
    const inEdgeList = new Map<string, string[]>();
    const outEdgeList = new Map<string, string[]>();
    for (const e of mappedEdges) {
      (outEdgeList.get(e.src) ?? outEdgeList.set(e.src, []).get(e.src)!).push(e.id);
      (inEdgeList.get(e.dst) ?? inEdgeList.set(e.dst, []).get(e.dst)!).push(e.id);
    }

    const widgetPortCoords = new Map<string, { inYs: number[]; outYs: number[]; h: number }>();
    const edgeSrcPort = new Map<string, string>();
    const edgeDstPort = new Map<string, string>();

    const buildWidgetElkNode = (w: WidgetNodeData): ElkNode => {
      const ins = inEdgeList.get(w.id) ?? [];
      const outs = outEdgeList.get(w.id) ?? [];
      const h = estimateWidgetHeight(w, ins.length, outs.length);
      const ports: ElkPort[] = [];
      const inYs: number[] = [];
      const outYs: number[] = [];
      const isDown = flowDir === "DOWN";

      ins.forEach((eid, idx) => {
        const py = Math.round(((idx + 1) / (ins.length + 1)) * h);
        const px = Math.round(((idx + 1) / (ins.length + 1)) * WIDGET_WIDTH);
        const pid = `${w.id}::in::${idx}`;
        inYs.push(isDown ? 0 : py);
        edgeDstPort.set(eid, pid);
        ports.push({
          id: pid,
          x: isDown ? px : 0,
          y: isDown ? 0 : py,
          layoutOptions: { "elk.port.side": isDown ? "NORTH" : "WEST" },
        });
      });

      outs.forEach((eid, idx) => {
        const py = Math.round(((idx + 1) / (outs.length + 1)) * h);
        const px = Math.round(((idx + 1) / (outs.length + 1)) * WIDGET_WIDTH);
        const pid = `${w.id}::out::${idx}`;
        outYs.push(isDown ? h : py);
        edgeSrcPort.set(eid, pid);
        ports.push({
          id: pid,
          x: isDown ? px : WIDGET_WIDTH,
          y: isDown ? h : py,
          layoutOptions: { "elk.port.side": isDown ? "SOUTH" : "EAST" },
        });
      });

      widgetPortCoords.set(w.id, { inYs, outYs, h });
      return {
        id: w.id,
        width: WIDGET_WIDTH,
        height: h,
        ports,
        layoutOptions: { "elk.portConstraints": "FIXED_POS" },
      };
    };

    const elkChildren: ElkNode[] = [];
    if (opts.groupByChip) {
      for (const [comp, compWidgets] of byComponent.entries()) {
        const gId = groupId(comp);
        if (opts.collapsedComponents.has(comp)) {
          elkChildren.push({ id: gId, width: COLLAPSED_WIDTH, height: COLLAPSED_HEIGHT });
        } else {
          elkChildren.push({
            id: gId,
            layoutOptions: {
              "elk.padding": "[top=28,left=10,bottom=10,right=10]",
              "elk.spacing.nodeNode": "12",
              "elk.layered.spacing.nodeNodeBetweenLayers": "34",
              "elk.direction": flowDir,
            },
            children: compWidgets.map(buildWidgetElkNode),
          });
        }
      }
    } else {
      // Flat signal flow: compact layering without rigid chip box bloat
      for (const w of visibleWidgets) {
        elkChildren.push(buildWidgetElkNode(w));
      }
    }

    const elkEdges: ElkExtendedEdge[] = mappedEdges.map((e) => ({
      id: e.id,
      sources: [edgeSrcPort.get(e.id) ?? e.src],
      targets: [edgeDstPort.get(e.id) ?? e.dst],
    }));

    const rootOpts: Record<string, string> = {
      "elk.algorithm": "layered",
      "elk.direction": flowDir,
      "elk.edgeRouting": "ORTHOGONAL",
      "elk.spacing.nodeNode": "14",
      "elk.layered.spacing.nodeNodeBetweenLayers": "36",
      "elk.layered.nodePlacement.strategy": "NETWORK_SIMPLEX",
    };
    if (opts.groupByChip) {
      rootOpts["elk.hierarchyHandling"] = "INCLUDE_CHILDREN";
    }

    const laidOut = await elk.layout({
      id: "root",
      layoutOptions: rootOpts,
      children: elkChildren,
      edges: elkEdges,
    });

    const groupBoxes = new Map<string, { x: number; y: number; width: number; height: number }>();
    const widgetBoxes = new Map<
      string,
      { x: number; y: number; width: number; height: number; inPortYs: number[]; outPortYs: number[] }
    >();
    const edgePaths = new Map<string, { points: Point2D[]; junctions: Point2D[]; labelPos: Point2D }>();

    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;

    if (opts.groupByChip) {
      for (const g of laidOut.children ?? []) {
        const gx = g.x ?? 0;
        const gy = g.y ?? 0;
        const gw = g.width ?? COLLAPSED_WIDTH;
        const gh = g.height ?? COLLAPSED_HEIGHT;
        groupBoxes.set(g.id, { x: gx, y: gy, width: gw, height: gh });
        minX = Math.min(minX, gx);
        minY = Math.min(minY, gy);
        maxX = Math.max(maxX, gx + gw);
        maxY = Math.max(maxY, gy + gh);

        for (const child of g.children ?? []) {
          const cx = gx + (child.x ?? 0);
          const cy = gy + (child.y ?? 0);
          const cw = child.width ?? WIDGET_WIDTH;
          const ch = child.height ?? 38;
          const pinfo = widgetPortCoords.get(child.id);
          widgetBoxes.set(child.id, {
            x: cx,
            y: cy,
            width: cw,
            height: ch,
            inPortYs: pinfo?.inYs ?? [],
            outPortYs: pinfo?.outYs ?? [],
          });
        }
      }
    } else {
      for (const node of laidOut.children ?? []) {
        const cx = node.x ?? 0;
        const cy = node.y ?? 0;
        const cw = node.width ?? WIDGET_WIDTH;
        const ch = node.height ?? 38;
        const pinfo = widgetPortCoords.get(node.id);
        widgetBoxes.set(node.id, {
          x: cx,
          y: cy,
          width: cw,
          height: ch,
          inPortYs: pinfo?.inYs ?? [],
          outPortYs: pinfo?.outYs ?? [],
        });
        minX = Math.min(minX, cx);
        minY = Math.min(minY, cy);
        maxX = Math.max(maxX, cx + cw);
        maxY = Math.max(maxY, cy + ch);
      }
    }

    const collectElkEdges = (node: ElkNode, ox: number, oy: number) => {
      for (const ee of node.edges ?? []) {
        const containerId = (ee as unknown as { container?: string }).container;
        let exOff = ox;
        let eyOff = oy;
        if (containerId && containerId !== "root" && groupBoxes.has(containerId)) {
          const gb = groupBoxes.get(containerId)!;
          exOff = gb.x;
          eyOff = gb.y;
        }
        const pts: Point2D[] = [];
        for (const sec of ee.sections ?? []) {
          pts.push({ x: sec.startPoint.x + exOff, y: sec.startPoint.y + eyOff });
          for (const bp of sec.bendPoints ?? []) {
            pts.push({ x: bp.x + exOff, y: bp.y + eyOff });
          }
          pts.push({ x: sec.endPoint.x + exOff, y: sec.endPoint.y + eyOff });
        }
        const junctions = (ee.junctionPoints ?? []).map((jp) => ({
          x: jp.x + exOff,
          y: jp.y + eyOff,
        }));
        const labelPos =
          pts.length >= 2
            ? {
                x:
                  (pts[Math.floor((pts.length - 1) / 2)].x +
                    pts[Math.floor((pts.length - 1) / 2) + 1].x) /
                  2,
                y:
                  (pts[Math.floor((pts.length - 1) / 2)].y +
                    pts[Math.floor((pts.length - 1) / 2) + 1].y) /
                  2,
              }
            : { x: 0, y: 0 };
        edgePaths.set(ee.id, { points: pts, junctions, labelPos });
      }
      for (const ch of node.children ?? []) {
        const cx = ox + (ch.x ?? 0);
        const cy = oy + (ch.y ?? 0);
        if (ch.edges && ch.edges.length > 0) {
          collectElkEdges(ch, cx, cy);
        }
      }
    };
    collectElkEdges(laidOut, 0, 0);

    if (!Number.isFinite(minX)) {
      minX = 0;
      minY = 0;
      maxX = 800;
      maxY = 600;
    }

    geomCache = {
      signature,
      groups: groupBoxes,
      widgets: widgetBoxes,
      edges: edgePaths,
      bounds: { minX, minY, maxX, maxY },
    };
  }

  const groups: LayoutGroup[] = [];
  const widgetsOut: LayoutWidget[] = [];

  if (opts.groupByChip) {
    for (const [comp, compWidgets] of byComponent.entries()) {
      const gId = groupId(comp);
      const box = geomCache.groups.get(gId) ?? {
        x: 0,
        y: 0,
        width: COLLAPSED_WIDTH,
        height: COLLAPSED_HEIGHT,
      };
      const collapsed = opts.collapsedComponents.has(comp);
      groups.push({
        id: gId,
        component: comp,
        biasLevel: snapshot.bias_levels[comp] ?? "Unknown",
        totalCount: compWidgets.length,
        activeCount: compWidgets.filter((w) => w.power).length,
        collapsed,
        ...box,
      });

      if (!collapsed) {
        for (const w of compWidgets) {
          const wb = geomCache.widgets.get(w.id) ?? {
            x: box.x + 12,
            y: box.y + 30,
            width: WIDGET_WIDTH,
            height: 38,
            inPortYs: [],
            outPortYs: [],
          };
          const inline = inlineCtlForWidget.get(w.id) ?? null;
          widgetsOut.push({
            id: w.id,
            groupId: gId,
            widget: w,
            inlineControl: inline?.ctl ?? null,
            inlineChannel: inline?.binding.channel_index ?? null,
            ...wb,
          });
        }
      }
    }
  } else {
    for (const w of visibleWidgets) {
      const wb = geomCache.widgets.get(w.id) ?? {
        x: 0,
        y: 0,
        width: WIDGET_WIDTH,
        height: 38,
        inPortYs: [],
        outPortYs: [],
      };
      const inline = inlineCtlForWidget.get(w.id) ?? null;
      widgetsOut.push({
        id: w.id,
        groupId: groupId(w.component),
        widget: w,
        inlineControl: inline?.ctl ?? null,
        inlineChannel: inline?.binding.channel_index ?? null,
        ...wb,
      });
    }
  }

  const widgetBoxMap = new Map(widgetsOut.map((w) => [w.id, w]));
  const groupBoxMap = new Map(groups.map((g) => [g.id, g]));

  const edgesOut: LayoutEdge[] = mappedEdges.map((m) => {
    const cachedEdge = geomCache.edges.get(m.id);
    let points = cachedEdge?.points ?? [];
    const junctions = cachedEdge?.junctions ?? [];
    let labelPos = cachedEdge?.labelPos ?? { x: 0, y: 0 };

    if (points.length < 2) {
      const sb = widgetBoxMap.get(m.src) ?? groupBoxMap.get(m.src);
      const tb = widgetBoxMap.get(m.dst) ?? groupBoxMap.get(m.dst);
      if (sb && tb) {
        if (opts.flowDirection === "DOWN") {
          const sx = sb.x + sb.width / 2;
          const sy = sb.y + sb.height;
          const tx = tb.x + tb.width / 2;
          const ty = tb.y;
          const my = (sy + ty) / 2;
          points = [
            { x: sx, y: sy },
            { x: sx, y: my },
            { x: tx, y: my },
            { x: tx, y: ty },
          ];
          labelPos = { x: (sx + tx) / 2, y: my };
        } else {
          const sx = sb.x + sb.width;
          const sy = sb.y + sb.height / 2;
          const tx = tb.x;
          const ty = tb.y + tb.height / 2;
          const mx = (sx + tx) / 2;
          points = [
            { x: sx, y: sy },
            { x: mx, y: sy },
            { x: mx, y: ty },
            { x: tx, y: ty },
          ];
          labelPos = { x: mx, y: (sy + ty) / 2 };
        }
      }
    }

    const eBindings = bindingsByEdge.get(m.raw.id) ?? [];
    const primaryBinding = eBindings[0] ?? null;
    const boundCtl = primaryBinding ? ctlByName.get(primaryBinding.control_name) ?? null : null;

    return {
      id: m.id,
      srcId: m.src,
      dstId: m.dst,
      edge: m.raw,
      aggregated: m.aggregated,
      binding: primaryBinding,
      control: boundCtl,
      points,
      junctions,
      labelPos,
    };
  });

  return {
    layout: {
      groups,
      widgets: widgetsOut,
      edges: edgesOut,
      bounds: geomCache.bounds,
      signature,
    },
    nextCache: geomCache,
  };
}
