# SPDX-License-Identifier: MIT
"""End-to-end async HTTP + WebSocket tests for DapmStudioServer."""

import asyncio
import base64
import json
import os
import struct
import tempfile
import unittest

from pathlib import Path

from dapm_studio.collectors import SimulatorCollector
from dapm_studio.server import DapmStudioServer, _read_ws_frame
from dapm_studio.topology_cache import TopologyCache


def _encode_client_ws_text(text: str) -> bytes:
    payload = text.encode("utf-8")
    mask = os.urandom(4)
    header = bytearray([0x81, 0x80 | len(payload)])
    header.extend(mask)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return bytes(header) + masked


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.collector = SimulatorCollector(cache=TopologyCache(self._tmpdir.name))
        dist_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"
        self.app = DapmStudioServer(self.collector, static_dir=dist_dir if dist_dir.is_dir() else None)
        self.srv = await asyncio.start_server(self.app.handle_client, "127.0.0.1", 0)
        self.port = self.srv.sockets[0].getsockname()[1]

    async def asyncTearDown(self) -> None:
        self.srv.close()
        await self.srv.wait_closed()
        self._tmpdir.cleanup()

    async def _http_req(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, dict | str]:
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
        extra = "".join(f"{k}: {v}\r\n" for k, v in (extra_headers or {}).items())
        req = (
            f"{method} {path} HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{self.port}\r\n"
            f"{extra}"
            f"Content-Type: application/json\r\n"
            f"Content-Length: {len(raw_body)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii") + raw_body
        writer.write(req)
        await writer.drain()
        raw = await reader.read()
        writer.close()

        head, _, resp_body = raw.partition(b"\r\n\r\n")
        status_line = head.decode("iso-8859-1").splitlines()[0]
        status = int(status_line.split(" ")[1])
        text = resp_body.decode("utf-8")
        try:
            return status, json.loads(text)
        except json.JSONDecodeError:
            return status, text

    async def test_rest_and_websocket_live_control_flow(self) -> None:
        # 1. Connect WebSocket client and receive initial snapshot
        ws_reader, ws_writer = await asyncio.open_connection("127.0.0.1", self.port)
        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        ws_writer.write(
            (
                "GET /ws HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.port}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
        )
        await ws_writer.drain()
        handshake = await ws_reader.readuntil(b"\r\n\r\n")
        self.assertIn(b"101 Switching Protocols", handshake)

        op, init_bytes = await _read_ws_frame(ws_reader)  # type: ignore[misc]
        self.assertEqual(op, 0x1)
        init_msg = json.loads(init_bytes.decode("utf-8"))
        self.assertEqual(init_msg["type"], "snapshot")
        self.assertEqual(init_msg["snapshot"]["card_name"], "Embedded-Audio-DK")

        # 2. Save baseline snapshot, then update Speaker Mux via REST and check WS push!
        st, _ = await self._http_req("POST", "/api/snapshots/save", {"label": "base"})
        self.assertEqual(st, 200)

        st, ctl_resp = await self._http_req(
            "POST", "/api/control", {"name": "Speaker Mux", "values": ["Output Mixer"]}
        )
        self.assertEqual(st, 200)
        assert isinstance(ctl_resp, dict)
        self.assertTrue(ctl_resp["ok"])

        op2, push_bytes = await _read_ws_frame(ws_reader)  # type: ignore[misc]
        self.assertEqual(op2, 0x1)
        push_msg = json.loads(push_bytes.decode("utf-8"))
        spk_widget = next(w for w in push_msg["snapshot"]["widgets"] if w["name"] == "Speaker")
        self.assertTrue(spk_widget["power"])

        # 3. Verify read-only guard returns 403
        st, _ = await self._http_req("POST", "/api/mode", {"read_only": True})
        self.assertEqual(st, 200)
        # Drain mode broadcast
        await _read_ws_frame(ws_reader)

        st, _ = await self._http_req("POST", "/api/control", {"name": "Speaker Mux", "values": ["None"]})
        self.assertEqual(st, 403)

        # 4. Save second snapshot & diff
        await self._http_req("POST", "/api/snapshots/save", {"label": "spk_on"})
        st, diff_resp = await self._http_req("POST", "/api/snapshots/diff", {"a": "base", "b": "spk_on"})
        self.assertEqual(st, 200)
        assert isinstance(diff_resp, dict)
        self.assertTrue(any(w["name"] == "Speaker" for w in diff_resp["widget_changes"]))

        # 5. Verify built frontend static assets, DOT export, and /api/health
        st, dot_txt = await self._http_req("GET", "/api/export/dot")
        self.assertEqual(st, 200)
        self.assertIn('digraph "Embedded-Audio-DK"', str(dot_txt))

        st, health = await self._http_req("GET", "/api/health")
        self.assertEqual(st, 200)
        assert isinstance(health, dict)
        self.assertEqual(health["mode"], "simulator")
        self.assertGreater(health["widget_count"], 10)

        if self.app.static_dir is not None:
            st, html = await self._http_req("GET", "/")
            self.assertEqual(st, 200)
            self.assertIn("DAPM Studio", str(html))
            st, _ = await self._http_req("GET", "/../backend/dapm_studio/server.py")
            self.assertEqual(st, 404)

        # Close WebSocket cleanly
        ws_writer.write(_encode_client_ws_text(json.dumps({"cmd": "refresh"})))
        await ws_writer.drain()
        op3, _ = await _read_ws_frame(ws_reader)  # type: ignore[misc]
        self.assertEqual(op3, 0x1)
        ws_writer.write(struct.pack("!BB", 0x88, 0x80) + os.urandom(4))
        await ws_writer.drain()
        ws_writer.close()

    async def test_security_origin_ro_defaults_and_limits(self) -> None:
        # Cross-origin POST must be rejected (CSRF/CORS protection)
        st, _ = await self._http_req(
            "POST", "/api/control", {"name": "Speaker Mux", "values": ["None"]},
            extra_headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(st, 403)

        # Loopback Origin allowed
        st, _ = await self._http_req(
            "POST", "/api/mode", {"read_only": False},
            extra_headers={"Origin": "http://localhost:5173"},
        )
        self.assertEqual(st, 200)

        # Cross-origin WS handshake rejected
        ws_r, ws_w = await asyncio.open_connection("127.0.0.1", self.port)
        ws_w.write(
            (
                "GET /ws HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.port}\r\n"
                "Origin: https://evil.example\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
        )
        await ws_w.drain()
        resp = await ws_r.read()
        ws_w.close()
        self.assertIn(b"403 Forbidden", resp)

        # Locked read-only server refuses switching to writable mode
        locked = DapmStudioServer(self.collector, lock_read_only=True)
        self.assertTrue(locked.read_only)
        st_lock, _, _ = await locked._handle_api("POST", "/api/mode", b'{"read_only":false}')
        self.assertEqual(st_lock, 403)


if __name__ == "__main__":
    unittest.main()
