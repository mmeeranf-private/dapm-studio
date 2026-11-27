// SPDX-License-Identifier: MIT
import React, { useState } from "react";
import type { CardSnapshot } from "../types";
import { formatAmixerCset, formatControlDb } from "../utils";
import { DebouncedSlider } from "./DebouncedSlider";
import { RegMapView } from "./RegMapView";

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
  onJumpToWidget: (widgetId: string) => void;
  onSetControl: (name: string, numid: number | null, values: Array<string | number | boolean>) => void;
}

export const BottomConsole: React.FC<BottomConsoleProps> = ({
  height,
  snapshot,
  events,
  readOnly,
  onJumpToWidget,
  onSetControl,
}) => {
  const [tab, setTab] = useState<"events" | "widgets" | "controls" | "regmap">("events");
  const [wFilter, setWFilter] = useState("");
  const [wOnlyOn, setWOnlyOn] = useState(false);
  const [cFilter, setCFilter] = useState("");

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
