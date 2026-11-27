// SPDX-License-Identifier: MIT
import type { CardSnapshot, RouteEdgeData, WidgetNodeData } from "./types";

export interface AudioPipeline {
  id: string;
  label: string;
  sublabel: string;
  activeWidgetCount: number;
  totalWidgetCount: number;
  activeWidgetIds: string[];
  allWidgetIds: string[];
}

function formatEndpointList(widgets: WidgetNodeData[]): string[] {
  const names = Array.from(new Set(widgets.map((w) => w.name)));
  if (names.length <= 2) return names;
  return [names[0], `${names[1]} (+${names.length - 2})`];
}

function summarizeEndpoints(widgets: WidgetNodeData[], edges: RouteEdgeData[]): { sources: string[]; sinks: string[] } {
  const idSet = new Set(widgets.map((w) => w.id));
  const inDeg = new Map<string, number>();
  const outDeg = new Map<string, number>();
  for (const w of widgets) {
    inDeg.set(w.id, 0);
    outDeg.set(w.id, 0);
  }
  for (const e of edges) {
    if (idSet.has(e.src_id) && idSet.has(e.dst_id)) {
      outDeg.set(e.src_id, (outDeg.get(e.src_id) ?? 0) + 1);
      inDeg.set(e.dst_id, (inDeg.get(e.dst_id) ?? 0) + 1);
    }
  }

  const isSourceEndpoint = (w: WidgetNodeData) =>
    w.widget_type === "INPUT_PIN" || w.widget_type === "AIF_IN" || w.stream_name !== null;
  const isSinkEndpoint = (w: WidgetNodeData) =>
    w.widget_type === "OUTPUT_PIN" || w.widget_type === "AIF_OUT" || w.stream_name !== null;

  const rankEndpoint = (w: WidgetNodeData, primaryPinType: "INPUT_PIN" | "OUTPUT_PIN") => {
    const streamRank = w.stream_name ? 0 : 1;
    const typeRank = w.widget_type === primaryPinType ? 0 : w.widget_type.startsWith("AIF_") ? 1 : 2;
    return streamRank * 10 + typeRank;
  };

  let zeroIn = widgets.filter((w) => (inDeg.get(w.id) ?? 0) === 0);
  const realZeroIn = zeroIn.filter(isSourceEndpoint);
  if (realZeroIn.length > 0) {
    zeroIn = realZeroIn;
  } else if (zeroIn.length === 0) {
    zeroIn = widgets.filter((w) => w.widget_type === "INPUT_PIN" || w.widget_type === "AIF_IN");
  }
  zeroIn.sort(
    (a, b) => rankEndpoint(a, "INPUT_PIN") - rankEndpoint(b, "INPUT_PIN") || a.name.localeCompare(b.name)
  );

  let zeroOut = widgets.filter((w) => (outDeg.get(w.id) ?? 0) === 0);
  const realZeroOut = zeroOut.filter(isSinkEndpoint);
  if (realZeroOut.length > 0) {
    zeroOut = realZeroOut;
  } else if (zeroOut.length === 0) {
    zeroOut = widgets.filter((w) => w.widget_type === "OUTPUT_PIN" || w.widget_type === "AIF_OUT");
  }
  zeroOut.sort(
    (a, b) => rankEndpoint(a, "OUTPUT_PIN") - rankEndpoint(b, "OUTPUT_PIN") || a.name.localeCompare(b.name)
  );

  return {
    sources: formatEndpointList(zeroIn),
    sinks: formatEndpointList(zeroOut),
  };
}

export function discoverPipelines(snapshot: CardSnapshot): AudioPipeline[] {
  const audioWidgets = snapshot.widgets.filter((w) => !w.is_power_rail);
  const widgetMap = new Map(audioWidgets.map((w) => [w.id, w]));
  const audioEdges = snapshot.edges.filter(
    (e) => !e.is_dependency && widgetMap.has(e.src_id) && widgetMap.has(e.dst_id)
  );

  // Build weakly connected islands over active nodes first so each active stream/chain becomes its own clean pipeline
  const activeWidgets = audioWidgets.filter((w) => w.power);
  const activeSet = new Set(activeWidgets.map((w) => w.id));
  const activeAdj = new Map<string, string[]>();
  for (const e of audioEdges) {
    if (!activeSet.has(e.src_id) || !activeSet.has(e.dst_id)) continue;
    (activeAdj.get(e.src_id) ?? activeAdj.set(e.src_id, []).get(e.src_id)!).push(e.dst_id);
    (activeAdj.get(e.dst_id) ?? activeAdj.set(e.dst_id, []).get(e.dst_id)!).push(e.src_id);
  }

  // Also map full-graph adjacency to optionally show connected inactive mux/branch alternatives
  const fullAdj = new Map<string, string[]>();
  for (const e of audioEdges) {
    (fullAdj.get(e.src_id) ?? fullAdj.set(e.src_id, []).get(e.src_id)!).push(e.dst_id);
    (fullAdj.get(e.dst_id) ?? fullAdj.set(e.dst_id, []).get(e.dst_id)!).push(e.src_id);
  }

  const visited = new Set<string>();
  const pipelines: AudioPipeline[] = [];

  for (const w of activeWidgets) {
    if (visited.has(w.id)) continue;
    const compIds: string[] = [];
    const q = [w.id];
    visited.add(w.id);
    while (q.length > 0) {
      const cur = q.shift()!;
      compIds.push(cur);
      for (const nxt of activeAdj.get(cur) ?? []) {
        if (!visited.has(nxt)) {
          visited.add(nxt);
          q.push(nxt);
        }
      }
    }

    if (compIds.length < 2) continue;

    // Expand 1 step in full graph to include immediate alternate routes if user wants them
    const fullIds = new Set<string>(compIds);
    const fq = [...compIds];
    const fvis = new Set<string>(compIds);
    while (fq.length > 0) {
      const cur = fq.shift()!;
      for (const nxt of fullAdj.get(cur) ?? []) {
        if (!fvis.has(nxt)) {
          fvis.add(nxt);
          fullIds.add(nxt);
          fq.push(nxt);
        }
      }
    }

    const compWidgets = compIds.map((id) => widgetMap.get(id)!).filter(Boolean);
    const { sources, sinks } = summarizeEndpoints(compWidgets, audioEdges);
    const srcText = sources.length > 0 ? sources.join(", ") : compWidgets[0].name;
    const dstText = sinks.length > 0 ? sinks.join(", ") : compWidgets[compWidgets.length - 1].name;
    const label = srcText === dstText ? srcText : `${srcText} → ${dstText}`;
    const chipCount = new Set(compWidgets.map((cw) => cw.component)).size;

    pipelines.push({
      id: `pipe_${pipelines.length}`,
      label,
      sublabel: `${compIds.length} active · ${chipCount} chip${chipCount === 1 ? "" : "s"}`,
      activeWidgetCount: compIds.length,
      totalWidgetCount: fullIds.size,
      activeWidgetIds: compIds,
      allWidgetIds: Array.from(fullIds),
    });
  }

  return pipelines.sort((a, b) => b.activeWidgetCount - a.activeWidgetCount);
}
