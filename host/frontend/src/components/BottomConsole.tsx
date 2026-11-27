// SPDX-License-Identifier: MIT
import React, { useEffect, useState } from "react";
import type { CardSnapshot } from "../types";
import { formatAmixerCset, formatControlDb } from "../utils";
import { DebouncedSlider } from "./DebouncedSlider";
import { RegMapView } from "./RegMapView";

export type ConsoleTabId = "events" | "triage" | "dpcm" | "regmap" | "widgets" | "controls";

export interface EventLogEntry {
  ts: string;
  kind: "PWR" | "CTL" | "STR";
  summary: string;
}

export interface BottomConsoleProps {
  height: number;
  snapshot: CardSnapshot;
  events: EventLogEntry[];
  readOnly: boolean;
  requestedTab?: { tab: ConsoleTabId; seq: number } | null;
  onJumpToWidget: (widgetId: string) => void;
  onSetControl: (name: string, numid: number | null, values: Array<string | number | boolean>) => void;
}

export const BottomConsole: React.FC<BottomConsoleProps> = ({
  height,
  snapshot,
  events,
  readOnly,
  requestedTab,
  onJumpToWidget,
  onSetControl,
}) => {
  const [tab, setTab] = useState<ConsoleTabId>("events");
  const [wFilter, setWFilter] = useState("");
  const [wOnlyOn, setWOnlyOn] = useState(false);
  const [cFilter, setCFilter] = useState("");

  useEffect(() => {
    if (requestedTab) {
      setTab(requestedTab.tab);
    }
  }, [requestedTab]);

  const healthIssues = snapshot.health_issues ?? [];
  const dpcmLinks = snapshot.dpcm_links ?? [];
  const probeWarnings = snapshot.probe_warnings ?? [];

  const widgets = snapshot.widgets.filter((w) => {
    if (wOnlyOn && !w.power) return false;
    if (!wFilter.trim()) return true;
    const q = wFilter.trim().toLowerCase();
    return (
      w.name.toLowerCase().includes(q) ||
      w.component.toLowerCase().includes(q) ||
      (w.reg?.raw ?? "").toLowerCase().includes(q)
    );
  });

  const controls = snapshot.controls.filter((c) => {
    if (!cFilter.trim()) return true;
    const q = cFilter.trim().toLowerCase();
    return c.name.toLowerCase().includes(q) || String(c.numid ?? "").includes(q);
  });

  return (
    <section className="bottom-console" style={{ height }}>
      <div className="console-tabs">
        <div style={{ display: "flex", gap: 3 }}>
          <button
            className={`seg-btn ${tab === "events" ? "active" : ""}`}
            onClick={() => setTab("events")}
          >
            Diff Log ({events.length})
          </button>
          <button
            className={`seg-btn ${tab === "triage" ? "active" : ""}`}
            style={{ color: healthIssues.some((i) => i.severity === "error") ? "#f87171" : undefined }}
            onClick={() => setTab("triage")}
          >
            Triage ({healthIssues.length})
          </button>
          <button
            className={`seg-btn ${tab === "dpcm" ? "active" : ""}`}
            onClick={() => setTab("dpcm")}
          >
            DPCM / PCM ({dpcmLinks.length + snapshot.streams.length})
          </button>
          <button
            className={`seg-btn ${tab === "regmap" ? "active" : ""}`}
            onClick={() => setTab("regmap")}
          >
            Reg Map ({snapshot.widgets.filter((w) => w.reg?.reg_hex || w.reg?.reg).length})
          </button>
          <button
            className={`seg-btn ${tab === "widgets" ? "active" : ""}`}
            onClick={() => setTab("widgets")}
          >
            Widgets ({snapshot.widgets.length})
          </button>
          <button
            className={`seg-btn ${tab === "controls" ? "active" : ""}`}
            onClick={() => setTab("controls")}
          >
            ALSA Controls ({snapshot.controls.length})
          </button>
        </div>

        {tab === "widgets" && (
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <button
              className={`btn ${wOnlyOn ? "active" : ""}`}
              style={{ padding: "2px 6px", fontSize: 10 }}
              onClick={() => setWOnlyOn((v) => !v)}
            >
              ON Only
            </button>
            <input
              className="inp"
              style={{ width: 180, padding: "2px 6px" }}
              value={wFilter}
              onChange={(e) => setWFilter(e.target.value)}
              placeholder="Filter widgets / reg..."
            />
          </div>
        )}

        {tab === "controls" && (
          <input
            className="inp"
            style={{ width: 200, padding: "2px 6px" }}
            value={cFilter}
            onChange={(e) => setCFilter(e.target.value)}
            placeholder="Filter controls / numid..."
          />
        )}
      </div>

      <div className="console-body">
        {tab === "events" && (
          <div>
            {events.length === 0 ? (
              <div style={{ color: "#717787" }}>
                Monitoring live DAPM power, register, stream, and ALSA control transitions...
              </div>
            ) : (
              events.map((ev, i) => (
                <div key={i} style={{ padding: "2px 0", borderBottom: "1px solid rgba(47, 51, 61, 0.35)" }}>
                  <span style={{ color: "#717787" }}>[{ev.ts}]</span>{" "}
                  <span
                    style={{
                      color: ev.kind === "PWR" ? "#34d399" : ev.kind === "CTL" ? "#38bdf8" : "#eab308",
                      fontWeight: 700,
                    }}
                  >
                    {ev.kind}
                  </span>{" "}
                  <span>{ev.summary}</span>
                </div>
              ))
            )}
          </div>
        )}

        {tab === "triage" && (
          <div>
            {healthIssues.length === 0 && probeWarnings.length === 0 ? (
              <div style={{ color: "#34d399" }}>
                No active bring-up blockers, DPCM orphans, or ASoC probe errors detected.
              </div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                {healthIssues.map((iss, idx) => (
                  <div
                    key={`${iss.category}-${idx}`}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 10,
                      padding: "5px 8px",
                      borderRadius: 4,
                      background: iss.severity === "error" ? "rgba(248,113,113,0.1)" : "rgba(234,179,8,0.1)",
                      border: `1px solid ${iss.severity === "error" ? "rgba(248,113,113,0.4)" : "rgba(234,179,8,0.35)"}`,
                    }}
                  >
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontWeight: 700, color: iss.severity === "error" ? "#fca5a5" : "#fde047" }}>
                        [{iss.severity.toUpperCase()} · {iss.category}] {iss.title}
                      </div>
                      <div style={{ color: "#cbd5e1", marginTop: 2 }}>{iss.detail}</div>
                    </div>
                    <div style={{ display: "flex", gap: 6, flexShrink: 0 }}>
                      {iss.node_id && (
                        <button className="btn" onClick={() => onJumpToWidget(iss.node_id!)}>
                          Locate
                        </button>
                      )}
                      {iss.suggested_control && iss.suggested_value !== null && iss.suggested_value !== undefined && (
                        <button
                          className="btn active"
                          disabled={readOnly}
                          title={readOnly ? "Unlock RW mode to apply fix" : `Set ${iss.suggested_control}`}
                          onClick={() =>
                            onSetControl(iss.suggested_control!, null, [
                              iss.suggested_value as string | number | boolean,
                            ])
                          }
                        >
                          Fix: {iss.suggested_control}
                        </button>
                      )}
                    </div>
                  </div>
                ))}
                {probeWarnings.length > 0 && (
                  <div className="mono-pre" style={{ marginTop: 4 }}>
                    {probeWarnings.join("\n")}
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {tab === "dpcm" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <table className="eng-table">
              <thead>
                <tr>
                  <th>PCM Stream</th>
                  <th>Name</th>
                  <th>Dir</th>
                  <th>State</th>
                  <th>hw_params</th>
                </tr>
              </thead>
              <tbody>
                {snapshot.streams.map((st) => (
                  <tr key={`${st.direction}-${st.device}-${st.subdevice}`}>
                    <td>pcm{st.device}{st.direction === "capture" ? "c" : "p"}/sub{st.subdevice}</td>
                    <td style={{ fontWeight: 600 }}>{st.name}</td>
                    <td>{st.direction}</td>
                    <td style={{ color: st.state === "RUNNING" ? "#34d399" : "#94a3b8", fontWeight: 700 }}>
                      {st.state}
                    </td>
                    <td>
                      {st.rate || st.channels || st.format
                        ? `${st.rate ?? "?"}Hz · ${st.channels ?? "?"}ch · ${st.format ?? "?"}`
                        : "-"}
                    </td>
                  </tr>
                ))}
                {snapshot.streams.length === 0 && (
                  <tr>
                    <td colSpan={5} style={{ color: "#717787" }}>No PCM subdevices detected in /proc/asound.</td>
                  </tr>
                )}
              </tbody>
            </table>

            {dpcmLinks.length > 0 && (
              <table className="eng-table">
                <thead>
                  <tr>
                    <th>DPCM Front-End (FE)</th>
                    <th>Direction</th>
                    <th>State</th>
                    <th>Connected Back-End DAI(s)</th>
                  </tr>
                </thead>
                <tbody>
                  {dpcmLinks.map((lnk, idx) => (
                    <tr key={`${lnk.fe_name}-${idx}`}>
                      <td style={{ fontWeight: 600 }}>{lnk.fe_name}</td>
                      <td>{lnk.direction}</td>
                      <td style={{ color: lnk.state === "START" ? "#34d399" : "#94a3b8", fontWeight: 700 }}>
                        {lnk.state}
                      </td>
                      <td style={{ color: lnk.be_names.length > 0 ? "#cbd5e1" : "#f87171" }}>
                        {lnk.be_names.length > 0 ? lnk.be_names.join(", ") : "(no BE attached)"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}

        {tab === "regmap" && <RegMapView snapshot={snapshot} onJumpToWidget={onJumpToWidget} />}

        {tab === "widgets" && (
          <table className="eng-table">
            <thead>
              <tr>
                <th>Component</th>
                <th>Widget</th>
                <th>Type</th>
                <th>Power</th>
                <th>In/Out</th>
                <th>Register / Mask</th>
                <th>Stream</th>
              </tr>
            </thead>
            <tbody>
              {widgets.map((w) => (
                <tr key={w.id} style={{ cursor: "pointer" }} onClick={() => onJumpToWidget(w.id)}>
                  <td style={{ color: "#8b909e" }}>{w.component}</td>
                  <td style={{ fontWeight: 600 }}>{w.name}</td>
                  <td style={{ color: "#7dd3fc" }}>{w.widget_type}</td>
                  <td style={{ color: w.power ? "#34d399" : "#717787", fontWeight: 700 }}>
                    {w.power ? (w.forced ? "ON*" : "ON") : "OFF"}
                  </td>
                  <td>
                    {w.in_count}/{w.out_count}
                  </td>
                  <td style={{ color: "#cbd5e1" }}>{w.reg?.raw ?? "-"}</td>
                  <td style={{ color: w.stream_active ? "#34d399" : "#717787" }}>
                    {w.stream_name ? `${w.stream_name} (${w.stream_active ? "active" : "idle"})` : "-"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        {tab === "controls" && (
          <table className="eng-table">
            <thead>
              <tr>
                <th>ID</th>
                <th>Name</th>
                <th>Type</th>
                <th>Value / Editor</th>
                <th>dB / Range</th>
                <th>CLI</th>
              </tr>
            </thead>
            <tbody>
              {controls.map((ctl) => (
                <tr key={`${ctl.numid ?? ctl.name}-${ctl.index}`}>
                  <td style={{ color: "#717787" }}>{ctl.numid ?? "-"}</td>
                  <td style={{ fontWeight: 600 }}>{ctl.name}</td>
                  <td style={{ color: "#7dd3fc" }}>{ctl.ctl_type}</td>
                  <td>
                    {ctl.ctl_type === "BOOL" ? (
                      <button
                        className={`btn ${ctl.values[0] ? "active" : ""}`}
                        style={{ padding: "1px 7px", fontSize: 10 }}
                        disabled={readOnly || !ctl.is_writable}
                        onClick={() =>
                          onSetControl(
                            ctl.name,
                            ctl.numid,
                            ctl.values.map((v) => !v)
                          )
                        }
                      >
                        {ctl.values.map((v) => (v ? "ON" : "OFF")).join(",")}
                      </button>
                    ) : ctl.ctl_type === "ENUM" ? (
                      <select
                        className="inp"
                        style={{ padding: "1px 4px" }}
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
                    ) : ctl.ctl_type === "INT" ? (
                      <div style={{ width: 130 }}>
                        <DebouncedSlider
                          disabled={readOnly || !ctl.is_writable}
                          min={ctl.min_val ?? 0}
                          max={ctl.max_val ?? 100}
                          step={ctl.step && ctl.step > 0 ? ctl.step : 1}
                          value={Number(ctl.values[0] ?? 0)}
                          onCommit={(val) =>
                            onSetControl(
                              ctl.name,
                              ctl.numid,
                              ctl.values.map(() => val)
                            )
                          }
                        />
                      </div>
                    ) : (
                      <span>{ctl.values.join(",")}</span>
                    )}
                  </td>
                  <td style={{ color: "#8b909e" }}>
                    {ctl.ctl_type === "INT"
                      ? `${formatControlDb(ctl, Number(ctl.values[0] ?? 0))} [${ctl.min_val ?? 0}..${ctl.max_val ?? 0}]`
                      : ctl.inactive
                      ? "inactive"
                      : ctl.is_writable
                      ? "rw"
                      : "ro"}
                  </td>
                  <td>
                    <button
                      className="btn"
                      style={{ padding: "1px 6px", fontSize: 10 }}
                      onClick={() => navigator.clipboard?.writeText(formatAmixerCset(snapshot.alsa_index, ctl))}
                      title={formatAmixerCset(snapshot.alsa_index, ctl)}
                    >
                      cset
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
};
