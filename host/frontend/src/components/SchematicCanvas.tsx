// SPDX-License-Identifier: MIT
import React, { useCallback, useEffect, useRef, useState } from "react";
import { computeNeighbors, hitTestLayout } from "../canvas/geometry";
import { type CameraState, type MinimapRect, renderSchematicScene } from "../canvas/renderer";
import type { FocusMode, SchematicLayout } from "../layout";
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
  changedWidgetIds?: Set<string>;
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

interface ContextMenuState {
  x: number;
  y: number;
  widgetId: string;
  widgetName: string;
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
  changedWidgetIds,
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
  const camRef = useRef<CameraState>({ x: 30, y: 30, scale: 0.9 });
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
  const minimapRectRef = useRef<MinimapRect | null>(null);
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

    minimapRectRef.current = renderSchematicScene(ctx, {
      vw: rect.width,
      vh: rect.height,
      dpr,
      cam: camRef.current,
      layout,
      hoverWidgetId: hoverRef.current.widgetId,
      hoverEdgeId: hoverRef.current.edgeId,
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
    });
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
    changedWidgetIds,
  ]);

  const scheduleDraw = useCallback(() => {
    if (rafRef.current !== null) return;
    rafRef.current = window.requestAnimationFrame(() => {
      rafRef.current = null;
      draw();
    });
  }, [draw]);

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
    (clientX: number, clientY: number) => {
      const canvas = canvasRef.current;
      if (!canvas) return { widget: null, edge: null, group: null };
      const rect = canvas.getBoundingClientRect();
      const wx = (clientX - rect.left - camRef.current.x) / camRef.current.scale;
      const wy = (clientY - rect.top - camRef.current.y) / camRef.current.scale;
      return hitTestLayout(layout, wx, wy, camRef.current.scale, wireStyle, flowDirection);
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
  const { upstream: upstreamNeighbors, downstream: downstreamNeighbors } = computeNeighbors(
    selectedWidgetId,
    layout.edges
  );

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
