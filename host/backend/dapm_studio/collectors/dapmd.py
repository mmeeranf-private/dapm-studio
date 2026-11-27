# SPDX-License-Identifier: MIT
"""Async collector talking NDJSON over stdio/SSH to `dapmd`."""

from __future__ import annotations

import asyncio
import json
import shlex
from typing import Any, Awaitable, Callable

from ..models import CardSnapshot, ControlInfo, PcmStreamInfo
from ..topology_cache import TopologyCache
from .base import _parse_controls_payload, _parse_streams_payload, fuse_raw_payload


def _validate_ssh_target(ssh_target: str) -> str:
    tgt = ssh_target.strip()
    if not tgt or tgt.startswith("-") or any(ch.isspace() for ch in tgt):
        raise ValueError(f"Invalid SSH target: {ssh_target!r}")
    return tgt


def _build_ssh_args(
    ssh_target: str,
    *,
    port: int | None = None,
    identity: str | None = None,
) -> list[str]:
    tgt = _validate_ssh_target(ssh_target)
    args = ["ssh", "-o", "BatchMode=yes", "-T"]
    if port is not None:
        args.extend(["-p", str(int(port))])
    if identity:
        args.extend(["-i", identity])
    args.extend(["--", tgt])
    return args


class DapmdTargetCollector:
    """Async collector communicating with `dapmd --stdio` locally or over SSH."""

    mode = "dapmd"

    def __init__(
        self,
        argv: list[str],
        cache: TopologyCache | None = None,
        *,
        cleanup_ssh_args: list[str] | None = None,
        staged_remote_dir: str | None = None,
    ) -> None:
        self.argv = argv
        self.cache = cache
        self._cleanup_ssh_args = cleanup_ssh_args
        self._staged_remote_dir = staged_remote_dir
        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._req_id = 0
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._on_snapshot: Callable[[CardSnapshot], Awaitable[None]] | None = None
        self._cards: list[dict[str, Any]] = []
        self._latest_snapshot: CardSnapshot | None = None
        self._raw_widgets: dict[tuple[str, str], str] = {}
        self._bias_levels: dict[str, str] = {}
        self._controls: list[ControlInfo] = []
        self._streams: list[PcmStreamInfo] = []
        self._card_name: str = ""
        self._alsa_index: int | None = None
        self._ready_event = asyncio.Event()
        self.last_error: str | None = None

    @classmethod
    def for_ssh(
        cls,
        ssh_target: str,
        *,
        remote_bin: str = "dapmd",
        card: str | None = None,
        interval_ms: int = 350,
        use_sudo: bool = False,
        ssh_port: int | None = None,
        ssh_identity: str | None = None,
        staged_remote_dir: str | None = None,
        cache: TopologyCache | None = None,
    ) -> "DapmdTargetCollector":
        remote_parts = [remote_bin, "--stdio", "--interval-ms", str(interval_ms)]
        if card:
            remote_parts.extend(["--card", card])
        remote_cmd = " ".join(shlex.quote(p) for p in remote_parts)
        if use_sudo:
            remote_cmd = f"sudo -n {remote_cmd}"
        ssh_base = _build_ssh_args(ssh_target, port=ssh_port, identity=ssh_identity)
        argv = [*ssh_base, remote_cmd]
        return cls(
            argv,
            cache=cache,
            cleanup_ssh_args=ssh_base if staged_remote_dir else None,
            staged_remote_dir=staged_remote_dir,
        )

    async def start(
        self,
        on_snapshot: Callable[[CardSnapshot], Awaitable[None]] | None = None,
    ) -> None:
        self._on_snapshot = on_snapshot
        self._proc = await asyncio.create_subprocess_exec(
            *self.argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._reader_task = asyncio.create_task(self._read_loop())
        await asyncio.wait_for(self._ready_event.wait(), timeout=5.0)
        try:
            resp = await self._send_cmd("list_cards")
            self._cards = list(resp.get("cards", []))
        except Exception:
            self._cards = []

    async def stop(self) -> None:
        if self._proc and self._proc.stdin and not self._proc.stdin.is_closing():
            try:
                self._proc.stdin.write(b'{"id":0,"cmd":"quit"}\n')
                await self._proc.stdin.drain()
            except OSError:
                pass
        if self._proc and self._proc.returncode is None:
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=0.6)
            except asyncio.TimeoutError:
                self._proc.terminate()
                try:
                    await asyncio.wait_for(self._proc.wait(), timeout=0.6)
                except asyncio.TimeoutError:
                    self._proc.kill()
                    await self._proc.wait()
        if self._reader_task:
            self._reader_task.cancel()
            try:
                await self._reader_task
            except asyncio.CancelledError:
                pass
        if self._cleanup_ssh_args and self._staged_remote_dir:
            try:
                rm_proc = await asyncio.create_subprocess_exec(
                    *self._cleanup_ssh_args,
                    f"rm -rf {shlex.quote(self._staged_remote_dir)}",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await asyncio.wait_for(rm_proc.wait(), timeout=3.0)
            except Exception:
                pass

    async def _send_cmd(self, cmd: str, **kwargs: Any) -> dict[str, Any]:
        if not self._proc or not self._proc.stdin:
            raise RuntimeError("dapmd process is not running")
        self._req_id += 1
        req_id = self._req_id
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[req_id] = fut
        msg = {"id": req_id, "cmd": cmd, **kwargs}
        self._proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        await self._proc.stdin.drain()
        return await asyncio.wait_for(fut, timeout=5.0)

    def _rebuild_from_state(self) -> CardSnapshot:
        raw_list = [
            {"component": comp, "name": name, "raw": raw}
            for (comp, name), raw in sorted(self._raw_widgets.items())
        ]
        snap = fuse_raw_payload(
            card_name=self._card_name,
            alsa_index=self._alsa_index,
            collector_mode=self.mode,
            raw_widgets=raw_list,
            bias_levels=dict(self._bias_levels),
            controls=list(self._controls),
            streams=list(self._streams),
            cache=self.cache,
        )
        self._latest_snapshot = snap
        return snap

    async def _read_loop(self) -> None:
        assert self._proc and self._proc.stdout
        while True:
            raw_line = await self._proc.stdout.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue

            mtype = msg.get("type")
            req_id = msg.get("id")

            if mtype == "hello":
                self._ready_event.set()
            elif mtype == "snapshot":
                self._ready_event.set()
                self._card_name = str(msg["card"])
                self._alsa_index = msg.get("alsa_index")
                self._bias_levels = dict(msg.get("bias_levels", {}))
                self._raw_widgets = {
                    (str(w["component"]), str(w["name"])): str(w["raw"])
                    for w in msg.get("widgets", [])
                }
                self._controls = _parse_controls_payload(msg)
                self._streams = _parse_streams_payload(msg)
                snap = self._rebuild_from_state()
                if req_id in self._pending and not self._pending[req_id].done():
                    self._pending.pop(req_id).set_result(msg)
                if self._on_snapshot:
                    await self._on_snapshot(snap)
            elif mtype == "dapm_diff":
                if self._card_name and msg.get("card") == self._card_name:
                    for w in msg.get("changed_widgets", []):
                        self._raw_widgets[(str(w["component"]), str(w["name"]))] = str(w["raw"])
                    for w in msg.get("removed_widgets", []):
                        self._raw_widgets.pop((str(w["component"]), str(w["name"])), None)
                    if isinstance(msg.get("bias_levels"), dict):
                        self._bias_levels = dict(msg["bias_levels"])
                    snap = self._rebuild_from_state()
                    if self._on_snapshot:
                        await self._on_snapshot(snap)
            elif mtype == "ctl_event":
                asyncio.create_task(self._refresh_async())
            elif mtype in ("cards", "ctl_ack", "pong"):
                if req_id in self._pending and not self._pending[req_id].done():
                    self._pending.pop(req_id).set_result(msg)
            elif mtype == "error":
                if req_id in self._pending and not self._pending[req_id].done():
                    self._pending.pop(req_id).set_exception(
                        RuntimeError(msg.get("message", "dapmd error"))
                    )

    async def _refresh_async(self) -> None:
        try:
            await self._send_cmd("snapshot")
        except Exception:
            pass

    def list_cards(self) -> list[dict[str, Any]]:
        return list(self._cards)

    def get_snapshot(self, card_name: str | None = None) -> CardSnapshot:
        if self._latest_snapshot is None:
            raise RuntimeError("No snapshot received from dapmd yet")
        return self._latest_snapshot

    async def get_snapshot_async(self, card_name: str | None = None) -> CardSnapshot:
        if card_name and card_name != self._card_name:
            await self._send_cmd("select_card", card=card_name)
        elif self._latest_snapshot is None:
            await self._send_cmd("snapshot")
        assert self._latest_snapshot is not None
        return self._latest_snapshot

    def set_control(
        self,
        *,
        name: str | None = None,
        numid: int | None = None,
        values: list[Any],
    ) -> ControlInfo:
        raise RuntimeError("Use set_control_async on DapmdTargetCollector")

    async def set_control_async(
        self,
        *,
        name: str | None = None,
        numid: int | None = None,
        values: list[Any],
    ) -> ControlInfo:
        str_vals = [
            ("on" if v else "off") if isinstance(v, bool) else str(v)
            for v in values
        ]
        await self._send_cmd(
            "set_ctl",
            numid=numid or 0,
            name=name or "",
            values=str_vals,
        )
        await self._send_cmd("snapshot")
        for ctl in self._controls:
            if (numid is not None and ctl.numid == numid) or (name and ctl.name == name):
                return ctl
        return ControlInfo(name=name or f"numid:{numid}", ctl_type="INT", count=len(values), values=values, numid=numid)
