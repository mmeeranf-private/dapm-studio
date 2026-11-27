// SPDX-License-Identifier: MIT
import React, { useEffect, useRef, useState } from "react";
import type {
  CardSnapshot,
  ControlInfo,
  PathDiagnosis,
  RouteEdgeData,
  SnapshotDiff,
  WidgetNodeData,
} from "../types";
import { formatAmixerCset, formatControlDb } from "../utils";
import { DebouncedSlider } from "./DebouncedSlider";

export interface WorkbenchDrawerProps {
  width: number;
  snapshot: CardSnapshot;
  selectedWidget: WidgetNodeData | null;
  selectedEdge: RouteEdgeData | null;
  selectedComponent: string | null;
  readOnly: boolean;
  diagnosis: PathDiagnosis | null;
  tracerSrcId: string;
  tracerDstId: string;
  savedLabels: string[];
  snapshotDiff: SnapshotDiff | null;
  exportedScript: string;
  onChangeTracerEndpoints: (srcId: string, dstId: string) => void;
  onSelectWidget: (widgetId: string) => void;
  onSetControl: (name: string, numid: number | null, values: Array<string | number | boolean>) => void;
  onDiagnose: (srcId: string, dstId: string) => void;
  onSaveSnapshot: (label: string) => void;
  onDiffSnapshots: (a: string, b: string) => void;
  onExportScript: (kind: "amixer" | "ucm" | "dot") => void;
  onExportDeltaUcm: (a: string, b: string) => void;
  onDownloadBundle: () => void;
  onImportBundle: (jsonText: string) => void;
}

const ControlEditorRow: React.FC<{
  cardIndex: number | null;
  ctl: ControlInfo;
  readOnly: boolean;
  onSetControl: (name: string, numid: number | null, values: Array<string | number | boolean>) => void;
}> = ({ cardIndex, ctl, readOnly, onSetControl }) => (
  <div className="ctl-row">
    <div style={{ display: "flex", justifyContent: "space-between", fontWeight: 600, gap: 6 }}>
      <span style={{ fontFamily: "var(--font-mono)" }}>{ctl.name}</span>
      <span style={{ color: "#8b909e", fontSize: 10 }}>
        #{ctl.numid ?? "-"} · {ctl.ctl_type}
        {ctl.inactive ? " · inactive" : ""}
      </span>
    </div>
    {ctl.ctl_type === "BOOL" && (
      <div style={{ display: "flex", gap: 6 }}>
        <button
          className={`btn ${ctl.values[0] ? "active" : ""}`}
          style={{ flex: 1, justifyContent: "center" }}
          disabled={readOnly || !ctl.is_writable}
          onClick={() =>
            onSetControl(
              ctl.name,
              ctl.numid,
              ctl.values.map((v) => !v)
            )
          }
        >
          {ctl.values.map((v) => (v ? "ON" : "OFF")).join(" / ")}
        </button>
        <button
          className="btn"
          title={formatAmixerCset(cardIndex, ctl)}
          onClick={() => navigator.clipboard?.writeText(formatAmixerCset(cardIndex, ctl))}
        >
          cset
        </button>
      </div>
    )}
    {ctl.ctl_type === "ENUM" && (
      <div style={{ display: "flex", gap: 6 }}>
        <select
          className="inp"
          style={{ flex: 1 }}
          disabled={readOnly || !ctl.is_writable}
          value={String(ctl.values[0] ?? "")}
          onChange={(e) => onSetControl(ctl.name, ctl.numid, [e.target.value])}
        >
          {ctl.items.map((it) => (
            <option key={it} value={it}>
              {it}
            </option>
          ))}
        </select>
        <button
          className="btn"
          title={formatAmixerCset(cardIndex, ctl)}
          onClick={() => navigator.clipboard?.writeText(formatAmixerCset(cardIndex, ctl))}
        >
          cset
        </button>
      </div>
    )}
    {ctl.ctl_type === "INT" && (
      <div>
        <div style={{ fontSize: 10, color: "#94a3b8", display: "flex", justifyContent: "space-between", fontFamily: "var(--font-mono)" }}>
          <span>{ctl.values.map((v) => formatControlDb(ctl, Number(v))).join(", ")}</span>
          <span>[{ctl.min_val ?? 0}..{ctl.max_val ?? 100}]</span>
        </div>
        <DebouncedSlider
          disabled={readOnly || !ctl.is_writable}
          min={ctl.min_val ?? 0}
          max={ctl.max_val ?? 100}
          step={ctl.step && ctl.step > 0 ? ctl.step : 1}
          value={Number(ctl.values[0] ?? 0)}
          onCommit={(n) =>
            onSetControl(
              ctl.name,
              ctl.numid,
              ctl.values.map(() => n)
            )
          }
        />
      </div>
    )}
  </div>
);

function renderMaskBits(maskHex: string | null): string | null {
  if (!maskHex) return null;
  const m = Number.parseInt(maskHex, 16);
  if (Number.isNaN(m)) return null;
  const width = m > 0xff ? 16 : 8;
  return `mask=0b${m.toString(2).padStart(width, "0")}`;
}

export const WorkbenchDrawer: React.FC<WorkbenchDrawerProps> = ({
  width,
  snapshot,
  selectedWidget,
  selectedEdge,
  selectedComponent,
  readOnly,
  diagnosis,
  tracerSrcId,
  tracerDstId,
  savedLabels,
  snapshotDiff,
  exportedScript,
  onChangeTracerEndpoints,
  onSelectWidget,
  onSetControl,
  onDiagnose,
  onSaveSnapshot,
  onDiffSnapshots,
  onExportScript,
  onExportDeltaUcm,
  onDownloadBundle,
  onImportBundle,
}) => {
  const [tab, setTab] = useState<"inspector" | "tracer" | "snapshots">("inspector");
  const [snapLabel, setSnapLabel] = useState<string>("baseline");
  const [diffA, setDiffA] = useState<string>("");
  const [diffB, setDiffB] = useState<string>("");
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (diagnosis) {
      setTab("tracer");
    }
  }, [diagnosis]);

  const widgetBindings = selectedWidget
    ? snapshot.bindings.filter((b) => b.widget_id === selectedWidget.id)
    : [];
  const ctlMap = new Map<string, ControlInfo>(snapshot.controls.map((c) => [c.name, c]));
  const relatedControls: ControlInfo[] = [];
  const seen = new Set<string>();
  for (const b of widgetBindings) {
    const c = ctlMap.get(b.control_name);
    if (c && !seen.has(c.name)) {
      seen.add(c.name);
      relatedControls.push(c);
    }
  }

  const upstreamEdges = selectedWidget
    ? snapshot.edges.filter((e) => e.dst_id === selectedWidget.id)
    : [];
  const downstreamEdges = selectedWidget
    ? snapshot.edges.filter((e) => e.src_id === selectedWidget.id)
    : [];

  const compWidgets = selectedComponent
    ? snapshot.widgets.filter((w) => w.component === selectedComponent)
    : [];

  return (
    <aside className="drawer" style={{ width }}>
      <div className="drawer-tabs">
        <button
          className={`drawer-tab ${tab === "inspector" ? "active" : ""}`}
          onClick={() => setTab("inspector")}
        >
          Inspector
        </button>
        <button
          className={`drawer-tab ${tab === "tracer" ? "active" : ""}`}
          onClick={() => setTab("tracer")}
        >
          Path Tracer
        </button>
        <button
          className={`drawer-tab ${tab === "snapshots" ? "active" : ""}`}
          onClick={() => setTab("snapshots")}
        >
          Diff & Export
        </button>
      </div>

      <div className="drawer-content">
        {tab === "inspector" && (
          <>
            {selectedWidget ? (
              <>
                <div className="section-card">
                  <h4>Selected Widget</h4>
                  <div style={{ fontWeight: 700, fontSize: 13, marginBottom: 4 }}>
                    {selectedWidget.name}
                  </div>
                  <div style={{ color: "#94a3b8", marginBottom: 6, fontFamily: "var(--font-mono)", fontSize: 10 }}>
                    {selectedWidget.component} · {selectedWidget.widget_type} ·{" "}
                    <strong style={{ color: selectedWidget.power ? "#34d399" : "#94a3b8" }}>
                      {selectedWidget.power ? "ON" : "OFF"}
                    </strong>{" "}
                    · in={selectedWidget.in_count} out={selectedWidget.out_count}
                  </div>
                  {selectedWidget.reg && (
                    <div className="mono-pre">
                      {selectedWidget.reg.reg_hex
                        ? `addr=${selectedWidget.reg.reg_hex} (R${selectedWidget.reg.reg ?? "?"})`
                        : selectedWidget.reg.raw}
                      {selectedWidget.reg.mask ? ` · ${renderMaskBits(selectedWidget.reg.mask)}` : ""}
                      {selectedWidget.reg.val ? ` · val=${selectedWidget.reg.val}` : ""}
                    </div>
                  )}
                </div>

                <div className="section-card">
                  <h4>Signal Links (In: {upstreamEdges.length} · Out: {downstreamEdges.length})</h4>
                  {upstreamEdges.map((e) => (
                    <div
                      key={e.id}
                      style={{ cursor: "pointer", padding: "3px 0", fontFamily: "var(--font-mono)", fontSize: 10 }}
                      onClick={() => onSelectWidget(e.src_id)}
                    >
                      <span style={{ color: "#717787" }}>IN  ←</span>{" "}
                      <span style={{ color: e.state === "active" ? "#34d399" : "#d4d7df" }}>
                        {e.src_widget}
                      </span>{" "}
                      <span style={{ color: "#717787" }}>[{e.control_name}]</span>
                    </div>
                  ))}
                  {downstreamEdges.map((e) => (
                    <div
                      key={e.id}
                      style={{ cursor: "pointer", padding: "3px 0", fontFamily: "var(--font-mono)", fontSize: 10 }}
                      onClick={() => onSelectWidget(e.dst_id)}
                    >
                      <span style={{ color: "#717787" }}>OUT →</span>{" "}
                      <span style={{ color: e.state === "active" ? "#34d399" : "#d4d7df" }}>
                        {e.dst_widget}
                      </span>{" "}
                      <span style={{ color: "#717787" }}>[{e.control_name}]</span>
                    </div>
                  ))}
                </div>

                <div className="section-card">
                  <h4>Bound ALSA Controls ({relatedControls.length})</h4>
                  {relatedControls.length === 0 ? (
                    <div style={{ color: "#8b909e" }}>No ALSA controls matched directly to this widget.</div>
                  ) : (
                    relatedControls.map((ctl) => (
                      <ControlEditorRow
                        key={ctl.name}
                        cardIndex={snapshot.alsa_index}
                        ctl={ctl}
                        readOnly={readOnly}
                        onSetControl={onSetControl}
                      />
                    ))
                  )}
                </div>

                <div className="section-card">
                  <h4>Raw debugfs Output</h4>
                  <pre className="mono-pre">{selectedWidget.raw_lines.join("\n")}</pre>
                </div>
              </>
            ) : selectedEdge ? (
              <div className="section-card">
                <h4>Selected Route Edge</h4>
                <div style={{ fontWeight: 600, marginBottom: 6, fontFamily: "var(--font-mono)" }}>
                  {selectedEdge.src_widget} → {selectedEdge.dst_widget}
                </div>
                <div style={{ color: "#94a3b8", marginBottom: 4 }}>
                  Control: <code>{selectedEdge.control_name}</code> · State: <strong>{selectedEdge.state}</strong>
                </div>
                <div style={{ display: "flex", gap: 6, marginTop: 8 }}>
                  <button className="btn" onClick={() => onSelectWidget(selectedEdge.src_id)}>
                    Jump Source
                  </button>
                  <button className="btn" onClick={() => onSelectWidget(selectedEdge.dst_id)}>
                    Jump Sink
                  </button>
                </div>
              </div>
            ) : selectedComponent ? (
              <div className="section-card">
                <h4>Component: {selectedComponent === "__ROOT__" ? "BOARD_PINS" : selectedComponent}</h4>
                <div style={{ color: "#94a3b8", marginBottom: 8, fontFamily: "var(--font-mono)" }}>
                  bias_level: <strong>{snapshot.bias_levels[selectedComponent] ?? "Unknown"}</strong> ·{" "}
                  {compWidgets.filter((w) => w.power).length}/{compWidgets.length} ON
                </div>
                {compWidgets.map((w) => (
                  <div
                    key={w.id}
                    className="ctl-row"
                    style={{ cursor: "pointer" }}
                    onClick={() => onSelectWidget(w.id)}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", fontFamily: "var(--font-mono)" }}>
                      <span>{w.name}</span>
                      <span style={{ color: w.power ? "#34d399" : "#717787", fontWeight: 700 }}>
                        {w.power ? "ON" : "OFF"}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="section-card">
                <h4>Card Summary</h4>
                <div style={{ fontFamily: "var(--font-mono)", lineHeight: 1.7 }}>
                  <div>card: <strong>{snapshot.card_name}</strong> (hw:{snapshot.alsa_index ?? "?"})</div>
                  <div>widgets: {snapshot.widgets.filter((w) => w.power).length}/{snapshot.widgets.length} ON</div>
                  <div>routes: {snapshot.edges.filter((e) => e.state === "active").length}/{snapshot.edges.length} active</div>
                  <div>controls: {snapshot.controls.length} ({snapshot.bindings.length} bound)</div>
                </div>
                <div style={{ marginTop: 8, color: "#8b909e" }}>
                  Hover any schematic block to highlight its transitive audio chain. Right-click a block for isolation & Path Tracer shortcuts.
                </div>
              </div>
            )}
          </>
        )}

        {tab === "tracer" && (
          <div className="section-card">
            <h4>Path Tracer — "Why is it Off?"</h4>
            <label style={{ display: "block", marginBottom: 4, color: "#94a3b8" }}>Source Widget</label>
            <select
              className="inp"
              value={tracerSrcId}
              onChange={(e) => onChangeTracerEndpoints(e.target.value, tracerDstId)}
              style={{ width: "100%", marginBottom: 8 }}
            >
              {snapshot.widgets.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name} ({w.component})
                </option>
              ))}
            </select>

            <label style={{ display: "block", marginBottom: 4, color: "#94a3b8" }}>Sink Widget</label>
            <select
              className="inp"
              value={tracerDstId}
              onChange={(e) => onChangeTracerEndpoints(tracerSrcId, e.target.value)}
              style={{ width: "100%", marginBottom: 10 }}
            >
              {snapshot.widgets.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name} ({w.component})
                </option>
              ))}
            </select>

            <button
              className="btn active"
              style={{ width: "100%", justifyContent: "center" }}
              onClick={() => onDiagnose(tracerSrcId, tracerDstId)}
            >
              Trace & Diagnose Path
            </button>

            {diagnosis && (
              <div style={{ marginTop: 10 }}>
                <div style={{ fontWeight: 700, color: diagnosis.is_fully_active ? "#34d399" : "#f87171", marginBottom: 8 }}>
                  {diagnosis.is_fully_active
                    ? "Path is completely active and powered ON"
                    : diagnosis.found
                    ? `Blocked (${diagnosis.blockers.length} issue${diagnosis.blockers.length === 1 ? "" : "s"})`
                    : "No path found in active or learned topology"}
                </div>
                {diagnosis.blockers.map((b, idx) => (
                  <div
                    key={idx}
                    style={{
                      background: "rgba(248, 113, 113, 0.1)",
                      border: "1px solid rgba(248, 113, 113, 0.35)",
                      borderRadius: 4,
                      padding: 7,
                      marginBottom: 7,
                    }}
                  >
                    <div>{b.summary}</div>
                    {b.suggested_control && b.suggested_value !== undefined && (
                      <button
                        className="btn"
                        disabled={readOnly}
                        style={{ marginTop: 6 }}
                        onClick={() =>
                          onSetControl(b.suggested_control!, null, [b.suggested_value as string | number | boolean])
                        }
                      >
                        Apply Fix: {b.suggested_control} = {String(b.suggested_value)}
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {tab === "snapshots" && (
          <>
            <div className="section-card">
              <h4>Save Current State</h4>
              <div style={{ display: "flex", gap: 6 }}>
                <input
                  className="inp"
                  value={snapLabel}
                  onChange={(e) => setSnapLabel(e.target.value)}
                  placeholder="Label..."
                  style={{ flex: 1 }}
                />
                <button className="btn active" onClick={() => onSaveSnapshot(snapLabel)}>
                  Save
                </button>
              </div>
            </div>

            <div className="section-card">
              <h4>Compare Snapshots ({savedLabels.length} saved)</h4>
              <div style={{ display: "flex", gap: 6, marginBottom: 8 }}>
                <select className="inp" value={diffA} onChange={(e) => setDiffA(e.target.value)} style={{ flex: 1 }}>
                  <option value="">Snapshot A</option>
                  {savedLabels.map((l) => (
                    <option key={l} value={l}>{l}</option>
                  ))}
                </select>
                <select className="inp" value={diffB} onChange={(e) => setDiffB(e.target.value)} style={{ flex: 1 }}>
                  <option value="">Snapshot B</option>
                  {savedLabels.map((l) => (
                    <option key={l} value={l}>{l}</option>
                  ))}
                </select>
              </div>
              <div style={{ display: "flex", gap: 6 }}>
                <button
                  className="btn"
                  style={{ flex: 1, justifyContent: "center" }}
                  disabled={!diffA || !diffB}
                  onClick={() => onDiffSnapshots(diffA, diffB)}
                >
                  Diff A vs B
                </button>
                <button
                  className="btn active"
                  style={{ flex: 1, justifyContent: "center" }}
                  disabled={!diffA || !diffB}
                  title="Generate minimal ALSA UCM EnableSequence/DisableSequence with only controls changed A → B"
                  onClick={() => onExportDeltaUcm(diffA, diffB)}
                >
                  Delta UCM (A→B)
                </button>
              </div>

              {snapshotDiff && (
                <div style={{ marginTop: 10 }}>
                  <div style={{ color: "#8b909e", marginBottom: 4, fontSize: 10, fontFamily: "var(--font-mono)" }}>
                    WIDGET DELTAS ({snapshotDiff.widget_changes.length}) · CONTROL DELTAS ({snapshotDiff.control_changes.length})
                  </div>
                  {snapshotDiff.widget_changes.length > 0 && (
                    <table className="eng-table" style={{ marginBottom: 8 }}>
                      <thead>
                        <tr>
                          <th>Widget</th>
                          <th>State</th>
                        </tr>
                      </thead>
                      <tbody>
                        {snapshotDiff.widget_changes.map((wc) => (
                          <tr key={wc.id}>
                            <td>{wc.name ?? wc.id}</td>
                            <td>
                              {wc.change === "modified"
                                ? `${wc.before?.power ? "ON" : "OFF"} → ${wc.after?.power ? "ON" : "OFF"}`
                                : wc.change}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                  {snapshotDiff.control_changes.length > 0 && (
                    <table className="eng-table">
                      <thead>
                        <tr>
                          <th>Control</th>
                          <th>Delta</th>
                        </tr>
                      </thead>
                      <tbody>
                        {snapshotDiff.control_changes.map((cc) => (
                          <tr key={cc.name}>
                            <td>{cc.name}</td>
                            <td style={{ color: "#38bdf8" }}>
                              {JSON.stringify(cc.before)} → {JSON.stringify(cc.after)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              )}
            </div>

            <div className="section-card">
              <h4>Export Configuration & Bundle Sharing</h4>
              <div style={{ display: "flex", gap: 6, marginBottom: 6 }}>
                <button className="btn" style={{ flex: 1, justifyContent: "center" }} onClick={() => onExportScript("amixer")}>
                  amixer Script
                </button>
                <button className="btn" style={{ flex: 1, justifyContent: "center" }} onClick={() => onExportScript("ucm")}>
                  ALSA UCM
                </button>
                <button className="btn" style={{ flex: 1, justifyContent: "center" }} onClick={() => onExportScript("dot")}>
                  Graphviz DOT
                </button>
              </div>
              <div style={{ display: "flex", gap: 6, marginBottom: 8 }}>
                <button className="btn cyan" style={{ flex: 1, justifyContent: "center" }} onClick={onDownloadBundle}>
                  Save Bundle (.json)
                </button>
                <button
                  className="btn"
                  style={{ flex: 1, justifyContent: "center" }}
                  onClick={() => fileInputRef.current?.click()}
                >
                  Load Bundle (.json)
                </button>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".json,.ndjson,application/json"
                  style={{ display: "none" }}
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    if (!file) return;
                    file.text().then((txt) => onImportBundle(txt));
                    e.target.value = "";
                  }}
                />
              </div>
              {exportedScript && <pre className="mono-pre">{exportedScript}</pre>}
            </div>
          </>
        )}
      </div>
    </aside>
  );
};
