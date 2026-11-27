// SPDX-License-Identifier: MIT
import type { LayoutWidget, SchematicLayout } from "../layout";
import { bezierControlPoints, computeTransitiveTrace } from "./geometry";

export interface CameraState {
  x: number;
  y: number;
  scale: number;
}

export interface MinimapRect {
  x: number;
  y: number;
  w: number;
  h: number;
  scale: number;
  ox: number;
  oy: number;
}

export interface RenderParams {
  vw: number;
  vh: number;
  dpr: number;
  cam: CameraState;
  layout: SchematicLayout;
  hoverWidgetId: string | null;
  hoverEdgeId: string | null;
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
  changedWidgetIds?: Set<string>;
}

export function shortCompName(comp: string): string {
  if (comp === "__ROOT__") return "PIN";
  return comp.split(".")[0].replace(/-codec$/i, "");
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

export function renderSchematicScene(
  ctx: CanvasRenderingContext2D,
  params: RenderParams
): MinimapRect | null {
  const {
    vw,
    vh,
    dpr,
    cam,
    layout,
    hoverWidgetId,
    hoverEdgeId,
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
    changedWidgetIds,
  } = params;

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

  const traceSeed = hoverWidgetId ?? selectedWidgetId;
  const trace = traceSeed ? computeTransitiveTrace(traceSeed, layout.edges) : null;

  // 1. Optional Chip Group Containers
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
    const isHover = hoverEdgeId === le.id;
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
      const { c1, c2 } = bezierControlPoints(p0, pEnd, flowDirection);
      ctx.bezierCurveTo(c1.x, c1.y, c2.x, c2.y, pEnd.x, pEnd.y);
    } else {
      for (let i = 1; i < le.points.length; i++) {
        ctx.lineTo(le.points[i].x, le.points[i].y);
      }
    }
    ctx.stroke();

    // Destination arrowhead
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

  // 3. Clean Schematic Nodes
  for (const lw of layout.widgets) {
    if (lw.x + lw.width < viewMinX || lw.x > viewMaxX || lw.y + lw.height < viewMinY || lw.y > viewMaxY) {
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

    if (changedWidgetIds?.has(w.id)) {
      ctx.save();
      ctx.strokeStyle = "#22d3ee";
      ctx.lineWidth = 1.75;
      ctx.setLineDash([4, 3]);
      ctx.strokeRect(lw.x - 3, lw.y - 3, lw.width + 6, lw.height + 6);
      ctx.restore();
    }

    ctx.fillStyle = isBlocker
      ? "#f87171"
      : w.power
      ? w.is_power_rail
        ? "#eab308"
        : "#34d399"
      : "#4b5263";
    ctx.fillRect(lw.x + 2, lw.y + 4, 3, lw.height - 8);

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
      ctx.font = "600 11px Inter, sans-serif";
      ctx.fillStyle = w.power ? "#f3f4f6" : "#a1a7b5";
      ctx.textBaseline = "middle";
      const yTitle = lodSubtext ? lw.y + 13 : lw.y + lw.height / 2;
      const maxTitle = 21;
      const wTitle = w.name.length > maxTitle ? `${w.name.slice(0, maxTitle - 1)}…` : w.name;
      ctx.fillText(wTitle, lw.x + 9, yTitle);
    }

    if (lodSubtext) {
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

  // 4. Radar Minimap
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

    ctx.fillStyle = "rgba(22, 24, 29, 0.9)";
    ctx.strokeStyle = "#353945";
    ctx.lineWidth = 1;
    ctx.fillRect(mx, my, mw, mh);
    ctx.strokeRect(mx, my, mw, mh);

    for (const lw of layout.widgets) {
      ctx.fillStyle = lw.widget.power ? "#34d399" : "#64748b";
      ctx.fillRect(
        mOx + lw.x * mScale,
        mOy + lw.y * mScale,
        Math.max(2, lw.width * mScale),
        Math.max(1.5, lw.height * mScale)
      );
    }
    const vx0 = Math.max(mx, mOx + (-cam.x / cam.scale) * mScale);
    const vy0 = Math.max(my, mOy + (-cam.y / cam.scale) * mScale);
    const vx1 = Math.min(mx + mw, mOx + ((vw - cam.x) / cam.scale) * mScale);
    const vy1 = Math.min(my + mh, mOy + ((vh - cam.y) / cam.scale) * mScale);
    ctx.strokeStyle = "#38bdf8";
    ctx.lineWidth = 1.2;
    ctx.strokeRect(vx0, vy0, Math.max(4, vx1 - vx0), Math.max(4, vy1 - vy0));
    return { x: mx, y: my, w: mw, h: mh, scale: mScale, ox: mOx, oy: mOy };
  }
  return null;
}
