# SPDX-License-Identifier: MIT
"""Persistent host-side topology cache to retain routes hidden when !p->connect."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .models import RouteEdge, WidgetNode


class TopologyCache:
    """Stores learned edges per card + widget-set signature across snapshots."""

    def __init__(self, cache_dir: str | Path | None = None) -> None:
        if cache_dir is None:
            cache_dir = Path.home() / ".cache" / "dapm-studio"
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _cache_file(self, card_name: str, widgets: dict[str, WidgetNode]) -> Path:
        sig_input = "|".join(sorted(widgets.keys()))
        digest = hashlib.sha256(f"{card_name}::{sig_input}".encode("utf-8")).hexdigest()[:16]
        safe_card = "".join(c if c.isalnum() or c in "-_." else "_" for c in card_name)
        return self.cache_dir / f"{safe_card}_{digest}.json"

    def learn_and_merge(
        self,
        card_name: str,
        widgets: dict[str, WidgetNode],
        live_edges: dict[str, RouteEdge],
    ) -> dict[str, RouteEdge]:
        """Record live edges into cache and return merged live + learned_inactive edges."""
        path = self._cache_file(card_name, widgets)
        known: dict[str, dict] = {}
        if path.is_file():
            try:
                known = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                known = {}

        # Update cache with all currently observed edges
        changed = False
        for edge_id, edge in live_edges.items():
            entry = {
                "id": edge.id,
                "src_id": edge.src_id,
                "dst_id": edge.dst_id,
                "src_component": edge.src_component,
                "src_widget": edge.src_widget,
                "dst_component": edge.dst_component,
                "dst_widget": edge.dst_widget,
                "control_name": edge.control_name,
                "is_static": edge.is_static,
                "is_dependency": edge.is_dependency,
            }
            if known.get(edge_id) != entry:
                known[edge_id] = entry
                changed = True

        if changed or (known and not path.exists()):
            path.write_text(json.dumps(known, indent=2, sort_keys=True), encoding="utf-8")

        merged = dict(live_edges)
        for edge_id, entry in known.items():
            if edge_id in merged:
                continue
            # Only restore if both endpoints exist in the current card widget set
            if entry["src_id"] in widgets and entry["dst_id"] in widgets:
                merged[edge_id] = RouteEdge(
                    id=entry["id"],
                    src_id=entry["src_id"],
                    dst_id=entry["dst_id"],
                    src_component=entry["src_component"],
                    src_widget=entry["src_widget"],
                    dst_component=entry["dst_component"],
                    dst_widget=entry["dst_widget"],
                    control_name=entry["control_name"],
                    state="learned_inactive",
                    is_static=bool(entry.get("is_static", False)),
                    is_dependency=bool(entry.get("is_dependency", False)),
                )
        return merged
