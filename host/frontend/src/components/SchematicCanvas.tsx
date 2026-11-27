// SPDX-License-Identifier: MIT
import React, { useCallback, useEffect, useRef, useState } from "react";
import type { FocusMode, LayoutEdge, LayoutGroup, LayoutWidget, SchematicLayout } from "../layout";
import type { ControlInfo } from "../types";
import { formatControlDb } from "../utils";
import { DebouncedSlider } from "./DebouncedSlider";

export interface HoverInfo {
  text: string;
  wx: number;
  wy: number;
}

export interface SchematicCanvasProps {
  layout: SchematicLayout;
  readOnly: boolean;
  showEdgeLabels: boolean;
  wireStyle: "bezier" | "ortho";
  flowDirection: "RIGHT" | "DOWN";
  searchQuery: string;
  selectedWidgetId: string | null;
  selectedEdgeId: string | null;
  selectedComponent: string | null;
  pathWidgetIds: Set<string>;
  pathEdgeIds: Set<string>;
  blockerWidgetIds: Set<string>;
  focusWidgetRequest: { id: string; seq: number } | null;
  fitRequestSeq: number;
  resetZoomSeq: number;
  onHoverStatus: (info: HoverInfo) => void;
  onSelectWidget: (id: string | null) => void;
  onSelectEdge: (id: string | null) => void;
  onSelectComponent: (comp: string | null) => void;
  onToggleCollapse: (comp: string) => void;
  onIsolateWidget: (widgetId: string, mode: FocusMode) => void;
  onSetTracerEndpoint: (role: "src" | "dst", widgetId: string) => void;
  onSetControl: (name: string, numid: number | null, values: Array<string | number | boolean>) => void;
}

interface Camera {
  x: number;
  y: number;
  scale: number;
}

interface ContextMenuState {
  x: number;
  y: number;
  widgetId: string;
  widgetName: string;
}

function shortCompName(comp: string): string {
  if (comp === "__ROOT__") return "PIN";
  return comp.split(".")[0].replace(/-codec$/i, "");
}

function pointToSegmentDist(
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

function computeTransitiveTrace(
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

function drawWidgetShape(
  ctx: CanvasRenderingContext2D,
  lw: LayoutWidget,
  fill: string,
  stroke: string,
  lineWidth: number
) {
  const { x, y, width: w, height: h } = lw;
  const wt = lw.widget.widget_type;

  ctx.fillStyle = fill;
  ctx.strokeStyle = stroke;
  ctx.lineWidth = lineWidth;

  if (wt === "MUX") {
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + w, y + 4);
    ctx.lineTo(x + w, y + h - 4);
    ctx.lineTo(x, y + h);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    return;
  }

  if (wt === "AIF_IN" || wt === "AIF_OUT") {
    const tip = 7;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + w - tip, y);
    ctx.lineTo(x + w, y + h / 2);
    ctx.lineTo(x + w - tip, y + h);
    ctx.lineTo(x, y + h);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    return;
  }

  ctx.beginPath();
  ctx.roundRect(x, y, w, h, 3);
  ctx.fill();
  ctx.stroke();
}

export const SchematicCanvas: React.FC<SchematicCanvasProps> = ({
  layout,
  readOnly,
  showEdgeLabels,
  wireStyle,
  flowDirection,
  searchQuery,
  selectedWidgetId,
  selectedEdgeId,
  selectedComponent,
  pathWidgetIds,
  pathEdgeIds,
  blockerWidgetIds,
  focusWidgetRequest,
  fitRequestSeq,
  resetZoomSeq,
  onHoverStatus,
  onSelectWidget,
  onSelectEdge,
  onSelectComponent,
  onToggleCollapse,
  onIsolateWidget,
  onSetTracerEndpoint,
  onSetControl,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const camRef = useRef<Camera>({ x: 30, y: 30, scale: 0.9 });
  const dragRef = useRef<{
    mode: "none" | "pan" | "minimap";
    moved: boolean;
    startX: number;
    startY: number;
    camX: number;
    camY: number;
  }>({
    mode: "none",
    moved: false,
    startX: 0,
    startY: 0,
    camX: 0,
    camY: 0,
  });
  const hoverRef = useRef<{ widgetId: string | null; edgeId: string | null }>({
    widgetId: null,
    edgeId: null,
  });
  const minimapRectRef = useRef<{ x: number; y: number; w: number; h: number; scale: number; ox: number; oy: number } | null>(null);
  const rafRef = useRef<number | null>(null);
  const lastSigRef = useRef<string>("");
  const [ctxMenu, setCtxMenu] = useState<ContextMenuState | null>(null);

  const fitToBounds = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const { minX, minY, maxX, maxY } = layout.bounds;
    const bw = Math.max(100, maxX - minX);
    const bh = Math.max(100, maxY - minY);
    const pad = 44;
    const scale = Math.max(
      0.15,
      Math.min(1.25, Math.min((rect.width - pad * 2) / bw, (rect.height - pad * 2) / bh))
    );
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;
    camRef.current = {
      scale,
      x: rect.width / 2 - cx * scale,
      y: rect.height / 2 - cy * scale,
    };
  }, [layout.bounds]);

  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const targetW = Math.max(1, Math.floor(rect.width * dpr));
    const targetH = Math.max(1, Math.floor(rect.height * dpr));
    if (canvas.width !== targetW || canvas.height !== targetH) {
      canvas.width = targetW;
      canvas.height = targetH;
    }

    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const cam = camRef.current;
    const vw = rect.width;
    const vh = rect.height;
    const viewMinX = -cam.x / cam.scale - 60;
    const viewMinY = -cam.y / cam.scale - 60;
    const viewMaxX = (vw - cam.x) / cam.scale + 60;
    const viewMaxY = (vh - cam.y) / cam.scale + 60;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = "#141519";
    ctx.fillRect(0, 0, vw, vh);

    ctx.translate(cam.x, cam.y);
    ctx.scale(cam.scale, cam.scale);

    const lodSubtext = cam.scale >= 0.7;
    const lodExtra = cam.scale >= 1.15;
    const lodText = cam.scale >= 0.34;
    const q = searchQuery.trim().toLowerCase();

    const traceSeed = hoverRef.current.widgetId ?? selectedWidgetId;
    const trace = traceSeed ? computeTransitiveTrace(traceSeed, layout.edges) : null;

    // 1. Optional Chip Group Containers (only when groupByChip is enabled)
    for (const g of layout.groups) {
      if (g.x + g.width < viewMinX || g.x > viewMaxX || g.y + g.height < viewMinY || g.y > viewMaxY) {
        continue;
      }
      const isSelectedComp = selectedComponent === g.component;
      ctx.fillStyle = g.collapsed ? "#1c1f27" : "rgba(25, 27, 34, 0.85)";
      ctx.strokeStyle = isSelectedComp ? "#38bdf8" : "#2f3440";
      ctx.lineWidth = isSelectedComp ? 1.8 / cam.scale : 1 / cam.scale;
      ctx.fillRect(g.x, g.y, g.width, g.height);
      ctx.strokeRect(g.x, g.y, g.width, g.height);

      const hdrH = g.collapsed ? g.height : 22;
      ctx.fillStyle = "#20232c";
      ctx.fillRect(g.x, g.y, g.width, hdrH);

      if (lodText || g.collapsed) {
        ctx.font = "600 10px JetBrains Mono, monospace";
        ctx.fillStyle = "#d4d7df";
        ctx.textBaseline = "middle";
        const label = g.component === "__ROOT__" ? "BOARD_PINS" : g.component;
        const maxChars = Math.max(8, Math.floor((g.width - 78) / 6.2));
        const clipped = label.length > maxChars ? `${label.slice(0, maxChars - 1)}…` : label;
        ctx.fillText(clipped, g.x + 7, g.y + (g.collapsed ? 15 : 11));

        const statText = `${g.activeCount}/${g.totalCount}`;
        ctx.font = "600 9px JetBrains Mono, monospace";
        ctx.fillStyle = g.activeCount > 0 ? "#34d399" : "#717787";
        const sw = ctx.measureText(statText).width;
        ctx.fillText(statText, g.x + g.width - sw - 7, g.y + (g.collapsed ? 15 : 11));
      }

      if (g.collapsed && lodText) {
        ctx.font = "500 10px JetBrains Mono, monospace";
        ctx.fillStyle = "#7b8190";
        ctx.fillText(`[${g.totalCount} widgets]`, g.x + 7, g.y + 37);
      }
    }

    // 2. Smooth Bezier or Orthogonal Wires
    for (const le of layout.edges) {
      if (le.points.length < 2) continue;
      const p0 = le.points[0];
      const pEnd = le.points[le.points.length - 1];

      const isPath = pathEdgeIds.has(le.id);
      const isHover = hoverRef.current.edgeId === le.id;
      const isTrace = trace ? trace.edges.has(le.id) : false;
      const isSelected = selectedEdgeId === le.id;

      let color = "#4d7bb8";
      let width = 1.25;
      let dashed: number[] = [];

      if (isPath || isSelected || isHover) {
        color = "#38bdf8";
        width = 2.4;
      } else if (le.edge.is_dependency) {
        color = le.edge.state === "active" ? "#eab308" : "#6b5514";
        dashed = [4, 4];
      } else if (le.edge.state === "active") {
        color = "#34d399";
        width = 1.9;
      } else if (le.edge.state === "learned_inactive") {
        color = "#4b5563";
        dashed = [4, 4];
      }

      ctx.save();
      ctx.strokeStyle = color;
      ctx.lineWidth = isTrace && !isHover ? Math.max(width, 2.1) : width;
      ctx.setLineDash(dashed);
      if (trace && !isTrace && !isPath && !isHover && !isSelected) {
        ctx.globalAlpha = 0.14;
      } else if (!isTrace && le.edge.state === "connected") {
        ctx.globalAlpha = 0.65;
      }

      ctx.beginPath();
      ctx.moveTo(p0.x, p0.y);
      if (wireStyle === "bezier") {
        if (flowDirection === "DOWN") {
          const dy = Math.max(20, Math.abs(pEnd.y - p0.y) * 0.48);
          ctx.bezierCurveTo(p0.x, p0.y + dy, pEnd.x, pEnd.y - dy, pEnd.x, pEnd.y);
        } else {
          const dx = Math.max(20, Math.abs(pEnd.x - p0.x) * 0.48);
          ctx.bezierCurveTo(p0.x + dx, p0.y, pEnd.x - dx, pEnd.y, pEnd.x, pEnd.y);
        }
      } else {
        for (let i = 1; i < le.points.length; i++) {
          ctx.lineTo(le.points[i].x, le.points[i].y);
        }
      }
      ctx.stroke();

      // Clean arrowhead at destination port
      ctx.setLineDash([]);
      ctx.fillStyle = color;
      const pPrev =
        wireStyle === "bezier"
          ? flowDirection === "DOWN"
            ? { x: pEnd.x, y: pEnd.y - 16 }
            : { x: pEnd.x - 16, y: pEnd.y }
          : le.points[le.points.length - 2];
      const ang = Math.atan2(pEnd.y - pPrev.y, pEnd.x - pPrev.x);
      ctx.beginPath();
      ctx.moveTo(pEnd.x, pEnd.y);
      ctx.lineTo(pEnd.x - 5.5 * Math.cos(ang - 0.4), pEnd.y - 5.5 * Math.sin(ang - 0.4));
      ctx.lineTo(pEnd.x - 5.5 * Math.cos(ang + 0.4), pEnd.y - 5.5 * Math.sin(ang + 0.4));
      ctx.closePath();
      ctx.fill();

      // Only draw edge control badges if user turned Wire Tags ON or hovered/selected
      if (!le.aggregated && !le.edge.is_static && (showEdgeLabels || isHover || isSelected)) {
        const lxMid = wireStyle === "bezier" ? (p0.x + pEnd.x) / 2 : le.labelPos.x;
        const lyMid = wireStyle === "bezier" ? (p0.y + pEnd.y) / 2 : le.labelPos.y;
        const ch = le.binding?.channel_index ?? 0;
        const boolState =
          le.control?.ctl_type === "BOOL" ? (le.control.values[ch] ? "ON" : "OFF") : null;
        const txt = boolState ? `${le.edge.control_name}:${boolState}` : le.edge.control_name;
        ctx.font = "600 9px JetBrains Mono, monospace";
        const tw = ctx.measureText(txt).width + 8;
        const lx = lxMid - tw / 2;
        const ly = lyMid - 7;
        ctx.fillStyle = boolState === "ON" ? "#112b22" : boolState === "OFF" ? "#33161a" : "#181a20";
        ctx.strokeStyle = boolState === "ON" ? "#34d399" : boolState === "OFF" ? "#f87171" : "#3a404e";
        ctx.lineWidth = 1;
        ctx.fillRect(lx, ly, tw, 14);
        ctx.strokeRect(lx, ly, tw, 14);
        ctx.fillStyle = boolState === "ON" ? "#6ee7b7" : boolState === "OFF" ? "#fca5a5" : "#d4d7df";
        ctx.textBaseline = "middle";
        ctx.fillText(txt, lx + 4, ly + 7);
      }
      ctx.restore();
    }

    // 3. Clean, Uncluttered Schematic Nodes
    for (const lw of layout.widgets) {
      if (
        lw.x + lw.width < viewMinX ||
        lw.x > viewMaxX ||
        lw.y + lw.height < viewMinY ||
        lw.y > viewMaxY
      ) {
        continue;
      }

      const w = lw.widget;
      const isSelected = selectedWidgetId === w.id;
      const isBlocker = blockerWidgetIds.has(w.id);
      const isPath = pathWidgetIds.has(w.id);
      const isTrace = trace ? trace.nodes.has(w.id) : false;
      const matchesSearch =
        !q ||
        w.name.toLowerCase().includes(q) ||
        w.component.toLowerCase().includes(q) ||
        (w.reg?.raw ?? "").toLowerCase().includes(q);

      ctx.save();
      if ((q && !matchesSearch) || (trace && !isTrace && !isSelected && !isPath)) {
        ctx.globalAlpha = 0.16;
      }

      const fill = w.power ? "#182420" : "#1c1f26";
      let stroke = w.power ? "#34d399" : "#353b48";
      if (isBlocker) stroke = "#f87171";
      else if (isSelected || isPath) stroke = "#38bdf8";
      else if (w.is_power_rail) stroke = w.power ? "#eab308" : "#61501c";

      drawWidgetShape(ctx, lw, fill, stroke, isSelected || isBlocker ? 2 : 1.15);

      // Left power indicator stripe
      ctx.fillStyle = isBlocker
        ? "#f87171"
        : w.power
        ? w.is_power_rail
          ? "#eab308"
          : "#34d399"
        : "#4b5263";
      ctx.fillRect(lw.x + 2, lw.y + 4, 3, lw.height - 8);

      // Port terminal dots (only when flowing horizontally; vertical ports sit cleanly on top/bottom)
      if (flowDirection === "RIGHT") {
        ctx.fillStyle = "#8b909e";
        for (const py of lw.inPortYs) {
          ctx.fillRect(lw.x - 2, lw.y + py - 1.5, 3, 3);
        }
        for (const py of lw.outPortYs) {
          ctx.fillRect(lw.x + lw.width - 1, lw.y + py - 1.5, 3, 3);
        }
      }

      if (lodText) {
        // Large crisp primary label (easy to scan!)
        ctx.font = "600 11px Inter, sans-serif";
        ctx.fillStyle = w.power ? "#f3f4f6" : "#a1a7b5";
        ctx.textBaseline = "middle";
        const yTitle = lodSubtext ? lw.y + 13 : lw.y + lw.height / 2;
        const maxTitle = 21;
        const wTitle = w.name.length > maxTitle ? `${w.name.slice(0, maxTitle - 1)}…` : w.name;
        ctx.fillText(wTitle, lw.x + 9, yTitle);
      }

      if (lodSubtext) {
        // Subtle 1-line subtitle: chip shortname + type (plus reg only when zoomed >= 1.15)
        ctx.font = "500 9px JetBrains Mono, monospace";
        ctx.fillStyle = "#7c8291";
        ctx.textBaseline = "middle";
        let sub = `${shortCompName(w.component)} · ${w.widget_type}`;
        if (lodExtra && w.reg?.reg_hex) {
          sub += ` · ${w.reg.reg_hex}`;
        }
        ctx.fillText(sub.slice(0, 26), lw.x + 9, lw.y + lw.height - 10);
      }

      ctx.restore();
    }

    // 4. Radar Minimap (only when graph is wider/taller than viewport)
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const graphW = (layout.bounds.maxX - layout.bounds.minX) * cam.scale;
    const graphH = (layout.bounds.maxY - layout.bounds.minY) * cam.scale;
    if ((graphW > vw * 1.1 || graphH > vh * 1.1) && vw > 340 && vh > 240 && layout.widgets.length > 0) {
      const mw = 148;
      const mh = 88;
      const mx = vw - mw - 10;
      const my = vh - mh - 10;
      const { minX, minY, maxX, maxY } = layout.bounds;
      const bw = Math.max(100, maxX - minX);
      const bh = Math.max(100, maxY - minY);
      const mScale = Math.min((mw - 10) / bw, (mh - 10) / bh);
      const mOx = mx + (mw - bw * mScale) / 2 - minX * mScale;
      const mOy = my + (mh - bh * mScale) / 2 - minY * mScale;
      minimapRectRef.current = { x: mx, y: my, w: mw, h: mh, scale: mScale, ox: mOx, oy: mOy };

      ctx.fillStyle = "rgba(22, 24, 29, 0.9)";
      ctx.strokeStyle = "#353945";
      ctx.lineWidth = 1;
      ctx.fillRect(mx, my, mw, mh);
      ctx.strokeRect(mx, my, mw, mh);

      for (const lw of layout.widgets) {
        ctx.fillStyle = lw.widget.power ? "#34d399" : "#64748b";
        ctx.fillRect(mOx + lw.x * mScale, mOy + lw.y * mScale, Math.max(2, lw.width * mScale), Math.max(1.5, lw.height * mScale));
      }
      const vx0 = Math.max(mx, mOx + (-cam.x / cam.scale) * mScale);
      const vy0 = Math.max(my, mOy + (-cam.y / cam.scale) * mScale);
      const vx1 = Math.min(mx + mw, mOx + ((vw - cam.x) / cam.scale) * mScale);
      const vy1 = Math.min(my + mh, mOy + ((vh - cam.y) / cam.scale) * mScale);
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 1.2;
      ctx.strokeRect(vx0, vy0, Math.max(4, vx1 - vx0), Math.max(4, vy1 - vy0));
    } else {
      minimapRectRef.current = null;
    }
  }, [
    layout,
    showEdgeLabels,
    wireStyle,
    flowDirection,
    searchQuery,
    selectedWidgetId,
    selectedEdgeId,
    selectedComponent,
    pathWidgetIds,
    pathEdgeIds,
    blockerWidgetIds,
  ]);

  const scheduleDraw = useCallback(() => {
    if (rafRef.current !== null) return;
    rafRef.current = window.requestAnimationFrame(() => {
      rafRef.current = null;
      draw();
    });
  }, [draw]);

  // Fit automatically when layout topology signature changes (e.g. switching pipelines or presets)
  useEffect(() => {
    if (layout.signature && layout.signature !== lastSigRef.current) {
      lastSigRef.current = layout.signature;
      fitToBounds();
    }
    scheduleDraw();
  }, [layout, fitToBounds, scheduleDraw]);

  useEffect(() => {
    if (fitRequestSeq > 0) {
      fitToBounds();
      scheduleDraw();
    }
  }, [fitRequestSeq, fitToBounds, scheduleDraw]);

  useEffect(() => {
    if (resetZoomSeq > 0) {
      const canvas = canvasRef.current;
      if (canvas) {
        const rect = canvas.getBoundingClientRect();
        const cx = (layout.bounds.minX + layout.bounds.maxX) / 2;
        const cy = (layout.bounds.minY + layout.bounds.maxY) / 2;
        camRef.current = { scale: 1.0, x: rect.width / 2 - cx, y: rect.height / 2 - cy };
        scheduleDraw();
      }
    }
  }, [resetZoomSeq, layout.bounds, scheduleDraw]);

  useEffect(() => {
    if (!focusWidgetRequest) return;
    const lw = layout.widgets.find((w) => w.id === focusWidgetRequest.id);
    const canvas = canvasRef.current;
    if (!lw || !canvas) return;
    const rect = canvas.getBoundingClientRect();
    const scale = Math.max(camRef.current.scale, 0.95);
    camRef.current = {
      scale,
      x: rect.width / 2 - (lw.x + lw.width / 2) * scale,
      y: rect.height / 2 - (lw.y + lw.height / 2) * scale,
    };
    scheduleDraw();
  }, [focusWidgetRequest, layout.widgets, scheduleDraw]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ro = new ResizeObserver(() => scheduleDraw());
    ro.observe(canvas);
    return () => ro.disconnect();
  }, [scheduleDraw]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const onWheel = (ev: WheelEvent) => {
      ev.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const sx = ev.clientX - rect.left;
      const sy = ev.clientY - rect.top;
      const cam = camRef.current;

      if (ev.shiftKey) {
        cam.x -= ev.deltaY;
        cam.y -= ev.deltaX;
      } else {
        const factor = Math.exp(-ev.deltaY * 0.0018);
        const nextScale = Math.max(0.12, Math.min(3.0, cam.scale * factor));
        const wx = (sx - cam.x) / cam.scale;
        const wy = (sy - cam.y) / cam.scale;
        cam.scale = nextScale;
        cam.x = sx - wx * nextScale;
        cam.y = sy - wy * nextScale;
      }
      const wx = Math.round((sx - cam.x) / cam.scale);
      const wy = Math.round((sy - cam.y) / cam.scale);
      onHoverStatus({ text: `ZOOM ${Math.round(cam.scale * 100)}%`, wx, wy });
      scheduleDraw();
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  }, [scheduleDraw, onHoverStatus]);

  const hitTest = useCallback(
    (clientX: number, clientY: number): { widget: LayoutWidget | null; edge: LayoutEdge | null; group: LayoutGroup | null } => {
      const canvas = canvasRef.current;
      if (!canvas) return { widget: null, edge: null, group: null };
      const rect = canvas.getBoundingClientRect();
      const wx = (clientX - rect.left - camRef.current.x) / camRef.current.scale;
      const wy = (clientY - rect.top - camRef.current.y) / camRef.current.scale;

      for (let i = layout.widgets.length - 1; i >= 0; i--) {
        const w = layout.widgets[i];
        if (wx >= w.x && wx <= w.x + w.width && wy >= w.y && wy <= w.y + w.height) {
          return { widget: w, edge: null, group: null };
        }
      }

      const tol = 8 / camRef.current.scale;
      for (const le of layout.edges) {
        if (wireStyle === "bezier" && le.points.length >= 2) {
          const p0 = le.points[0];
          const pEnd = le.points[le.points.length - 1];
          const isDown = flowDirection === "DOWN";
          const c1x = isDown ? p0.x : p0.x + Math.max(20, Math.abs(pEnd.x - p0.x) * 0.48);
          const c1y = isDown ? p0.y + Math.max(20, Math.abs(pEnd.y - p0.y) * 0.48) : p0.y;
          const c2x = isDown ? pEnd.x : pEnd.x - Math.max(20, Math.abs(pEnd.x - p0.x) * 0.48);
          const c2y = isDown ? pEnd.y - Math.max(20, Math.abs(pEnd.y - p0.y) * 0.48) : pEnd.y;
          let prev = p0;
          for (let s = 1; s <= 10; s++) {
            const t = s / 10;
            const mt = 1 - t;
            const cur = {
              x: mt * mt * mt * p0.x + 3 * mt * mt * t * c1x + 3 * mt * t * t * c2x + t * t * t * pEnd.x,
              y: mt * mt * mt * p0.y + 3 * mt * mt * t * c1y + 3 * mt * t * t * c2y + t * t * t * pEnd.y,
            };
            if (pointToSegmentDist(wx, wy, prev.x, prev.y, cur.x, cur.y) <= tol) {
              return { widget: null, edge: le, group: null };
            }
            prev = cur;
          }
        } else {
          for (let i = 0; i + 1 < le.points.length; i++) {
            if (
              pointToSegmentDist(wx, wy, le.points[i].x, le.points[i].y, le.points[i + 1].x, le.points[i + 1].y) <=
              tol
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
    },
    [layout, wireStyle, flowDirection]
  );

  const panToMinimapPoint = useCallback(
    (clientX: number, clientY: number) => {
      const canvas = canvasRef.current;
      const mm = minimapRectRef.current;
      if (!canvas || !mm) return;
      const rect = canvas.getBoundingClientRect();
      const sx = clientX - rect.left;
      const sy = clientY - rect.top;
      const wx = (sx - mm.ox) / mm.scale;
      const wy = (sy - mm.oy) / mm.scale;
      camRef.current.x = rect.width / 2 - wx * camRef.current.scale;
      camRef.current.y = rect.height / 2 - wy * camRef.current.scale;
      scheduleDraw();
    },
    [scheduleDraw]
  );

  const selectedLayoutWidget = selectedWidgetId
    ? layout.widgets.find((w) => w.id === selectedWidgetId) ?? null
    : null;
  const selectedInlineCtl: ControlInfo | null = selectedLayoutWidget?.inlineControl ?? null;

  // Step-by-step Traversal Breadcrumb neighbors for selected widget
  const upstreamNeighbors = selectedWidgetId
    ? layout.edges
        .filter((e) => e.dstId === selectedWidgetId)
        .map((e) => ({ id: e.srcId, label: e.edge.src_widget, active: e.edge.state === "active" }))
    : [];
  const downstreamNeighbors = selectedWidgetId
    ? layout.edges
        .filter((e) => e.srcId === selectedWidgetId)
        .map((e) => ({ id: e.dstId, label: e.edge.dst_widget, active: e.edge.state === "active" }))
    : [];

  return (
    <div className="canvas-wrap" onClick={() => ctxMenu && setCtxMenu(null)}>
      <canvas
        ref={canvasRef}
        className="schematic-canvas"
        onContextMenu={(ev) => {
          ev.preventDefault();
          const hit = hitTest(ev.clientX, ev.clientY);
          if (hit.widget) {
            setCtxMenu({
              x: ev.clientX,
              y: ev.clientY,
              widgetId: hit.widget.id,
              widgetName: hit.widget.widget.name,
            });
          } else {
            setCtxMenu(null);
          }
        }}
        onMouseDown={(ev) => {
          if (ev.button !== 0) return;
          setCtxMenu(null);
          const canvas = canvasRef.current;
          const mm = minimapRectRef.current;
          if (canvas && mm) {
            const rect = canvas.getBoundingClientRect();
            const sx = ev.clientX - rect.left;
            const sy = ev.clientY - rect.top;
            if (sx >= mm.x && sx <= mm.x + mm.w && sy >= mm.y && sy <= mm.y + mm.h) {
              dragRef.current = {
                mode: "minimap",
                moved: true,
                startX: ev.clientX,
                startY: ev.clientY,
                camX: camRef.current.x,
                camY: camRef.current.y,
              };
              panToMinimapPoint(ev.clientX, ev.clientY);
              return;
            }
          }
          dragRef.current = {
            mode: "pan",
            moved: false,
            startX: ev.clientX,
            startY: ev.clientY,
            camX: camRef.current.x,
            camY: camRef.current.y,
          };
        }}
        onMouseMove={(ev) => {
          if (dragRef.current.mode === "minimap") {
            panToMinimapPoint(ev.clientX, ev.clientY);
            return;
          }
          if (dragRef.current.mode === "pan") {
            const dx = ev.clientX - dragRef.current.startX;
            const dy = ev.clientY - dragRef.current.startY;
            if (Math.hypot(dx, dy) > 3) dragRef.current.moved = true;
            camRef.current.x = dragRef.current.camX + dx;
            camRef.current.y = dragRef.current.camY + dy;
            scheduleDraw();
            return;
          }
          const canvas = canvasRef.current;
          if (canvas) {
            const rect = canvas.getBoundingClientRect();
            const wx = Math.round((ev.clientX - rect.left - camRef.current.x) / camRef.current.scale);
            const wy = Math.round((ev.clientY - rect.top - camRef.current.y) / camRef.current.scale);
            const hit = hitTest(ev.clientX, ev.clientY);
            const nextW = hit.widget?.id ?? null;
            const nextE = hit.edge?.id ?? null;
            const summary = hit.widget
              ? `[${hit.widget.widget.widget_type}] ${hit.widget.widget.component}::${hit.widget.widget.name} (${hit.widget.widget.power ? "ON" : "OFF"})${hit.widget.widget.reg?.reg_hex ? ` · ${hit.widget.widget.reg.reg_hex}&${hit.widget.widget.reg.mask ?? "?"}` : ""}`
              : hit.edge
              ? `WIRE ${hit.edge.edge.src_widget} -> ${hit.edge.edge.dst_widget} [${hit.edge.edge.control_name}]`
              : hit.group
              ? `CHIP ${hit.group.component} (${hit.group.activeCount}/${hit.group.totalCount} ON)`
              : `ZOOM ${Math.round(camRef.current.scale * 100)}%`;
            onHoverStatus({ text: summary, wx, wy });

            if (hoverRef.current.widgetId !== nextW || hoverRef.current.edgeId !== nextE) {
              hoverRef.current = { widgetId: nextW, edgeId: nextE };
              scheduleDraw();
            }
          }
        }}
        onMouseUp={(ev) => {
          const prevMode = dragRef.current.mode;
          const wasMoved = dragRef.current.moved;
          dragRef.current.mode = "none";
          if (prevMode !== "pan" || wasMoved) return;
          const hit = hitTest(ev.clientX, ev.clientY);
          if (hit.widget) {
            onSelectWidget(hit.widget.id);
          } else if (hit.edge) {
            onSelectEdge(hit.edge.id);
          } else if (hit.group) {
            onSelectComponent(hit.group.component);
          } else {
            onSelectWidget(null);
            onSelectEdge(null);
            onSelectComponent(null);
          }
        }}
        onDoubleClick={(ev) => {
          const hit = hitTest(ev.clientX, ev.clientY);
          if (hit.group) {
            onToggleCollapse(hit.group.component);
          } else if (hit.edge && !readOnly && hit.edge.control?.ctl_type === "BOOL" && hit.edge.control.is_writable) {
            const ctl = hit.edge.control;
            const ch = hit.edge.binding?.channel_index ?? 0;
            const nextVals = [...ctl.values];
            nextVals[ch] = !Boolean(nextVals[ch]);
            onSetControl(ctl.name, ctl.numid, nextVals);
          } else if (hit.widget && !readOnly && hit.widget.inlineControl?.ctl_type === "ENUM") {
            const ctl = hit.widget.inlineControl;
            if (ctl.is_writable && ctl.items.length > 1) {
              const cur = String(ctl.values[0] ?? "");
              const idx = ctl.items.indexOf(cur);
              const nxt = ctl.items[(idx + 1) % ctl.items.length];
              onSetControl(ctl.name, ctl.numid, [nxt]);
            }
          }
        }}
      />

      {/* Step-by-Step Signal Traversal Bar when a widget is selected */}
      {selectedLayoutWidget && (
        <div
          style={{
            position: "absolute",
            top: 8,
            left: "50%",
            transform: "translateX(-50%)",
            zIndex: 20,
            display: "flex",
            alignItems: "center",
            gap: 6,
            background: "rgba(27, 29, 35, 0.96)",
            border: "1px solid var(--border-hi)",
            borderRadius: 4,
            padding: "4px 8px",
            fontFamily: "var(--font-mono)",
            fontSize: 10,
            maxWidth: "90%",
            overflowX: "auto",
          }}
        >
          {upstreamNeighbors.slice(0, 3).map((n) => (
            <button
              key={`in-${n.id}`}
              className="btn"
              style={{ padding: "2px 6px", fontSize: 10, borderColor: n.active ? "#34d399" : undefined }}
              onClick={() => onSelectWidget(n.id)}
              title={`Jump upstream to ${n.id}`}
            >
              ← {n.label}
            </button>
          ))}
          {upstreamNeighbors.length > 3 && <span style={{ color: "#8b909e" }}>+{upstreamNeighbors.length - 3}</span>}

          <span className="badge live" style={{ fontSize: 10 }}>
            {selectedLayoutWidget.widget.name}
          </span>

          {downstreamNeighbors.slice(0, 3).map((n) => (
            <button
              key={`out-${n.id}`}
              className="btn"
              style={{ padding: "2px 6px", fontSize: 10, borderColor: n.active ? "#34d399" : undefined }}
              onClick={() => onSelectWidget(n.id)}
              title={`Jump downstream to ${n.id}`}
            >
              {n.label} →
            </button>
          ))}
          {downstreamNeighbors.length > 3 && <span style={{ color: "#8b909e" }}>+{downstreamNeighbors.length - 3}</span>}
        </div>
      )}

      {selectedLayoutWidget && selectedInlineCtl && (
        <div className="quick-ctl-popover">
          <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4, fontSize: 11 }}>
            <strong style={{ fontFamily: "var(--font-mono)" }}>{selectedLayoutWidget.widget.name}</strong>
            <span style={{ color: "#8b909e", fontSize: 10 }}>{selectedInlineCtl.name}</span>
          </div>
          {selectedInlineCtl.ctl_type === "ENUM" && (
            <select
              className="inp"
              style={{ width: "100%" }}
              disabled={readOnly || !selectedInlineCtl.is_writable}
              value={String(selectedInlineCtl.values[selectedLayoutWidget.inlineChannel ?? 0] ?? "")}
              onChange={(e) => onSetControl(selectedInlineCtl.name, selectedInlineCtl.numid, [e.target.value])}
            >
              {selectedInlineCtl.items.map((it) => (
                <option key={it} value={it}>
                  {it}
                </option>
              ))}
            </select>
          )}
          {selectedInlineCtl.ctl_type === "INT" && (
            <div>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 10, color: "#8b909e", marginBottom: 2, fontFamily: "var(--font-mono)" }}>
                <span>GAIN / VAL</span>
                <span>
                  {formatControlDb(
                    selectedInlineCtl,
                    Number(selectedInlineCtl.values[selectedLayoutWidget.inlineChannel ?? 0] ?? 0)
                  )}
                </span>
              </div>
              <DebouncedSlider
                disabled={readOnly || !selectedInlineCtl.is_writable}
                min={selectedInlineCtl.min_val ?? 0}
                max={selectedInlineCtl.max_val ?? 100}
                step={selectedInlineCtl.step && selectedInlineCtl.step > 0 ? selectedInlineCtl.step : 1}
                value={Number(selectedInlineCtl.values[selectedLayoutWidget.inlineChannel ?? 0] ?? 0)}
                onCommit={(val) => {
                  const ch = selectedLayoutWidget.inlineChannel ?? 0;
                  const next = [...selectedInlineCtl.values];
                  next[ch] = val;
                  onSetControl(selectedInlineCtl.name, selectedInlineCtl.numid, next);
                }}
              />
            </div>
          )}
        </div>
      )}

      {ctxMenu && (
        <div className="ctx-menu" style={{ left: ctxMenu.x, top: ctxMenu.y }}>
          <div style={{ padding: "4px 10px", color: "#8b909e", fontSize: 10, borderBottom: "1px solid var(--border)" }}>
            {ctxMenu.widgetName}
          </div>
          <div
            className="ctx-item"
            onClick={() => {
              onIsolateWidget(ctxMenu.widgetId, "chain");
              setCtxMenu(null);
            }}
          >
            <span>Isolate Signal Chain</span>
            <span style={{ color: "#8b909e" }}>T</span>
          </div>
          <div
            className="ctx-item"
            onClick={() => {
              onIsolateWidget(ctxMenu.widgetId, "1hop");
              setCtxMenu(null);
            }}
          >
            <span>Isolate 1-Hop</span>
          </div>
          <div
            className="ctx-item"
            onClick={() => {
              onIsolateWidget(ctxMenu.widgetId, "2hop");
              setCtxMenu(null);
            }}
          >
            <span>Isolate 2-Hop</span>
          </div>
          <div className="ctx-sep" />
          <div
            className="ctx-item"
            onClick={() => {
              onSetTracerEndpoint("src", ctxMenu.widgetId);
              setCtxMenu(null);
            }}
          >
            <span>Set Tracer Source</span>
          </div>
          <div
            className="ctx-item"
            onClick={() => {
              onSetTracerEndpoint("dst", ctxMenu.widgetId);
              setCtxMenu(null);
            }}
          >
            <span>Set Tracer Sink</span>
          </div>
          <div className="ctx-sep" />
          <div
            className="ctx-item"
            onClick={() => {
              navigator.clipboard?.writeText(ctxMenu.widgetId);
              setCtxMenu(null);
            }}
          >
            <span>Copy Widget ID</span>
          </div>
        </div>
      )}
    </div>
  );
};
