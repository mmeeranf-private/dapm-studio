# SPDX-License-Identifier: MIT
"""Unified collector package re-exporting all DAPM target and simulator collectors."""

from __future__ import annotations

from .base import BaseCollector, _parse_controls_payload, _parse_streams_payload, fuse_raw_payload, parse_ndjson_snapshot
from .bundle import BundleCollector, snapshot_from_payload
from .dapmd import DapmdTargetCollector, _build_ssh_args, _validate_ssh_target
from .local import LocalCollector
from .simulator import SimulatorCollector
from .snapshot import SnapshotDirCollector
from .ssh_shell import SshShellCollector, _default_shell_collector_path, resolve_ssh_collector

__all__ = [
    "BaseCollector",
    "BundleCollector",
    "DapmdTargetCollector",
    "LocalCollector",
    "SimulatorCollector",
    "SnapshotDirCollector",
    "SshShellCollector",
    "fuse_raw_payload",
    "parse_ndjson_snapshot",
    "resolve_ssh_collector",
    "snapshot_from_payload",
]
