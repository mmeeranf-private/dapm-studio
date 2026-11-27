# SPDX-License-Identifier: MIT
"""Offline debugfs snapshot directory collector."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from ..classifier import classify_widgets_and_edges
from ..ctl_parser import parse_amixer_contents, parse_tinymix_contents
from ..debugfs_parser import parse_debugfs_directory, parse_dpcm_text
from ..diagnostics import analyze_card_health
from ..models import CardSnapshot, ControlInfo, DpcmLinkInfo
from ..resolver import resolve_controls
from ..topology_cache import TopologyCache


class SnapshotDirCollector:
    """Read-only collector for captured debugfs (+ optional amixer/tinymix) folders."""

    mode = "snapshot_dir"

    def __init__(self, card_dir: str | Path, cache: TopologyCache | None = None) -> None:
        self.card_dir = Path(card_dir)
        self.cache = cache

    def list_cards(self) -> list[dict[str, Any]]:
        return [
            {
                "debugfs_name": self.card_dir.name,
                "alsa_index": None,
                "alsa_id": self.card_dir.name,
                "longname": str(self.card_dir),
            }
        ]

    def get_snapshot(self, card_name: str | None = None) -> CardSnapshot:
        widgets, bias_levels, live_edges, diagnostics = parse_debugfs_directory(self.card_dir)
        controls: list[ControlInfo] = []

        amixer_file = self.card_dir / "amixer_contents.txt"
        tinymix_file = self.card_dir / "tinymix_contents.txt"
        if amixer_file.is_file():
            controls = parse_amixer_contents(amixer_file.read_text(encoding="utf-8", errors="replace"))
        elif tinymix_file.is_file():
            controls = parse_tinymix_contents(tinymix_file.read_text(encoding="utf-8", errors="replace"))

        edges = live_edges
        if self.cache is not None:
            edges = self.cache.learn_and_merge(self.card_dir.name, widgets, live_edges)

        dpcm_file = self.card_dir / "dpcm"
        dpcm_links: list[DpcmLinkInfo] = []
        if dpcm_file.is_file():
            dpcm_links = parse_dpcm_text(dpcm_file.read_text(encoding="utf-8", errors="replace"))

        bindings = resolve_controls(widgets, edges, controls)
        classify_widgets_and_edges(widgets, edges, controls, bindings)

        snap = CardSnapshot(
            card_name=self.card_dir.name,
            alsa_index=None,
            timestamp_ms=int(time.time() * 1000),
            collector_mode=self.mode,
            bias_levels=bias_levels,
            widgets=widgets,
            edges=edges,
            controls=controls,
            bindings=bindings,
            streams=[],
            diagnostics=diagnostics,
            dpcm_links=dpcm_links,
        )
        snap.health_issues = analyze_card_health(snap)
        return snap

    def set_control(
        self,
        *,
        name: str | None = None,
        numid: int | None = None,
        values: list[Any],
    ) -> ControlInfo:
        raise PermissionError("Snapshot directory mode is read-only")
