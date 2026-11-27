// SPDX-License-Identifier: MIT
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  GitBranch,
  Layers,
  Lock,
  Maximize2,
  PanelBottom,
  PanelLeft,
  PanelRight,
  RefreshCw,
  Search,
  Tag,
  Unlock,
  Zap,
} from "lucide-react";
import { BottomConsole, type ConsoleTabId, type EventLogEntry } from "./components/BottomConsole";
import { ComponentExplorer } from "./components/ComponentExplorer";
import { type HoverInfo, SchematicCanvas } from "./components/SchematicCanvas";
import { WorkbenchDrawer } from "./components/WorkbenchDrawer";
import {
  computeSchematicLayout,
  type CachedGeometry,
  type FocusMode,
  type SchematicLayout,
} from "./layout";
import type { AudioPipeline } from "./pipelines";
import type {
  CardSnapshot,
  PathDiagnosis,
  RouteEdgeData,
  SnapshotDiff,
  WidgetNodeData,
} from "./types";

type ViewPreset = "active" | "chips" | "full" | "neighborhood";

export const App: React.FC = () => {
  const [snapshot, setSnapshot] = useState<CardSnapshot | null>(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [readOnly, setReadOnly] = useState(false);

  // Clean, readable defaults for complex multi-codec boards
  const [preset, setPreset] = useState<ViewPreset>("active");
  const [groupByChip, setGroupByChip] = useState(false);
  const [flowDirection, setFlowDirection] = useState<"RIGHT" | "DOWN">("RIGHT");
  const [wireStyle, setWireStyle] = useState<"bezier" | "ortho">("bezier");
  const [showPowerRails, setShowPowerRails] = useState(false);
  const [showEdgeLabels, setShowEdgeLabels] = useState(false);
  const [showLeft, setShowLeft] = useState(true);
  const [showRight, setShowRight] = useState(true);
  const [showConsole, setShowConsole] = useState(false);
  const [leftWidth, setLeftWidth] = useState(236);
  const [rightWidth, setRightWidth] = useState(328);
  const [consoleHeight, setConsoleHeight] = useState(200);
  const [routingBusy, setRoutingBusy] = useState(false);

  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [focusComponent, setFocusComponent] = useState<string | null>(null);
  const [focusWidgetId, setFocusWidgetId] = useState<string | null>(null);
  const [focusMode, setFocusMode] = useState<FocusMode>("none");
  const [activePipeline, setActivePipeline] = useState<AudioPipeline | null>(null);

  const [searchText, setSearchText] = useState("");
  const [selectedWidgetId, setSelectedWidgetId] = useState<string | null>(null);
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null);
  const [selectedComponent, setSelectedComponent] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [diagnosis, setDiagnosis] = useState<PathDiagnosis | null>(null);
  const [tracerSrcId, setTracerSrcId] = useState<string>("");
  const [tracerDstId, setTracerDstId] = useState<string>("");
  const [savedLabels, setSavedLabels] = useState<string[]>([]);
  const [snapshotDiff, setSnapshotDiff] = useState<SnapshotDiff | null>(null);
  const [exportedScript, setExportedScript] = useState("");
  const [events, setEvents] = useState<EventLogEntry[]>([]);
  const [changedWidgetIds, setChangedWidgetIds] = useState<Set<string>>(new Set());
  const [requestedConsoleTab, setRequestedConsoleTab] = useState<{ tab: ConsoleTabId; seq: number } | null>(null);
  const [hoverInfo, setHoverInfo] = useState<HoverInfo>({ text: "READY", wx: 0, wy: 0 });
  const [focusWidgetReq, setFocusWidgetReq] = useState<{ id: string; seq: number } | null>(null);
  const [fitSeq, setFitSeq] = useState(0);
  const [resetZoomSeq, setResetZoomSeq] = useState(0);
  const [layout, setLayout] = useState<SchematicLayout>({
    groups: [],
    widgets: [],
    edges: [],
    bounds: { minX: 0, minY: 0, maxX: 800, maxY: 600 },
    signature: "",
  });

  const geomCacheRef = useRef<CachedGeometry | null>(null);
  const prevSnapRef = useRef<CardSnapshot | null>(null);
  const changeTimerRef = useRef<number | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  const appendDiffEvents = useCallback((nextSnap: CardSnapshot) => {
    const prev = prevSnapRef.current;
    prevSnapRef.current = nextSnap;
    if (!prev || prev.card_name !== nextSnap.card_name) return;

    const ts = new Date().toLocaleTimeString([], { hour12: false });
    const added: EventLogEntry[] = [];
    const flippedWidgets: string[] = [];

    const prevW = new Map(prev.widgets.map((w) => [w.id, w]));
    for (const w of nextSnap.widgets) {
      const old = prevW.get(w.id);
      if (old && old.power !== w.power) {
        flippedWidgets.push(w.id);
        added.push({
          ts,
          kind: "PWR",
          summary: `${w.id}: ${old.power ? "ON" : "OFF"} -> ${w.power ? "ON" : "OFF"}${
            w.reg?.raw ? ` (${w.reg.raw})` : ""
          }`,
        });
      }
    }

    if (flippedWidgets.length > 0) {
      setChangedWidgetIds(new Set(flippedWidgets));
      if (changeTimerRef.current !== null) clearTimeout(changeTimerRef.current);
      changeTimerRef.current = window.setTimeout(() => setChangedWidgetIds(new Set()), 3000);
    }

    const prevC = new Map(prev.controls.map((c) => [c.name, c.values]));
    for (const c of nextSnap.controls) {
      const oldV = prevC.get(c.name);
      if (oldV !== undefined && JSON.stringify(oldV) !== JSON.stringify(c.values)) {
        added.push({
          ts,
          kind: "CTL",
          summary: `${c.name}: ${oldV.join(",")} -> ${c.values.join(",")}`,
        });
      }
    }

    const prevS = new Map(prev.streams.map((s) => [`${s.direction}-${s.device}`, s.state]));
    for (const s of nextSnap.streams) {
      const k = `${s.direction}-${s.device}`;
      const oldSt = prevS.get(k);
      if (oldSt && oldSt !== s.state) {
        added.push({
          ts,
          kind: "STR",
          summary: `${s.name} (${s.direction}): ${oldSt} -> ${s.state}`,
        });
      }
    }

    if (added.length > 0) {
      setEvents((cur) => [...added, ...cur].slice(0, 250));
    }
  }, []);

  const applyIncomingSnapshot = useCallback(
    (snap: CardSnapshot) => {
      appendDiffEvents(snap);
      setSnapshot(snap);
      if (!tracerSrcId && snap.widgets.length > 0) setTracerSrcId(snap.widgets[0].id);
      if (!tracerDstId && snap.widgets.length > 0) setTracerDstId(snap.widgets[snap.widgets.length - 1].id);
      if (typeof snap.read_only === "boolean") setReadOnly(snap.read_only);
    },
    [appendDiffEvents, tracerSrcId, tracerDstId]
  );

  const startResize = useCallback(
    (kind: "left" | "right" | "bottom", startEv: React.MouseEvent) => {
      startEv.preventDefault();
      const startX = startEv.clientX;
      const startY = startEv.clientY;
      const initL = leftWidth;
      const initR = rightWidth;
      const initB = consoleHeight;

      const onMove = (ev: MouseEvent) => {
        if (kind === "left") setLeftWidth(Math.max(180, Math.min(400, initL + (ev.clientX - startX))));
        if (kind === "right") setRightWidth(Math.max(240, Math.min(500, initR - (ev.clientX - startX))));
        if (kind === "bottom") setConsoleHeight(Math.max(120, Math.min(440, initB - (ev.clientY - startY))));
      };
      const onUp = () => {
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    },
    [leftWidth, rightWidth, consoleHeight]
  );

  const handleIsolateWidget = useCallback((widgetId: string, mode: FocusMode) => {
    geomCacheRef.current = null;
    setActivePipeline(null);
    setFocusWidgetId(widgetId);
    setFocusComponent(null);
    setFocusMode(mode);
    setPreset("neighborhood");
  }, []);

  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      const tag = (ev.target as HTMLElement | null)?.tagName;
      if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === "k") {
        ev.preventDefault();
        searchRef.current?.focus();
        return;
      }
      if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
      if (ev.key.toLowerCase() === "f") setFitSeq((n) => n + 1);
      else if (ev.key === "1") setResetZoomSeq((n) => n + 1);
      else if (ev.key.toLowerCase() === "b") setShowConsole((v) => !v);
      else if (ev.key === "[") setShowLeft((v) => !v);
      else if (ev.key === "]") setShowRight((v) => !v);
      else if (ev.key.toLowerCase() === "r") {
        geomCacheRef.current = null;
        setShowPowerRails((v) => !v);
      } else if (ev.key.toLowerCase() === "t" && selectedWidgetId) {
        handleIsolateWidget(selectedWidgetId, "chain");
      } else if (ev.key === "ArrowRight" && selectedWidgetId) {
        const nxt = layout.edges.find((e) => e.srcId === selectedWidgetId);
        if (nxt) {
          setSelectedWidgetId(nxt.dstId);
          setFocusWidgetReq((prev) => ({ id: nxt.dstId, seq: (prev?.seq ?? 0) + 1 }));
        }
      } else if (ev.key === "ArrowLeft" && selectedWidgetId) {
        const prv = layout.edges.find((e) => e.dstId === selectedWidgetId);
        if (prv) {
          setSelectedWidgetId(prv.srcId);
          setFocusWidgetReq((prev) => ({ id: prv.srcId, seq: (prev?.seq ?? 0) + 1 }));
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedWidgetId, handleIsolateWidget, layout.edges]);

  useEffect(() => {
    let closed = false;
    let ws: WebSocket | null = null;
    let retryTimer: number | null = null;

    const loadInitial = async () => {
      try {
        const res = await fetch("/api/snapshot");
        if (res.ok) applyIncomingSnapshot(await res.json());
        const listRes = await fetch("/api/snapshots/list");
        if (listRes.ok) {
          const ldata = await listRes.json();
          setSavedLabels(ldata.labels ?? []);
        }
      } catch {
        // Retry via WS
      }
    };

    const connectWs = () => {
      if (closed) return;
      const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
      ws = new WebSocket(`${proto}//${window.location.host}/ws`);
      ws.onopen = () => setWsConnected(true);
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === "snapshot" && msg.snapshot) {
            applyIncomingSnapshot(msg.snapshot);
          } else if (msg.type === "mode") {
            setReadOnly(Boolean(msg.read_only));
          }
        } catch {
          // Ignore malformed WS message
        }
      };
      ws.onclose = () => {
        setWsConnected(false);
        if (!closed) retryTimer = window.setTimeout(connectWs, 1500);
      };
    };

    loadInitial();
    connectWs();
    return () => {
      closed = true;
      if (retryTimer !== null) clearTimeout(retryTimer);
      ws?.close();
    };
  }, [applyIncomingSnapshot]);

  const pipelineWidgetIds = useMemo(
    () => (activePipeline ? new Set(activePipeline.activeWidgetIds) : null),
    [activePipeline]
  );

  useEffect(() => {
    if (!snapshot) return;
    let cancelled = false;
    setRoutingBusy(true);
    computeSchematicLayout(
      snapshot,
      {
        groupByChip: preset === "chips" ? true : groupByChip,
        flowDirection,
        showPowerRails,
        activeOnly: preset === "active",
        showLearnedInactive: true,
        collapsedComponents: collapsed,
        focusComponent,
        focusWidgetId,
        focusMode,
        pipelineWidgetIds,
      },
      geomCacheRef.current
    )
      .then(({ layout: nextLayout, nextCache }) => {
        if (!cancelled) {
          geomCacheRef.current = nextCache;
          setLayout(nextLayout);
          setRoutingBusy(false);
        }
      })
      .catch(() => {
        if (!cancelled) setRoutingBusy(false);
      });
    return () => {
      cancelled = true;
    };
  }, [
    snapshot,
    preset,
    groupByChip,
    flowDirection,
    showPowerRails,
    collapsed,
    focusComponent,
    focusWidgetId,
    focusMode,
    pipelineWidgetIds,
  ]);

  const handleSetControl = useCallback(
    async (name: string, numid: number | null, values: Array<string | number | boolean>) => {
      try {
        const res = await fetch("/api/control", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name, numid, values }),
        });
        const data = await res.json();
        if (!res.ok) {
          setErrorBanner(data.error ?? `Control write failed (${res.status})`);
          return;
        }
        setErrorBanner(null);
        if (data.snapshot) applyIncomingSnapshot(data.snapshot);
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : "Network error writing control");
      }
    },
    [applyIncomingSnapshot]
  );

  const handleManualRefresh = useCallback(async () => {
    try {
      const res = await fetch("/api/snapshot");
      if (res.ok) applyIncomingSnapshot(await res.json());
    } catch {
      setErrorBanner("Failed to refresh snapshot");
    }
  }, [applyIncomingSnapshot]);

  const handleToggleCollapse = useCallback((component: string) => {
    geomCacheRef.current = null;
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(component)) next.delete(component);
      else next.add(component);
      return next;
    });
  }, []);

  const handleSelectPreset = useCallback(
    (nextPreset: ViewPreset) => {
      geomCacheRef.current = null;
      setActivePipeline(null);
      setPreset(nextPreset);
      if (!snapshot) return;
      if (nextPreset === "chips") {
        setCollapsed(new Set(snapshot.widgets.map((w) => w.component)));
        setFocusComponent(null);
        setFocusWidgetId(null);
        setFocusMode("none");
      } else if (nextPreset === "neighborhood") {
        const target = selectedComponent ?? snapshot.widgets[0]?.component ?? null;
        setCollapsed(new Set());
        setFocusWidgetId(null);
        setFocusComponent(target);
        setFocusMode("1hop");
      } else {
        setCollapsed(new Set());
        setFocusComponent(null);
        setFocusWidgetId(null);
        setFocusMode("none");
      }
    },
    [snapshot, selectedComponent]
  );

  const handleSelectPipeline = useCallback((pipeline: AudioPipeline | null) => {
    geomCacheRef.current = null;
    setActivePipeline(pipeline);
    setCollapsed(new Set());
    setFocusComponent(null);
    setFocusWidgetId(null);
    setFocusMode("none");
    setPreset(pipeline ? "active" : "active");
  }, []);

  const handleFocusComponent = useCallback((comp: string | null, mode: FocusMode) => {
    geomCacheRef.current = null;
    setActivePipeline(null);
    setFocusWidgetId(null);
    setFocusComponent(comp);
    setFocusMode(mode);
    setPreset(comp && mode !== "none" ? "neighborhood" : "active");
    if (comp) setSelectedComponent(comp);
  }, []);

  const handleToggleReadOnly = useCallback(async () => {
    const res = await fetch("/api/mode", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ read_only: !readOnly }),
    });
    if (res.ok) {
      const d = await res.json();
      setReadOnly(Boolean(d.read_only));
    }
  }, [readOnly]);

  const handleToggleStream = useCallback(
    async (streamName: string, currentlyRunning: boolean) => {
      const res = await fetch("/api/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ stream: streamName, active: !currentlyRunning }),
      });
      if (res.ok) {
        const d = await res.json();
        if (d.snapshot) applyIncomingSnapshot(d.snapshot);
      }
    },
    [applyIncomingSnapshot]
  );

  const handleDiagnose = useCallback(async (srcId: string, dstId: string) => {
    const res = await fetch("/api/diagnose", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ src_id: srcId, dst_id: dstId }),
    });
    if (res.ok) setDiagnosis(await res.json());
  }, []);

  const handleSaveSnapshot = useCallback(async (label: string) => {
    const res = await fetch("/api/snapshots/save", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label }),
    });
    if (res.ok) {
      const d = await res.json();
      setSavedLabels(d.labels ?? []);
    }
  }, []);

  const handleDiffSnapshots = useCallback(async (a: string, b: string) => {
    const res = await fetch("/api/snapshots/diff", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ a, b }),
    });
    if (res.ok) setSnapshotDiff(await res.json());
  }, []);

  const handleExportScript = useCallback(async (kind: "amixer" | "ucm" | "dot") => {
    const res = await fetch(`/api/export/${kind}`);
    if (res.ok) setExportedScript(await res.text());
  }, []);

  const handleExportDeltaUcm = useCallback(async (a: string, b: string) => {
    const res = await fetch("/api/export/ucm_diff", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ a, b }),
    });
    if (res.ok) setExportedScript(await res.text());
  }, []);

  const handleDownloadBundle = useCallback(async () => {
    try {
      const res = await fetch("/api/export/bundle");
      if (!res.ok) return;
      const text = await res.text();
      const blob = new Blob([text], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${snapshot?.card_name ?? "asoc"}_bundle.json`;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      setErrorBanner("Failed to export bundle");
    }
  }, [snapshot?.card_name]);

  const handleImportBundle = useCallback(
    async (jsonText: string) => {
      try {
        const res = await fetch("/api/snapshot/import", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: jsonText,
        });
        const d = await res.json();
        if (!res.ok) {
          setErrorBanner(d.error ?? "Bundle import failed");
          return;
        }
        setErrorBanner(null);
        if (d.snapshot) applyIncomingSnapshot(d.snapshot);
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : "Invalid bundle file");
      }
    },
    [applyIncomingSnapshot]
  );

  const handleClearImportedBundle = useCallback(async () => {
    const res = await fetch("/api/snapshot/import/clear", { method: "POST" });
    if (res.ok) {
      const d = await res.json();
      if (d.snapshot) applyIncomingSnapshot(d.snapshot);
    }
  }, [applyIncomingSnapshot]);

  const pathWidgetIds = useMemo(() => new Set(diagnosis?.path_widget_ids ?? []), [diagnosis]);
  const pathEdgeIds = useMemo(() => new Set(diagnosis?.path_edge_ids ?? []), [diagnosis]);
  const blockerWidgetIds = useMemo(
    () => new Set((diagnosis?.blockers ?? []).map((b) => b.node_id).filter(Boolean) as string[]),
    [diagnosis]
  );

  const selectedWidget: WidgetNodeData | null = useMemo(
    () => (snapshot && selectedWidgetId ? snapshot.widgets.find((w) => w.id === selectedWidgetId) ?? null : null),
    [snapshot, selectedWidgetId]
  );
  const selectedEdge: RouteEdgeData | null = useMemo(
    () => (snapshot && selectedEdgeId ? snapshot.edges.find((e) => e.id === selectedEdgeId) ?? null : null),
    [snapshot, selectedEdgeId]
  );

  if (!snapshot) {
    return (
      <div className="studio-shell" style={{ alignItems: "center", justifyContent: "center" }}>
        <div className="badge">Connecting to DAPM Studio backend...</div>
      </div>
    );
  }

  return (
    <div className="studio-shell">
      <header className="topbar">
        <div className="topbar-group">
          <div className="brand">
            <span className="brand-mark" />
            <span>DAPM_STUDIO</span>
          </div>
          <span className="badge">
            {snapshot.card_name}
            {snapshot.alsa_index !== null ? ` [hw:${snapshot.alsa_index}]` : ""}
          </span>
          <span className={`badge ${wsConnected ? "live" : "warn"}`}>
            {wsConnected ? `LIVE:${snapshot.collector_mode}` : "OFFLINE"}
          </span>
          {(snapshot.health_issues?.length ?? 0) > 0 && (
            <button
              className="btn danger"
              onClick={() => {
                setShowConsole(true);
                setRequestedConsoleTab((prev) => ({ tab: "triage", seq: (prev?.seq ?? 0) + 1 }));
              }}
              title="View automated ASoC / DAPM bring-up health triage"
            >
              <AlertTriangle size={12} />
              {snapshot.health_issues!.length} Triage
            </button>
          )}
          {snapshot.collector_mode === "simulator" &&
            snapshot.streams.map((st) => {
              const running = st.state === "RUNNING";
              return (
                <button
                  key={st.name}
                  className={`btn ${running ? "active" : ""}`}
                  onClick={() => handleToggleStream(st.name, running)}
                >
                  <Activity size={12} />
                  {st.name}
                </button>
              );
            })}
        </div>

        <div className="topbar-group">
          <div className="seg-group">
            <button
              className={`seg-btn ${preset === "active" && !activePipeline ? "active" : ""}`}
              onClick={() => handleSelectPreset("active")}
              title="Show only active powered paths (cleanest overview)"
            >
              Active
            </button>
            <button
              className={`seg-btn ${preset === "chips" ? "active" : ""}`}
              onClick={() => handleSelectPreset("chips")}
              title="Chip-level block architecture"
            >
              Chips
            </button>
            <button
              className={`seg-btn ${preset === "full" ? "active" : ""}`}
              onClick={() => handleSelectPreset("full")}
              title="Show all widgets (including inactive)"
            >
              All
            </button>
          </div>

          <button
            className={`btn ${groupByChip ? "cyan" : ""}`}
            onClick={() => {
              geomCacheRef.current = null;
              setGroupByChip((v) => !v);
            }}
            title="Toggle flat signal flow vs chip container boxes"
          >
            <Layers size={12} />
            {groupByChip ? "Chip Boxes" : "Flat"}
          </button>

          <button
            className="btn"
            onClick={() => {
              geomCacheRef.current = null;
              setFlowDirection((d) => (d === "RIGHT" ? "DOWN" : "RIGHT"));
            }}
            title="Switch layout flow direction (Horizontal vs Vertical)"
          >
            {flowDirection === "RIGHT" ? "→ Flow" : "↓ Flow"}
          </button>

          <button
            className={`btn ${wireStyle === "bezier" ? "cyan" : ""}`}
            onClick={() => setWireStyle((v) => (v === "bezier" ? "ortho" : "bezier"))}
            title="Switch between smooth Bezier curves and orthogonal wires"
          >
            <GitBranch size={12} />
            {wireStyle === "bezier" ? "Curved" : "Ortho"}
          </button>

          <button
            className={`btn ${showPowerRails ? "active" : ""}`}
            onClick={() => {
              geomCacheRef.current = null;
              setShowPowerRails((v) => !v);
            }}
            title="Show/Hide SUPPLY, CLOCK, and VMID rails (R)"
          >
            <Zap size={12} />
            Rails
          </button>

          <button
            className={`btn ${showEdgeLabels ? "cyan" : ""}`}
            onClick={() => setShowEdgeLabels((v) => !v)}
            title="Show/Hide wire control tags"
          >
            <Tag size={12} />
            Tags
          </button>

          <div className="search-box">
            <Search size={12} color="#8b909e" />
            <input
              ref={searchRef}
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="Find widget / 0x* (Ctrl+K)"
            />
          </div>
        </div>

        <div className="topbar-group">
          <button className="btn" onClick={() => setFitSeq((n) => n + 1)} title="Fit graph (F)">
            <Maximize2 size={12} />
            Fit
          </button>
          <button className="btn" onClick={handleManualRefresh} title="Force snapshot refresh">
            <RefreshCw size={12} />
          </button>
          <button
            className={`btn ${showLeft ? "cyan" : ""}`}
            onClick={() => setShowLeft((v) => !v)}
            title="Toggle left explorer ([)"
          >
            <PanelLeft size={12} />
          </button>
          <button
            className={`btn ${showConsole ? "cyan" : ""}`}
            onClick={() => setShowConsole((v) => !v)}
            title="Toggle bottom console / Reg Map / Tables (B)"
          >
            <PanelBottom size={12} />
          </button>
          <button
            className={`btn ${showRight ? "cyan" : ""}`}
            onClick={() => setShowRight((v) => !v)}
            title="Toggle right inspector (])"
          >
            <PanelRight size={12} />
          </button>
          <button
            className={`btn ${readOnly ? "danger" : "active"}`}
            onClick={handleToggleReadOnly}
            title="Toggle Read-Only vs Read-Write control mode"
          >
            {readOnly ? <Lock size={12} /> : <Unlock size={12} />}
            {readOnly ? "RO" : "RW"}
          </button>
        </div>
      </header>

      <div className="workspace-main">
        {showLeft && (
          <>
            <ComponentExplorer
              width={leftWidth}
              snapshot={snapshot}
              selectedComponent={selectedComponent}
              focusComponent={focusComponent}
              focusMode={focusMode}
              activePipelineId={activePipeline?.id ?? null}
              collapsedComponents={collapsed}
              onSelectPipeline={handleSelectPipeline}
              onSelectComponent={(comp) => {
                setSelectedComponent(comp);
                setSelectedWidgetId(null);
                setSelectedEdgeId(null);
              }}
              onFocusComponent={handleFocusComponent}
              onToggleCollapse={handleToggleCollapse}
            />
            <div className="resizer-v" onMouseDown={(e) => startResize("left", e)} />
          </>
        )}

        <div className="center-column">
          {snapshot.imported_preview && (
            <div
              style={{
                background: "#162638",
                borderBottom: "1px solid #38bdf8",
                color: "#bae6fd",
                padding: "4px 10px",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                fontFamily: "var(--font-mono)",
                fontSize: 11,
              }}
            >
              <span>PREVIEWING IMPORTED BUNDLE (READ-ONLY)</span>
              <button className="btn cyan" style={{ padding: "1px 8px" }} onClick={handleClearImportedBundle}>
                Back to Live/Sim
              </button>
            </div>
          )}

          {errorBanner && (
            <div
              style={{
                background: "#3b1519",
                borderBottom: "1px solid #f87171",
                color: "#fecaca",
                padding: "4px 10px",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                fontFamily: "var(--font-mono)",
                fontSize: 11,
              }}
            >
              <span>ERR: {errorBanner}</span>
              <button className="btn" style={{ padding: "1px 6px" }} onClick={() => setErrorBanner(null)}>
                Dismiss
              </button>
            </div>
          )}

          <SchematicCanvas
            layout={layout}
            readOnly={readOnly}
            showEdgeLabels={showEdgeLabels}
            wireStyle={wireStyle}
            flowDirection={flowDirection}
            searchQuery={searchText}
            selectedWidgetId={selectedWidgetId}
            selectedEdgeId={selectedEdgeId}
            selectedComponent={selectedComponent}
            pathWidgetIds={pathWidgetIds}
            pathEdgeIds={pathEdgeIds}
            blockerWidgetIds={blockerWidgetIds}
            changedWidgetIds={changedWidgetIds}
            focusWidgetRequest={focusWidgetReq}
            fitRequestSeq={fitSeq}
            resetZoomSeq={resetZoomSeq}
            onHoverStatus={setHoverInfo}
            onSelectWidget={(id) => {
              setSelectedWidgetId(id);
              if (id) {
                setSelectedEdgeId(null);
                setSelectedComponent(null);
              }
            }}
            onSelectEdge={(id) => {
              setSelectedEdgeId(id);
              if (id) {
                setSelectedWidgetId(null);
                setSelectedComponent(null);
              }
            }}
            onSelectComponent={(comp) => {
              setSelectedComponent(comp);
              if (comp) {
                setSelectedWidgetId(null);
                setSelectedEdgeId(null);
              }
            }}
            onToggleCollapse={handleToggleCollapse}
            onIsolateWidget={handleIsolateWidget}
            onSetTracerEndpoint={(role, wid) => {
              if (role === "src") setTracerSrcId(wid);
              else setTracerDstId(wid);
            }}
            onSetControl={handleSetControl}
          />

          {showConsole && (
            <>
              <div className="resizer-h" onMouseDown={(e) => startResize("bottom", e)} />
              <BottomConsole
                height={consoleHeight}
                snapshot={snapshot}
                events={events}
                readOnly={readOnly}
                requestedTab={requestedConsoleTab}
                onJumpToWidget={(wid) => {
                  setSelectedWidgetId(wid);
                  setSelectedEdgeId(null);
                  setSelectedComponent(null);
                  setFocusWidgetReq((prev) => ({ id: wid, seq: (prev?.seq ?? 0) + 1 }));
                }}
                onSetControl={handleSetControl}
              />
            </>
          )}
        </div>

        {showRight && (
          <>
            <div className="resizer-v" onMouseDown={(e) => startResize("right", e)} />
            <WorkbenchDrawer
              width={rightWidth}
              snapshot={snapshot}
              selectedWidget={selectedWidget}
              selectedEdge={selectedEdge}
              selectedComponent={selectedComponent}
              readOnly={readOnly}
              diagnosis={diagnosis}
              tracerSrcId={tracerSrcId}
              tracerDstId={tracerDstId}
              savedLabels={savedLabels}
              snapshotDiff={snapshotDiff}
              exportedScript={exportedScript}
              onChangeTracerEndpoints={(s, d) => {
                setTracerSrcId(s);
                setTracerDstId(d);
              }}
              onSelectWidget={(wid) => {
                setSelectedWidgetId(wid);
                setSelectedComponent(null);
                setSelectedEdgeId(null);
                setFocusWidgetReq((prev) => ({ id: wid, seq: (prev?.seq ?? 0) + 1 }));
              }}
              onSetControl={handleSetControl}
              onDiagnose={handleDiagnose}
              onSaveSnapshot={handleSaveSnapshot}
              onDiffSnapshots={handleDiffSnapshots}
              onExportScript={handleExportScript}
              onExportDeltaUcm={handleExportDeltaUcm}
              onDownloadBundle={handleDownloadBundle}
              onImportBundle={handleImportBundle}
            />
          </>
        )}
      </div>

      <footer className="statusbar">
        <div>
          <span>
            {layout.widgets.length} SHOWN ({snapshot.widgets.filter((w) => w.power).length}/{snapshot.widgets.length} ON)
          </span>
          <span> · </span>
          <span style={{ color: routingBusy ? "#eab308" : "#34d399" }}>
            {routingBusy ? "ELK ROUTING..." : "ELK READY"}
          </span>
          {activePipeline && (
            <>
              <span> · </span>
              <span style={{ color: "#38bdf8" }}>PIPE: {activePipeline.label}</span>
            </>
          )}
        </div>

        <div style={{ color: "#cbd5e1", overflow: "hidden", textOverflow: "ellipsis", maxWidth: "44%" }}>
          {hoverInfo.text}
        </div>

        <div>
          <span>({hoverInfo.wx}, {hoverInfo.wy})</span>
          <span> · </span>
          <span>F:Fit · T:Chain · B:Console · [ ] Docks</span>
        </div>
      </footer>
    </div>
  );
};
