# SPDX-License-Identifier: MIT
"""Unified collector abstractions (Simulator, SnapshotDir, dapmd NDJSON, and SSH Shell)."""

from __future__ import annotations

import asyncio
import importlib.resources
import json
import os
import shlex
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol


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


def _default_shell_collector_path() -> Path:
    try:
        pkg_script = Path(str(importlib.resources.files("dapm_studio").joinpath("_assets", "dapm_collect.sh")))
        if pkg_script.is_file():
            return pkg_script
    except Exception:
        pass
    return Path(__file__).resolve().parents[3] / "target" / "collector_sh" / "dapm_collect.sh"

from .classifier import classify_widgets_and_edges
from .ctl_parser import parse_amixer_contents, parse_dapmd_controls, parse_tinymix_contents
from .debugfs_parser import build_edges_from_widgets, parse_debugfs_directory, parse_widget_text
from .models import CardSnapshot, ControlInfo, PcmStreamInfo, WidgetNode
from .resolver import resolve_controls
from .simulator import DapmSimulator
from .topology_cache import TopologyCache


class BaseCollector(Protocol):
    """Abstract interface implemented by every DAPM snapshot/control provider."""

    mode: str

    def list_cards(self) -> list[dict[str, Any]]:
        ...

    def get_snapshot(self, card_name: str | None = None) -> CardSnapshot:
        ...

    def set_control(
        self,
        *,
        name: str | None = None,
        numid: int | None = None,
        values: list[Any],
    ) -> ControlInfo:
        ...


def fuse_raw_payload(
    *,
    card_name: str,
    alsa_index: int | None,
    collector_mode: str,
    raw_widgets: list[dict[str, str]],
    bias_levels: dict[str, str],
    controls: list[ControlInfo],
    streams: list[PcmStreamInfo] | None = None,
    cache: TopologyCache | None = None,
) -> CardSnapshot:
    """Run canonical parsing, control resolution, classification, and cache merging."""
    widgets: dict[str, WidgetNode] = {}
    for w in raw_widgets:
        node = parse_widget_text(w.get("component"), w["name"], w["raw"])
        widgets[node.id] = node

    live_edges, diagnostics = build_edges_from_widgets(widgets)
    edges = live_edges
    if cache is not None:
        edges = cache.learn_and_merge(card_name, widgets, live_edges)

    bindings = resolve_controls(widgets, edges, controls)
    classify_widgets_and_edges(widgets, edges, controls, bindings)

    return CardSnapshot(
        card_name=card_name,
        alsa_index=alsa_index,
        timestamp_ms=int(time.time() * 1000),
        collector_mode=collector_mode,
        bias_levels=bias_levels,
        widgets=widgets,
        edges=edges,
        controls=controls,
        bindings=bindings,
        streams=streams or [],
        diagnostics=diagnostics,
    )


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

        bindings = resolve_controls(widgets, edges, controls)
        classify_widgets_and_edges(widgets, edges, controls, bindings)

        return CardSnapshot(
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
        )

    def set_control(
        self,
        *,
        name: str | None = None,
        numid: int | None = None,
        values: list[Any],
    ) -> ControlInfo:
        raise PermissionError("Snapshot directory mode is read-only")


def _parse_controls_payload(msg: dict[str, Any]) -> list[ControlInfo]:
    fmt = msg.get("controls_format", "dapmd_json")
    raw_ctls = msg.get("controls", [])
    if fmt == "dapmd_json" and isinstance(raw_ctls, list):
        return parse_dapmd_controls(raw_ctls)
    if fmt == "amixer_text" and isinstance(raw_ctls, str):
        return parse_amixer_contents(raw_ctls)
    if fmt == "tinymix_text" and isinstance(raw_ctls, str):
        return parse_tinymix_contents(raw_ctls)
    return []


def _parse_streams_payload(msg: dict[str, Any]) -> list[PcmStreamInfo]:
    return [
        PcmStreamInfo(
            device=int(s.get("device", 0)),
            subdevice=int(s.get("subdevice", 0)),
            direction=str(s.get("direction", "playback")),
            name=str(s.get("name", "")),
            state=str(s.get("state", "UNKNOWN")),
            owner_pid=s.get("owner_pid"),
            rate=s.get("rate"),
            format=s.get("format"),
            channels=s.get("channels"),
        )
        for s in msg.get("streams", [])
    ]


def parse_ndjson_snapshot(msg: dict[str, Any], cache: TopologyCache | None = None) -> CardSnapshot:
    """Convert an NDJSON 'snapshot' message from dapmd or collector_sh into a CardSnapshot."""
    return fuse_raw_payload(
        card_name=str(msg["card"]),
        alsa_index=msg.get("alsa_index"),
        collector_mode=str(msg.get("collector", "target")),
        raw_widgets=msg.get("widgets", []),
        bias_levels=dict(msg.get("bias_levels", {})),
        controls=_parse_controls_payload(msg),
        streams=_parse_streams_payload(msg),
        cache=cache,
    )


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
                # Refresh full controls + snapshot whenever a control changes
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


class SshShellCollector:
    """Zero-install target collector running POSIX sh (`dapm_collect.sh`) over SSH."""

    mode = "ssh_shell"

    def __init__(
        self,
        ssh_target: str,
        *,
        card: str | None = None,
        use_sudo: bool = False,
        ssh_port: int | None = None,
        ssh_identity: str | None = None,
        poll_interval_s: float = 1.5,
        script_path: Path | None = None,
        cache: TopologyCache | None = None,
    ) -> None:
        self.ssh_target = _validate_ssh_target(ssh_target)
        self.card = card
        self.use_sudo = use_sudo
        self.ssh_port = ssh_port
        self.ssh_identity = ssh_identity
        self.poll_interval_s = poll_interval_s
        self.cache = cache
        if script_path is None:
            script_path = _default_shell_collector_path()
        self.script_text = script_path.read_text(encoding="utf-8")
        self._latest: CardSnapshot | None = None
        self._last_sig: str | None = None
        self._poll_task: asyncio.Task[None] | None = None
        self._on_snapshot: Callable[[CardSnapshot], Awaitable[None]] | None = None
        self._ctl_tool: str = "amixer"
        self.last_error: str | None = None

    @staticmethod
    def _snapshot_signature(snap_msg: dict[str, Any]) -> str:
        return json.dumps(
            {
                "widgets": snap_msg.get("widgets"),
                "bias": snap_msg.get("bias_levels"),
                "controls": snap_msg.get("controls"),
                "streams": snap_msg.get("streams"),
            },
            sort_keys=True,
        )

    async def start(
        self,
        on_snapshot: Callable[[CardSnapshot], Awaitable[None]] | None = None,
    ) -> None:
        self._on_snapshot = on_snapshot
        await self._run_ssh_collect()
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
                snap = await self._run_ssh_collect()
                if self._on_snapshot and self._last_sig != prev_sig:
                    await self._on_snapshot(snap)
            except Exception as exc:
                self.last_error = str(exc)

    async def _run_ssh_collect(self, card: str | None = None) -> CardSnapshot:
        target_card = card or self.card or ""
        remote_cmd = f"sh -s -- {shlex.quote(target_card)}" if target_card else "sh -s"
        if self.use_sudo:
            remote_cmd = f"sudo -n {remote_cmd}"
        ssh_base = _build_ssh_args(self.ssh_target, port=self.ssh_port, identity=self.ssh_identity)
        proc = await asyncio.create_subprocess_exec(
            *ssh_base,
            remote_cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate(self.script_text.encode("utf-8"))
        if proc.returncode != 0:
            err = f"SSH collector failed: {stderr.decode('utf-8', errors='replace').strip()}"
            self.last_error = err
            raise RuntimeError(err)

        snap_msg: dict[str, Any] | None = None
        for line in stdout.decode("utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            msg = json.loads(line)
            if msg.get("type") == "error":
                err = msg.get("message", "Remote collector error")
                self.last_error = err
                raise RuntimeError(err)
            if msg.get("type") == "snapshot":
                snap_msg = msg
        if snap_msg is None:
            self.last_error = "SSH collector did not emit a snapshot"
            raise RuntimeError(self.last_error)
        if snap_msg.get("controls_format") == "tinymix_text":
            self._ctl_tool = "tinymix"
        else:
            self._ctl_tool = "amixer"
        self._last_sig = self._snapshot_signature(snap_msg)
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
                "longname": f"{self.ssh_target}:{self._latest.card_name}",
            }
        ]

    def get_snapshot(self, card_name: str | None = None) -> CardSnapshot:
        if self._latest is None:
            raise RuntimeError("Call get_snapshot_async first")
        return self._latest

    async def get_snapshot_async(self, card_name: str | None = None) -> CardSnapshot:
        return await self._run_ssh_collect(card_name)

    def set_control(
        self,
        *,
        name: str | None = None,
        numid: int | None = None,
        values: list[Any],
    ) -> ControlInfo:
        raise RuntimeError("Use set_control_async on SshShellCollector")

    async def set_control_async(
        self,
        *,
        name: str | None = None,
        numid: int | None = None,
        values: list[Any],
    ) -> ControlInfo:
        snap = self._latest or await self._run_ssh_collect()
        card_idx = snap.alsa_index if snap.alsa_index is not None else 0

        if self._ctl_tool == "tinymix":
            target_ctl = str(int(numid)) if numid is not None else shlex.quote(str(name))
            formatted_vals = " ".join(
                shlex.quote(("1" if v else "0") if isinstance(v, bool) else str(v))
                for v in values
            )
            remote = f"tinymix -D {card_idx} set {target_ctl} {formatted_vals}"
        else:
            val_args = ",".join(
                ("on" if v else "off") if isinstance(v, bool) else str(v)
                for v in values
            )
            selector = f"numid={int(numid)}" if numid is not None else f"name={shlex.quote(str(name))}"
            remote = f"amixer -c {card_idx} cset {selector} {shlex.quote(val_args)}"

        if self.use_sudo:
            remote = f"sudo -n {remote}"
        ssh_base = _build_ssh_args(self.ssh_target, port=self.ssh_port, identity=self.ssh_identity)
        proc = await asyncio.create_subprocess_exec(
            *ssh_base, remote,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"{self._ctl_tool} set failed: {stderr.decode('utf-8', errors='replace').strip()}")
        updated = await self._run_ssh_collect()
        for ctl in updated.controls:
            if (numid is not None and ctl.numid == numid) or (name and ctl.name == name):
                return ctl
        return ControlInfo(name=name or f"numid:{numid}", ctl_type="INT", count=len(values), values=values, numid=numid)


async def resolve_ssh_collector(
    ssh_target: str,
    *,
    ssh_mode: str = "auto",
    card: str | None = None,
    use_sudo: bool = False,
    ssh_port: int | None = None,
    ssh_identity: str | None = None,
    deploy_dapmd: bool = False,
    cache: TopologyCache | None = None,
) -> DapmdTargetCollector | SshShellCollector:
    """Select system `dapmd` or optional private-tmpdir deployment, falling back cleanly to SshShellCollector."""
    ssh_base = _build_ssh_args(ssh_target, port=ssh_port, identity=ssh_identity)
    if ssh_mode == "shell":
        return SshShellCollector(
            ssh_target,
            card=card,
            use_sudo=use_sudo,
            ssh_port=ssh_port,
            ssh_identity=ssh_identity,
            cache=cache,
        )

    # Probe installed dapmd on target (e.g. /usr/bin/dapmd from Yocto/distro package)
    remote_bin: str | None = None
    staged_dir: str | None = None
    remote_arch = ""
    try:
        probe = await asyncio.create_subprocess_exec(
            *ssh_base,
            "uname -m && (command -v dapmd || for p in /usr/bin/dapmd /usr/local/bin/dapmd; do [ -x \"$p\" ] && echo \"$p\" && break; done || true)",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, _ = await asyncio.wait_for(probe.communicate(), timeout=5.0)
        lines = [ln.strip() for ln in out.decode("utf-8", errors="replace").splitlines() if ln.strip()]
        remote_arch = lines[0] if lines else ""
        if len(lines) > 1:
            remote_bin = lines[1]

        if not remote_bin and deploy_dapmd and remote_arch:
            repo_dapmd_dir = Path(__file__).resolve().parents[3] / "target" / "dapmd"
            candidates = [
                repo_dapmd_dir / f"dapmd-{remote_arch}",
                repo_dapmd_dir / "dapmd",
            ]
            local_arch = os.uname().machine
            chosen: Path | None = None
            for cand in candidates:
                if cand.is_file() and (cand.name.endswith(remote_arch) or remote_arch == local_arch):
                    chosen = cand
                    break
            if chosen is not None:
                up = await asyncio.create_subprocess_exec(
                    *ssh_base,
                    "d=$(mktemp -d \"${XDG_RUNTIME_DIR:-/tmp}/dapmd.XXXXXX\") && chmod 700 \"$d\" && "
                    "cat > \"$d/dapmd\" && chmod 700 \"$d/dapmd\" && "
                    "\"$d/dapmd\" --version >/dev/null 2>&1 && printf '%s\\n' \"$d\"",
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                up_out, _ = await asyncio.wait_for(up.communicate(chosen.read_bytes()), timeout=8.0)
                if up.returncode == 0:
                    staged_dir = up_out.decode("utf-8", errors="replace").strip()
                    if staged_dir:
                        remote_bin = f"{staged_dir}/dapmd"
    except Exception:
        pass

    if ssh_mode == "dapmd":
        return DapmdTargetCollector.for_ssh(
            ssh_target,
            remote_bin=remote_bin or "dapmd",
            card=card,
            use_sudo=use_sudo,
            ssh_port=ssh_port,
            ssh_identity=ssh_identity,
            staged_remote_dir=staged_dir,
            cache=cache,
        )

    if remote_bin:
        return DapmdTargetCollector.for_ssh(
            ssh_target,
            remote_bin=remote_bin,
            card=card,
            use_sudo=use_sudo,
            ssh_port=ssh_port,
            ssh_identity=ssh_identity,
            staged_remote_dir=staged_dir,
            cache=cache,
        )

    return SshShellCollector(
        ssh_target,
        card=card,
        use_sudo=use_sudo,
        ssh_port=ssh_port,
        ssh_identity=ssh_identity,
        cache=cache,
    )
