# SPDX-License-Identifier: MIT
"""In-memory DAPM simulator collector."""

from __future__ import annotations

from typing import Any

from ..models import CardSnapshot, ControlInfo
from ..simulator import DapmSimulator
from ..topology_cache import TopologyCache


class SimulatorCollector:
    """Interactive in-memory simulator implementing BaseCollector."""

    mode = "simulator"

    def __init__(self, cache: TopologyCache | None = None) -> None:
        self.sim = DapmSimulator(cache=cache)

    def list_cards(self) -> list[dict[str, Any]]:
        return [
            {
                "debugfs_name": self.sim.card_name,
                "alsa_index": self.sim.alsa_index,
                "alsa_id": "EmbeddedAudioDK",
                "longname": "Embedded Audio DK (Simulated SoC + CS42L51)",
            }
        ]

    def get_snapshot(self, card_name: str | None = None) -> CardSnapshot:
        return self.sim.build_snapshot()

    def set_control(
        self,
        *,
        name: str | None = None,
        numid: int | None = None,
        values: list[Any],
    ) -> ControlInfo:
        return self.sim.set_control(name=name, numid=numid, values=values)
