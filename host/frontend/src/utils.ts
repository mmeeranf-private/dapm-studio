// SPDX-License-Identifier: MIT
import type { ControlInfo } from "./types";

export function formatControlDb(ctl: ControlInfo, rawVal: number): string {
  if (!ctl.db_scale) return `${rawVal}`;
  if (ctl.db_scale.mute && ctl.min_val !== null && rawVal <= ctl.min_val) {
    return "MUTE";
  }
  const base = ctl.min_val ?? 0;
  const db = ctl.db_scale.min_db + (rawVal - base) * ctl.db_scale.step_db;
  return `${db.toFixed(1)} dB`;
}

export function formatAmixerCset(cardIndex: number | null, ctl: ControlInfo): string {
  const idx = cardIndex ?? 0;
  const vals = ctl.values
    .map((v) =>
      ctl.ctl_type === "BOOL" ? (v ? "on" : "off") : ctl.ctl_type === "ENUM" ? `'${v}'` : String(v)
    )
    .join(",");
  return `amixer -c ${idx} cset name='${ctl.name}' ${vals}`;
}
