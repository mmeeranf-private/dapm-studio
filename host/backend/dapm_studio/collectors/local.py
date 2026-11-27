# SPDX-License-Identifier: MIT
"""Zero-SSH collector reading the local host's Linux ASoC debugfs and ALSA controls directly."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Awaitable, Callable

from ..models import CardSnapshot, ControlInfo
from ..topology_cache import TopologyCache
from .base import parse_ndjson_snapshot
from .ssh_shell import SshShellCollector, _default_shell_collector_path


class LocalCollector:
    """Async collector running `dapm_collect.sh` locally on the host Linux system."""

    mode = "local"

    def __init__(
        self,
        *,
        card: str | None = None,
        use_sudo: bool = False,
        poll_interval_s: float = 1.5,
        script_path: Path | None = None,
        cache: TopologyCache | None = None,
        debugfs_root: str | None = None,
        proc_asound: str | None = None,
    ) -> None:
        self.card = card
        self.use_sudo = use_sudo
        self.poll_interval_s = poll_interval_s
        self.cache = cache
        self.debugfs_root = debugfs_root
        self.proc_asound = proc_asound
        if script_path is None:
            script_path = _default_shell_collector_path()
        self.script_text = script_path.read_text(encoding="utf-8")
        self._latest: CardSnapshot | None = None
        self._last_sig: str | None = None
        self._poll_task: asyncio.Task[None] | None = None
        self._on_snapshot: Callable[[CardSnapshot], Awaitable[None]] | None = None
        self._ctl_tool: str = "amixer"
        self.last_error: str | None = None

    async def start(
        self,
        on_snapshot: Callable[[CardSnapshot], Awaitable[None]] | None = None,
    ) -> None:
        self._on_snapshot = on_snapshot
        await self._run_local_collect()
        self._poll_task = asyncio.create_task(self._poll_loop())

    async def stop(self) -> None:
        if self._poll_task:
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass

    async def _poll_loop(self) -> None:
        while True:
            await asyncio.sleep(self.poll_interval_s)
            try:
                prev_sig = self._last_sig
                snap = await self._run_local_collect()
                if self._on_snapshot and self._last_sig != prev_sig:
                    await self._on_snapshot(snap)
            except Exception as exc:
                self.last_error = str(exc)

    async def _run_local_collect(self, card: str | None = None) -> CardSnapshot:
        target_card = card or self.card or ""
        argv = ["sh", "-s"]
        if target_card:
            argv.extend(["--", target_card])
        if self.use_sudo:
            argv = ["sudo", "-n", *argv]
        env = None
        if self.debugfs_root or self.proc_asound:
            env = dict(os.environ)
            if self.debugfs_root:
                env["DAPM_DEBUGFS_ROOT"] = self.debugfs_root
            if self.proc_asound:
                env["DAPM_PROC_ASOUND"] = self.proc_asound
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout, stderr = await proc.communicate(self.script_text.encode("utf-8"))
        if proc.returncode != 0:
            err = f"Local collector failed: {stderr.decode('utf-8', errors='replace').strip()}"
            self.last_error = err
            raise RuntimeError(err)

        snap_msg: dict[str, Any] | None = None
        for line in stdout.decode("utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            msg = json.loads(line)
            if msg.get("type") == "error":
                err = msg.get("message", "Local collector error")
                self.last_error = err
                raise RuntimeError(err)
            if msg.get("type") == "snapshot":
                snap_msg = msg
        if snap_msg is None:
            self.last_error = "Local collector did not emit a snapshot"
            raise RuntimeError(self.last_error)

        self._ctl_tool = "tinymix" if snap_msg.get("controls_format") == "tinymix_text" else "amixer"
        self._last_sig = SshShellCollector._snapshot_signature(snap_msg)
        self._latest = parse_ndjson_snapshot(snap_msg, cache=self.cache)
        if not self._latest.controls and snap_msg.get("controls_warning"):
            self.last_error = str(snap_msg["controls_warning"])
        else:
            self.last_error = None
        return self._latest

    def list_cards(self) -> list[dict[str, Any]]:
        if self._latest is None:
            return []
        return [
            {
                "debugfs_name": self._latest.card_name,
                "alsa_index": self._latest.alsa_index,
                "alsa_id": self._latest.card_name,
                "longname": f"local:{self._latest.card_name}",
            }
        ]

    def get_snapshot(self, card_name: str | None = None) -> CardSnapshot:
        if self._latest is None:
            raise RuntimeError("Call get_snapshot_async first")
        return self._latest

    async def get_snapshot_async(self, card_name: str | None = None) -> CardSnapshot:
        return await self._run_local_collect(card_name)

    def set_control(
        self,
        *,
        name: str | None = None,
        numid: int | None = None,
        values: list[Any],
    ) -> ControlInfo:
        raise RuntimeError("Use set_control_async on LocalCollector")

    async def set_control_async(
        self,
        *,
        name: str | None = None,
        numid: int | None = None,
        values: list[Any],
    ) -> ControlInfo:
        snap = self._latest or await self._run_local_collect()
        card_idx = snap.alsa_index if snap.alsa_index is not None else 0

        if self._ctl_tool == "tinymix":
            target_ctl = str(int(numid)) if numid is not None else str(name)
            formatted_vals = [
                ("1" if v else "0") if isinstance(v, bool) else str(v)
                for v in values
            ]
            argv = ["tinymix", "-D", str(card_idx), "set", target_ctl, *formatted_vals]
        else:
            val_args = ",".join(
                ("on" if v else "off") if isinstance(v, bool) else str(v)
                for v in values
            )
            # execve passes argv directly without a shell, so do not add shell quotes around name.
            selector = f"numid={int(numid)}" if numid is not None else f"name={name}"
            argv = ["amixer", "-c", str(card_idx), "cset", selector, val_args]

        if self.use_sudo:
            argv = ["sudo", "-n", *argv]
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"{self._ctl_tool} set failed: {stderr.decode('utf-8', errors='replace').strip()}")
        updated = await self._run_local_collect()
        for ctl in updated.controls:
            if (numid is not None and ctl.numid == numid) or (name and ctl.name == name):
                return ctl
        return ControlInfo(name=name or f"numid:{numid}", ctl_type="INT", count=len(values), values=values, numid=numid)
