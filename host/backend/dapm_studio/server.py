# SPDX-License-Identifier: MIT
"""Zero-dependency asyncio HTTP + RFC-6455 WebSocket server for DAPM Studio."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import importlib.metadata
import importlib.resources
import json
import mimetypes
import os
import struct
from collections import OrderedDict
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .collectors import (
    BaseCollector,
    BundleCollector,
    DapmdTargetCollector,
    LocalCollector,
    SimulatorCollector,
    SnapshotDirCollector,
    SshShellCollector,
    resolve_ssh_collector,
    snapshot_from_payload,
)
from .diagnostics import (
    analyze_card_health,
    diagnose_path,
    diff_snapshots,
    export_amixer_script,
    export_dot_graph,
    export_ucm_delta,
    export_ucm_sequence,
)
from .models import CardSnapshot, ControlInfo
from .topology_cache import TopologyCache


_WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_MAX_HTTP_HEAD_BYTES = 16 * 1024
_MAX_HTTP_BODY_BYTES = 2 * 1024 * 1024
_MAX_WS_FRAME_BYTES = 4 * 1024 * 1024
_MAX_SAVED_SNAPSHOTS = 64
_IO_TIMEOUT_S = 15.0
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _is_allowed_origin(origin: str | None, host_header: str | None) -> bool:
    """Enforce same-site/loopback Origin checking when a browser sends an Origin header."""
    if not origin:
        return True
    try:
        parsed = urlparse(origin)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    origin_host = parsed.hostname.lower()
    if origin_host in _LOOPBACK_HOSTS:
        return True
    if host_header:
        req_host = host_header.split(":", 1)[0].strip().lower()
        if req_host and origin_host == req_host:
            return True
    return False


def _resolve_static_dir(explicit: Path | None) -> Path | None:
    if explicit is not None:
        return explicit if explicit.is_dir() else None
    env_dir = os.environ.get("DAPM_STUDIO_STATIC_DIR")
    if env_dir:
        cand = Path(env_dir)
        if cand.is_dir():
            return cand
    try:
        pkg_dist = Path(str(importlib.resources.files("dapm_studio").joinpath("_assets", "dist")))
        if pkg_dist.is_dir():
            return pkg_dist
    except Exception:
        pass
    default_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    return default_dist if default_dist.is_dir() else None


def _encode_ws_frame(payload: bytes, opcode: int = 0x1) -> bytes:
    """Encode an unmasked server-to-client WebSocket frame."""
    header = bytearray([0x80 | (opcode & 0x0F)])
    length = len(payload)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", length))
    return bytes(header) + payload


async def _read_ws_frame_ex(
    reader: asyncio.StreamReader, max_bytes: int = _MAX_WS_FRAME_BYTES
) -> tuple[bool, int, bytes] | None:
    """Read one client WebSocket frame with size limits and FIN detection."""
    try:
        hdr = await reader.readexactly(2)
    except asyncio.IncompleteReadError:
        return None

    fin = bool(hdr[0] & 0x80)
    opcode = hdr[0] & 0x0F
    masked = bool(hdr[1] & 0x80)
    length = hdr[1] & 0x7F
    if length == 126:
        length = struct.unpack("!H", await reader.readexactly(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", await reader.readexactly(8))[0]

    if length > max_bytes:
        raise ValueError(f"WebSocket frame size {length} exceeds cap {max_bytes}")

    mask_key = await reader.readexactly(4) if masked else b""
    data = bytearray(await reader.readexactly(length))
    if masked:
        for i in range(length):
            data[i] ^= mask_key[i % 4]
    return fin, opcode, bytes(data)


async def _read_ws_frame(
    reader: asyncio.StreamReader, max_bytes: int = _MAX_WS_FRAME_BYTES
) -> tuple[int, bytes] | None:
    """Read one WebSocket message/frame and return (opcode, payload)."""
    res = await _read_ws_frame_ex(reader, max_bytes=max_bytes)
    if res is None:
        return None
    _, opcode, data = res
    return opcode, data


class DapmStudioServer:
    """Manages collector state, snapshots, REST endpoints, and live WebSocket clients."""

    def __init__(
        self,
        collector: BaseCollector,
        static_dir: Path | None = None,
        *,
        read_only: bool | None = None,
        lock_read_only: bool = False,
    ) -> None:
        self.collector = collector
        self.static_dir = static_dir
        self.saved_snapshots: OrderedDict[str, CardSnapshot] = OrderedDict()
        self.ws_clients: set[asyncio.StreamWriter] = set()
        self._imported_snapshot: CardSnapshot | None = None
        if read_only is None:
            self.read_only = not isinstance(collector, SimulatorCollector)
        else:
            self.read_only = read_only
        self.lock_read_only = lock_read_only or isinstance(collector, (SnapshotDirCollector, BundleCollector))
        if self.lock_read_only:
            self.read_only = True

    async def _get_snapshot(self, card_name: str | None = None) -> CardSnapshot:
        if self._imported_snapshot is not None:
            return self._imported_snapshot
        fn = getattr(self.collector, "get_snapshot_async", None)
        if fn is not None:
            return await fn(card_name)
        return self.collector.get_snapshot(card_name)

    async def _set_control(
        self,
        *,
        name: str | None = None,
        numid: int | None = None,
        values: list[Any],
    ) -> ControlInfo:
        fn = getattr(self.collector, "set_control_async", None)
        if fn is not None:
            return await fn(name=name, numid=numid, values=values)
        return self.collector.set_control(name=name, numid=numid, values=values)

    async def on_target_snapshot(self, snap: CardSnapshot) -> None:
        snap_dict = snap.to_dict()
        snap_dict["read_only"] = self.read_only
        await self.broadcast({"type": "snapshot", "snapshot": snap_dict})

    async def broadcast(self, message: dict[str, Any]) -> None:
        raw = _encode_ws_frame(json.dumps(message).encode("utf-8"))
        dead: list[asyncio.StreamWriter] = []
        for writer in list(self.ws_clients):
            try:
                writer.write(raw)
                await writer.drain()
            except OSError:
                dead.append(writer)
        for writer in dead:
            self.ws_clients.discard(writer)

    async def _send_http(
        self,
        writer: asyncio.StreamWriter,
        status: int,
        body: bytes,
        content_type: str = "application/json",
    ) -> None:
        reason = {
            200: "OK",
            400: "Bad Request",
            403: "Forbidden",
            404: "Not Found",
            413: "Payload Too Large",
            500: "Internal Server Error",
        }.get(status, "OK")
        headers = (
            f"HTTP/1.1 {status} {reason}\r\n"
            f"Content-Type: {content_type}\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Cache-Control: no-store\r\n"
            "X-Content-Type-Options: nosniff\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(headers + body)
        await writer.drain()

    async def _handle_api(
        self, method: str, path: str, body_bytes: bytes
    ) -> tuple[int, bytes, str]:
        if method == "OPTIONS":
            return 403, json.dumps({"error": "Cross-origin preflight not enabled"}).encode("utf-8"), "application/json"

        payload: dict[str, Any] = {}
        if body_bytes:
            try:
                payload = json.loads(body_bytes.decode("utf-8"))
            except json.JSONDecodeError as exc:
                return 400, json.dumps({"error": f"Invalid JSON: {exc}"}).encode("utf-8"), "application/json"

        if method == "GET" and path == "/api/health":
            last_error = getattr(self.collector, "last_error", None)
            try:
                snap = await self._get_snapshot()
                w_cnt = len(snap.widgets)
                e_cnt = len(snap.edges)
                ts = snap.timestamp_ms
            except Exception as exc:
                w_cnt = 0
                e_cnt = 0
                ts = 0
                last_error = last_error or str(exc)
            return (
                200,
                json.dumps(
                    {
                        "mode": self.collector.mode,
                        "read_only": self.read_only,
                        "ws_clients": len(self.ws_clients),
                        "widget_count": w_cnt,
                        "edge_count": e_cnt,
                        "last_update_ms": ts,
                        "last_error": last_error,
                    }
                ).encode("utf-8"),
                "application/json",
            )

        if method == "GET" and path == "/api/cards":
            return 200, json.dumps({"cards": self.collector.list_cards()}).encode("utf-8"), "application/json"

        if method == "GET" and path == "/api/snapshot":
            snap = await self._get_snapshot()
            data = snap.to_dict()
            data["read_only"] = self.read_only or self._imported_snapshot is not None
            data["imported_preview"] = self._imported_snapshot is not None
            return 200, json.dumps(data).encode("utf-8"), "application/json"

        if method == "GET" and path == "/api/triage":
            snap = await self._get_snapshot()
            issues = snap.health_issues if snap.health_issues else analyze_card_health(snap)
            return 200, json.dumps({"issues": [i.to_dict() for i in issues]}).encode("utf-8"), "application/json"

        if method == "POST" and path == "/api/control":
            if self.read_only or self._imported_snapshot is not None:
                return 403, json.dumps({"error": "Server is in read-only inspect mode"}).encode("utf-8"), "application/json"
            try:
                ctl = await self._set_control(
                    name=payload.get("name"),
                    numid=payload.get("numid"),
                    values=list(payload["values"]),
                )
            except (KeyError, ValueError, PermissionError, RuntimeError) as exc:
                return 400, json.dumps({"error": str(exc)}).encode("utf-8"), "application/json"

            snap = await self._get_snapshot()
            snap_dict = snap.to_dict()
            snap_dict["read_only"] = self.read_only
            await self.broadcast({"type": "snapshot", "snapshot": snap_dict})
            return (
                200,
                json.dumps({"ok": True, "control": ctl.to_dict(), "snapshot": snap_dict}).encode("utf-8"),
                "application/json",
            )

        if method == "POST" and path == "/api/stream" and isinstance(self.collector, SimulatorCollector):
            try:
                self.collector.sim.set_stream_active(str(payload["stream"]), bool(payload["active"]))
            except KeyError as exc:
                return 400, json.dumps({"error": str(exc)}).encode("utf-8"), "application/json"
            snap_dict = self.collector.get_snapshot().to_dict()
            snap_dict["read_only"] = self.read_only
            await self.broadcast({"type": "snapshot", "snapshot": snap_dict})
            return 200, json.dumps({"ok": True, "snapshot": snap_dict}).encode("utf-8"), "application/json"

        if method == "POST" and path == "/api/diagnose":
            snap = await self._get_snapshot()
            diag = diagnose_path(snap, str(payload.get("src_id", "")), str(payload.get("dst_id", "")))
            return 200, json.dumps(diag.to_dict()).encode("utf-8"), "application/json"

        if method == "POST" and path == "/api/snapshots/save":
            label = str(payload.get("label", "")).strip() or f"snap_{len(self.saved_snapshots) + 1}"
            if label in self.saved_snapshots:
                self.saved_snapshots.move_to_end(label)
            self.saved_snapshots[label] = await self._get_snapshot()
            while len(self.saved_snapshots) > _MAX_SAVED_SNAPSHOTS:
                self.saved_snapshots.popitem(last=False)
            return (
                200,
                json.dumps({"ok": True, "label": label, "labels": list(self.saved_snapshots)}).encode("utf-8"),
                "application/json",
            )

        if method == "GET" and path == "/api/snapshots/list":
            return 200, json.dumps({"labels": list(self.saved_snapshots)}).encode("utf-8"), "application/json"

        if method == "POST" and path == "/api/snapshots/diff":
            a_lbl = str(payload.get("a", ""))
            b_lbl = str(payload.get("b", ""))
            if a_lbl not in self.saved_snapshots or b_lbl not in self.saved_snapshots:
                return 404, json.dumps({"error": "Snapshot label not found"}).encode("utf-8"), "application/json"
            diff = diff_snapshots(self.saved_snapshots[a_lbl], self.saved_snapshots[b_lbl])
            return 200, json.dumps(diff).encode("utf-8"), "application/json"

        if method == "GET" and path == "/api/export/amixer":
            script = export_amixer_script(await self._get_snapshot())
            return 200, script.encode("utf-8"), "text/plain; charset=utf-8"

        if method == "GET" and path == "/api/export/ucm":
            ucm = export_ucm_sequence(await self._get_snapshot())
            return 200, ucm.encode("utf-8"), "text/plain; charset=utf-8"

        if method == "GET" and path == "/api/export/dot":
            dot = export_dot_graph(await self._get_snapshot())
            return 200, dot.encode("utf-8"), "text/vnd.graphviz; charset=utf-8"

        if method == "GET" and path == "/api/export/bundle":
            snap = await self._get_snapshot()
            bundle = snap.to_dict()
            bundle["schema"] = "dapm-studio-bundle/v1"
            return 200, json.dumps(bundle, indent=2).encode("utf-8"), "application/json"

        if method == "POST" and path == "/api/export/ucm_diff":
            a_lbl = str(payload.get("a", ""))
            b_lbl = str(payload.get("b", ""))
            if a_lbl not in self.saved_snapshots or b_lbl not in self.saved_snapshots:
                return 404, json.dumps({"error": "Snapshot label not found"}).encode("utf-8"), "application/json"
            ucm_delta = export_ucm_delta(self.saved_snapshots[a_lbl], self.saved_snapshots[b_lbl])
            return 200, ucm_delta.encode("utf-8"), "text/plain; charset=utf-8"

        if method == "POST" and path == "/api/snapshot/import":
            raw_obj = payload.get("bundle") if "bundle" in payload and isinstance(payload["bundle"], dict) else payload
            try:
                if isinstance(self.collector, BundleCollector):
                    snap = self.collector.load_payload(raw_obj)
                    self._imported_snapshot = None
                else:
                    snap = snapshot_from_payload(raw_obj, cache=getattr(self.collector, "cache", None))
                    self._imported_snapshot = snap
            except (ValueError, KeyError, TypeError) as exc:
                return 400, json.dumps({"error": f"Invalid snapshot bundle: {exc}"}).encode("utf-8"), "application/json"
            save_label = str(payload.get("label", "")).strip()
            if save_label:
                if save_label in self.saved_snapshots:
                    self.saved_snapshots.move_to_end(save_label)
                self.saved_snapshots[save_label] = snap
                while len(self.saved_snapshots) > _MAX_SAVED_SNAPSHOTS:
                    self.saved_snapshots.popitem(last=False)
            snap_dict = snap.to_dict()
            snap_dict["read_only"] = self.read_only or self._imported_snapshot is not None
            snap_dict["imported_preview"] = self._imported_snapshot is not None
            await self.broadcast({"type": "snapshot", "snapshot": snap_dict})
            return 200, json.dumps({"ok": True, "snapshot": snap_dict}).encode("utf-8"), "application/json"

        if method == "POST" and path == "/api/snapshot/import/clear":
            self._imported_snapshot = None
            snap = await self._get_snapshot()
            snap_dict = snap.to_dict()
            snap_dict["read_only"] = self.read_only
            snap_dict["imported_preview"] = False
            await self.broadcast({"type": "snapshot", "snapshot": snap_dict})
            return 200, json.dumps({"ok": True, "snapshot": snap_dict}).encode("utf-8"), "application/json"

        if method == "POST" and path == "/api/mode":
            want_ro = bool(payload.get("read_only", False))
            if self.lock_read_only and not want_ro:
                return (
                    403,
                    json.dumps({"error": "Server is locked read-only"}).encode("utf-8"),
                    "application/json",
                )
            self.read_only = want_ro
            await self.broadcast({"type": "mode", "read_only": self.read_only})
            return 200, json.dumps({"read_only": self.read_only}).encode("utf-8"), "application/json"

        return 404, json.dumps({"error": "Not found"}).encode("utf-8"), "application/json"

    async def handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=_IO_TIMEOUT_S)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ConnectionError):
            writer.close()
            return

        if len(raw_head) > _MAX_HTTP_HEAD_BYTES:
            await self._send_http(writer, 400, b'{"error":"Request header too large"}')
            writer.close()
            return

        lines = raw_head.decode("iso-8859-1").split("\r\n")
        if not lines or " " not in lines[0]:
            writer.close()
            return
        parts = lines[0].split(" ")
        method = parts[0].upper()
        raw_path = parts[1].split("?", 1)[0]

        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        origin = headers.get("origin")
        host_hdr = headers.get("host")

        if raw_path == "/ws" and headers.get("upgrade", "").lower() == "websocket":
            key = headers.get("sec-websocket-key", "").strip()
            if not key or not _is_allowed_origin(origin, host_hdr):
                await self._send_http(writer, 403, b'{"error":"Forbidden WebSocket handshake"}')
                writer.close()
                return
            accept = base64.b64encode(
                hashlib.sha1((key + _WS_MAGIC).encode("ascii")).digest()
            ).decode("ascii")
            resp = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
            ).encode("ascii")
            writer.write(resp)
            await writer.drain()
            self.ws_clients.add(writer)
            frag_buf = bytearray()
            frag_opcode = 0
            try:
                snap = await self._get_snapshot()
                snap_dict = snap.to_dict()
                snap_dict["read_only"] = self.read_only
                writer.write(_encode_ws_frame(json.dumps({"type": "snapshot", "snapshot": snap_dict}).encode("utf-8")))
                await writer.drain()
                while True:
                    try:
                        frame = await _read_ws_frame_ex(reader)
                    except ValueError:
                        break
                    if frame is None:
                        break
                    fin, opcode, data = frame
                    if opcode == 0x8:
                        break
                    if opcode == 0x9:
                        writer.write(_encode_ws_frame(data, opcode=0xA))
                        await writer.drain()
                        continue
                    if opcode in (0x1, 0x2):
                        frag_opcode = opcode
                        frag_buf = bytearray(data)
                    elif opcode == 0x0 and frag_opcode:
                        if len(frag_buf) + len(data) > _MAX_WS_FRAME_BYTES:
                            break
                        frag_buf.extend(data)
                    else:
                        continue

                    if fin and frag_opcode == 0x1:
                        payload_bytes = bytes(frag_buf)
                        frag_buf.clear()
                        frag_opcode = 0
                        try:
                            msg = json.loads(payload_bytes.decode("utf-8"))
                            if msg.get("cmd") == "refresh":
                                snap = await self._get_snapshot()
                                snap_dict = snap.to_dict()
                                snap_dict["read_only"] = self.read_only
                                writer.write(
                                    _encode_ws_frame(
                                        json.dumps({"type": "snapshot", "snapshot": snap_dict}).encode("utf-8")
                                    )
                                )
                                await writer.drain()
                        except (UnicodeDecodeError, json.JSONDecodeError):
                            pass
                    elif fin:
                        frag_buf.clear()
                        frag_opcode = 0
            finally:
                self.ws_clients.discard(writer)
                writer.close()
            return

        if method != "GET" and not _is_allowed_origin(origin, host_hdr):
            await self._send_http(writer, 403, b'{"error":"Cross-origin request rejected"}')
            writer.close()
            return

        try:
            content_len = int(headers.get("content-length", "0") or 0)
        except ValueError:
            await self._send_http(writer, 400, b'{"error":"Invalid Content-Length"}')
            writer.close()
            return
        if content_len < 0 or content_len > _MAX_HTTP_BODY_BYTES:
            await self._send_http(writer, 413, b'{"error":"Payload too large"}')
            writer.close()
            return
        try:
            body = (
                await asyncio.wait_for(reader.readexactly(content_len), timeout=_IO_TIMEOUT_S)
                if content_len > 0
                else b""
            )
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError):
            writer.close()
            return

        if raw_path.startswith("/api/"):
            status, resp_body, ctype = await self._handle_api(method, raw_path, body)
            await self._send_http(writer, status, resp_body, ctype)
            writer.close()
            return

        if self.static_dir and self.static_dir.is_dir():
            rel = raw_path.lstrip("/") or "index.html"
            static_root = self.static_dir.resolve()
            target = (static_root / rel).resolve()
            if target.is_file() and target.is_relative_to(static_root):
                ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
                await self._send_http(writer, 200, target.read_bytes(), ctype)
                writer.close()
                return

        await self._send_http(writer, 404, b"Not Found", "text/plain")
        writer.close()


async def serve(
    host: str,
    port: int,
    collector: BaseCollector,
    static_dir: Path | None = None,
    *,
    read_only: bool | None = None,
    lock_read_only: bool = False,
) -> None:
    app = DapmStudioServer(
        collector=collector,
        static_dir=static_dir,
        read_only=read_only,
        lock_read_only=lock_read_only,
    )
    if isinstance(collector, (DapmdTargetCollector, SshShellCollector, LocalCollector)):
        await collector.start(on_snapshot=app.on_target_snapshot)

    server = await asyncio.start_server(app.handle_client, host, port)
    addrs = ", ".join(str(sock.getsockname()) for sock in server.sockets)
    print(f"DAPM Studio listening on http://{addrs} (mode={collector.mode}, read_only={app.read_only})")
    try:
        async with server:
            await server.serve_forever()
    finally:
        if isinstance(collector, (DapmdTargetCollector, SshShellCollector, LocalCollector)):
            await collector.stop()


def _pkg_version() -> str:
    try:
        return importlib.metadata.version("dapm-studio")
    except importlib.metadata.PackageNotFoundError:
        return "0.1.0"


def main() -> None:
    parser = argparse.ArgumentParser(description="DAPM Studio host backend")
    parser.add_argument("--version", action="version", version=f"dapm-studio {_pkg_version()}")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--snapshot-dir", type=Path, help="Read-only debugfs card snapshot directory")
    parser.add_argument("--bundle", type=Path, help="Open a DAPM Studio JSON/NDJSON diagnostic bundle read-only")
    parser.add_argument("--local", action="store_true", help="Inspect local Linux host /sys/kernel/debug/asoc without SSH")
    parser.add_argument("--ssh", help="Target SSH destination (e.g. root@192.168.1.50)")
    parser.add_argument(
        "--ssh-mode",
        choices=["auto", "shell", "dapmd"],
        default="auto",
        help="SSH target collector mode (auto uses installed dapmd if found, else POSIX shell)",
    )
    parser.add_argument("--ssh-port", type=int, help="Optional SSH TCP port")
    parser.add_argument("--ssh-identity", help="Optional SSH private key path (-i)")
    parser.add_argument(
        "--deploy-dapmd",
        action="store_true",
        help="Allow staging matching local dapmd binary into a private remote temp dir when missing",
    )
    parser.add_argument("--dapmd-local", type=Path, help="Run local dapmd binary (for host debugfs or mock tests)")
    parser.add_argument("--debugfs-root", help="Override debugfs root for --dapmd-local")
    parser.add_argument("--proc-asound", help="Override /proc/asound root for --dapmd-local")
    parser.add_argument("--card", help="Target ASoC card name")
    parser.add_argument("--sudo", action="store_true", help="Use sudo -n on --ssh or --local target")
    ro_grp = parser.add_mutually_exclusive_group()
    ro_grp.add_argument("--ro", action="store_true", help="Start in read-only inspect mode (default for live targets)")
    ro_grp.add_argument("--rw", action="store_true", help="Allow mixer writes on live targets at startup")
    parser.add_argument("--lock-ro", action="store_true", help="Prevent switching out of read-only mode via web UI/API")
    parser.add_argument("--static-dir", type=Path, help="Built frontend directory")
    parser.add_argument("--cache-dir", type=Path, help="Override topology cache directory")
    args = parser.parse_args()

    cache = TopologyCache(args.cache_dir)
    static_dir = _resolve_static_dir(args.static_dir)

    if args.bundle:
        collector: BaseCollector = BundleCollector(args.bundle, cache=cache)
    elif args.snapshot_dir:
        collector = SnapshotDirCollector(args.snapshot_dir, cache=cache)
    elif args.local:
        collector = LocalCollector(
            card=args.card,
            use_sudo=args.sudo,
            cache=cache,
            debugfs_root=args.debugfs_root,
            proc_asound=args.proc_asound,
        )
    elif args.dapmd_local:
        argv = [str(args.dapmd_local), "--stdio"]
        if args.card:
            argv.extend(["--card", args.card])
        if args.debugfs_root:
            argv.extend(["--debugfs-root", args.debugfs_root])
        if args.proc_asound:
            argv.extend(["--proc-asound", args.proc_asound])
        collector = DapmdTargetCollector(argv, cache=cache)
    elif args.ssh:
        collector = asyncio.run(
            resolve_ssh_collector(
                args.ssh,
                ssh_mode=args.ssh_mode,
                card=args.card,
                use_sudo=args.sudo,
                ssh_port=args.ssh_port,
                ssh_identity=args.ssh_identity,
                deploy_dapmd=args.deploy_dapmd,
                cache=cache,
            )
        )
    else:
        collector = SimulatorCollector(cache=cache)

    read_only_opt: bool | None = None
    if args.lock_ro or args.ro:
        read_only_opt = True
    elif args.rw:
        read_only_opt = False

    asyncio.run(
        serve(
            args.host,
            args.port,
            collector,
            static_dir=static_dir,
            read_only=read_only_opt,
            lock_read_only=args.lock_ro,
        )
    )


if __name__ == "__main__":
    main()
