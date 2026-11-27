// SPDX-License-Identifier: MIT
import React, { useMemo } from "react";
import type { CardSnapshot, WidgetNodeData } from "../types";

export interface RegMapViewProps {
  snapshot: CardSnapshot;
  onJumpToWidget: (widgetId: string) => void;
}

interface RegisterGroup {
  component: string;
  regAddrNum: number;
  regLabel: string;
  bitCount: number;
  bits: Array<{ bit: number; widgets: WidgetNodeData[] }>;
}

export const RegMapView: React.FC<RegMapViewProps> = ({ snapshot, onJumpToWidget }) => {
  const groups = useMemo<RegisterGroup[]>(() => {
    const byKey = new Map<string, { component: string; regAddrNum: number; regLabel: string; widgets: WidgetNodeData[] }>();

    for (const w of snapshot.widgets) {
      if (!w.reg || (!w.reg.reg_hex && !w.reg.reg)) continue;
      const addrStr = w.reg.reg_hex ?? w.reg.reg ?? "0";
      const addrNum = addrStr.startsWith("0x")
        ? Number.parseInt(addrStr, 16)
        : Number.parseInt(addrStr, 10);
      const regLabel = w.reg.reg && w.reg.reg_hex ? `R${w.reg.reg} (${w.reg.reg_hex})` : addrStr;
      const key = `${w.component}::${regLabel}`;
      const g = byKey.get(key) ?? {
        component: w.component,
        regAddrNum: Number.isNaN(addrNum) ? 0 : addrNum,
        regLabel,
        widgets: [],
      };
      g.widgets.push(w);
      byKey.set(key, g);
    }

    const out: RegisterGroup[] = [];
    for (const g of byKey.values()) {
      let maxMask = 0xff;
      for (const w of g.widgets) {
        if (w.reg?.mask) {
          const m = Number.parseInt(w.reg.mask, 16);
          if (!Number.isNaN(m) && m > 0xff) maxMask = 0xffff;
        }
      }
      const bitCount = maxMask > 0xff ? 16 : 8;
      const bits: Array<{ bit: number; widgets: WidgetNodeData[] }> = [];
      for (let b = bitCount - 1; b >= 0; b--) {
        const bitFlag = 1 << b;
        const owners = g.widgets.filter((w) => {
          if (!w.reg?.mask) return false;
          const m = Number.parseInt(w.reg.mask, 16);
          return !Number.isNaN(m) && (m & bitFlag) !== 0;
        });
        bits.push({ bit: b, widgets: owners });
      }
      out.push({
        component: g.component,
        regAddrNum: g.regAddrNum,
        regLabel: g.regLabel,
        bitCount,
        bits,
      });
    }

    return out.sort(
      (a, b) => a.component.localeCompare(b.component) || a.regAddrNum - b.regAddrNum
    );
  }, [snapshot.widgets]);

  if (groups.length === 0) {
    return (
      <div style={{ color: "#8b909e", padding: 8 }}>
        No widgets on this card report hardware register/mask fields in debugfs.
      </div>
    );
  }

  return (
    <div>
      {groups.map((rg) => (
        <div className="reg-row" key={`${rg.component}::${rg.regLabel}`}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span>
              <strong style={{ color: "#38bdf8" }}>{rg.regLabel}</strong>{" "}
              <span style={{ color: "#8b909e" }}>· {rg.component}</span>
            </span>
            <span style={{ color: "#8b909e", fontSize: 10 }}>
              {rg.bits.filter((b) => b.widgets.some((w) => w.power)).length} active bits
            </span>
          </div>
          <div className="bit-grid">
            {rg.bits.map((b) => {
              const anyOn = b.widgets.some((w) => w.power);
              const owned = b.widgets.length > 0;
              const cls = anyOn ? "bit-cell on" : owned ? "bit-cell off-owned" : "bit-cell";
              const title = owned
                ? `Bit ${b.bit}: ` + b.widgets.map((w) => `${w.name} (${w.power ? "ON" : "OFF"})`).join(", ")
                : `Bit ${b.bit}: unassigned by DAPM`;
              return (
                <div
                  key={b.bit}
                  className={cls}
                  title={title}
                  onClick={() => {
                    if (b.widgets[0]) onJumpToWidget(b.widgets[0].id);
                  }}
                >
                  <div>b{b.bit}</div>
                  <div style={{ fontSize: 8, opacity: 0.9 }}>
                    {owned ? b.widgets[0].name.slice(0, 10) : "-"}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
};
