# SPDX-License-Identifier: MIT
"""Zero-install POSIX shell collector over SSH and target collector resolver."""

from __future__ import annotations

import asyncio
import importlib.resources
import json
import os
import shlex
from pathlib import Path
from typing import Any, Awaitable, Callable

from ..models import CardSnapshot, ControlInfo
from ..topology_cache import TopologyCache
from .base import parse_ndjson_snapshot
from .dapmd import DapmdTargetCollector, _build_ssh_args, _validate_ssh_target


def _default_shell_collector_path() -> Path:
    try:
        pkg_script = Path(str(importlib.resources.files("dapm_studio").joinpath("_assets", "dapm_collect.sh")))
        if pkg_script.is_file():
            return pkg_script
    except Exception:
        pass
    return Path(__file__).resolve().parents[4] / "target" / "collector_sh" / "dapm_collect.sh"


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
            repo_dapmd_dir = Path(__file__).resolve().parents[4] / "target" / "dapmd"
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
