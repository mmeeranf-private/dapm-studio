// SPDX-License-Identifier: MIT
import React, { useMemo, useState } from "react";
import { Eye, EyeOff } from "lucide-react";
import type { FocusMode } from "../layout";
import { type AudioPipeline, discoverPipelines } from "../pipelines";
import type { CardSnapshot } from "../types";

export interface ComponentExplorerProps {
  width: number;
  snapshot: CardSnapshot;
  selectedComponent: string | null;
  focusComponent: string | null;
  focusMode: FocusMode;
  activePipelineId: string | null;
  collapsedComponents: Set<string>;
  onSelectPipeline: (pipeline: AudioPipeline | null) => void;
  onSelectComponent: (comp: string) => void;
  onFocusComponent: (comp: string | null, mode: FocusMode) => void;
  onToggleCollapse: (comp: string) => void;
}

export const ComponentExplorer: React.FC<ComponentExplorerProps> = ({
  width,
  snapshot,
  selectedComponent,
  focusComponent,
  focusMode,
  activePipelineId,
  collapsedComponents,
  onSelectPipeline,
  onSelectComponent,
  onFocusComponent,
  onToggleCollapse,
}) => {
  const [filter, setFilter] = useState("");
  const pipelines = useMemo(() => discoverPipelines(snapshot), [snapshot]);

  const stats = new Map<string, { total: number; on: number }>();
  for (const w of snapshot.widgets) {
    const s = stats.get(w.component) ?? { total: 0, on: 0 };
    s.total++;
    if (w.power) s.on++;
    stats.set(w.component, s);
  }

  const comps = Array.from(stats.entries())
    .sort((a, b) => b[1].on - a[1].on || a[0].localeCompare(b[0]))
    .filter(([comp]) => !filter.trim() || comp.toLowerCase().includes(filter.trim().toLowerCase()));

  return (
    <aside className="left-sidebar" style={{ width }}>
      <div className="panel-header">
        <span>Audio Pipelines ({pipelines.length})</span>
        {activePipelineId && (
          <button
            className="btn cyan"
            style={{ padding: "1px 6px", fontSize: 10 }}
            onClick={() => onSelectPipeline(null)}
          >
            All
          </button>
        )}
      </div>

      <div style={{ maxHeight: 165, overflowY: "auto", borderBottom: "1px solid var(--border)" }}>
        {pipelines.length === 0 ? (
          <div style={{ padding: "6px 8px", color: "#717787", fontSize: 10 }}>
            No active multi-node audio pipelines currently powered on.
          </div>
        ) : (
          pipelines.map((p) => {
            const isSel = activePipelineId === p.id;
            return (
              <div
                key={p.id}
                className={`comp-item ${isSel ? "selected" : ""}`}
                onClick={() => onSelectPipeline(isSel ? null : p)}
                title={p.label}
              >
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div className="comp-item-name" style={{ fontSize: 10, fontWeight: 600 }}>
                    {p.label}
                  </div>
                  <div style={{ fontSize: 9, color: "#34d399" }}>{p.sublabel}</div>
                </div>
              </div>
            );
          })
        )}
      </div>

      <div className="panel-header">
        <span>Components ({stats.size})</span>
        {focusMode !== "none" && (
          <button
            className="btn cyan"
            style={{ padding: "1px 6px", fontSize: 10 }}
            onClick={() => onFocusComponent(null, "none")}
          >
            Reset
          </button>
        )}
      </div>

      <div style={{ padding: 6, borderBottom: "1px solid var(--border)" }}>
        <input
          className="inp"
          style={{ width: "100%" }}
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          placeholder="Filter chips..."
        />
      </div>

      <div className="scroll-list">
        {comps.map(([comp, st]) => {
          const isSel = selectedComponent === comp;
          const isFocused = focusComponent === comp && focusMode !== "none";
          const isCollapsed = collapsedComponents.has(comp);
          const label = comp === "__ROOT__" ? "BOARD_PINS" : comp;
          return (
            <div
              key={comp}
              className={`comp-item ${isSel || isFocused ? "selected" : ""}`}
              onClick={() => onSelectComponent(comp)}
            >
              <div style={{ minWidth: 0, flex: 1 }}>
                <div className="comp-item-name" title={comp}>
                  {label}
                </div>
                <div style={{ fontSize: 10, color: st.on > 0 ? "#34d399" : "#717787" }}>
                  {st.on}/{st.total} ON · {snapshot.bias_levels[comp] ?? "?"}
                </div>
              </div>
              <div style={{ display: "flex", gap: 3 }}>
                <button
                  className={`btn ${isFocused ? "cyan" : ""}`}
                  style={{ padding: "2px 5px", fontSize: 10 }}
                  title="Isolate 1-hop neighborhood around this chip"
                  onClick={(e) => {
                    e.stopPropagation();
                    if (isFocused) onFocusComponent(null, "none");
                    else onFocusComponent(comp, "1hop");
                  }}
                >
                  1H
                </button>
                <button
                  className="btn"
                  style={{ padding: "2px 5px" }}
                  title={isCollapsed ? "Expand component" : "Collapse component"}
                  onClick={(e) => {
                    e.stopPropagation();
                    onToggleCollapse(comp);
                  }}
                >
                  {isCollapsed ? <EyeOff size={11} /> : <Eye size={11} />}
                </button>
              </div>
            </div>
          );
        })}
      </div>

      {snapshot.streams.length > 0 && (
        <div style={{ borderTop: "1px solid var(--border)", maxHeight: 130, overflowY: "auto" }}>
          <div className="panel-header">
            <span>PCM Streams ({snapshot.streams.length})</span>
          </div>
          <div style={{ padding: "4px 8px" }}>
            {snapshot.streams.map((st) => (
              <div
                key={`${st.direction}-${st.device}`}
                style={{
                  fontSize: 10,
                  fontFamily: "var(--font-mono)",
                  padding: "3px 0",
                  borderBottom: "1px solid rgba(47, 51, 61, 0.45)",
                  color: st.state === "RUNNING" ? "#34d399" : "#717787",
                }}
              >
                <div>
                  pcm{st.device}{st.direction[0]} · {st.state}
                </div>
                {st.rate && (
                  <div style={{ color: "#94a3b8" }}>
                    {st.rate}Hz {st.format ?? ""} {st.channels ? `${st.channels}ch` : ""}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </aside>
  );
};
