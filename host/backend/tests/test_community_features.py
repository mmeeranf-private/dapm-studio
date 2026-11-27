# SPDX-License-Identifier: MIT
"""Tests for community workflows: --local, --bundle import/export, DPCM, triage, and delta UCM."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from dapm_studio.collectors import BundleCollector, LocalCollector, SimulatorCollector
from dapm_studio.debugfs_parser import parse_dpcm_text, parse_pcm_status_text
from dapm_studio.diagnostics import analyze_card_health, export_ucm_delta
from dapm_studio.models import (
    CardSnapshot,
    DpcmLinkInfo,
    PcmStreamInfo,
    WidgetNode,
    WidgetType,
)
from dapm_studio.server import DapmStudioServer
from dapm_studio.simulator import DapmSimulator
from dapm_studio.topology_cache import TopologyCache


REPO_ROOT = Path(__file__).resolve().parents[3]
SHELL_COL = REPO_ROOT / "target" / "collector_sh" / "dapm_collect.sh"


class CommunityFeaturesTests(unittest.IsolatedAsyncioTestCase):
    def test_parse_dpcm_and_hw_params(self) -> None:
        dpcm_raw = (
            "FE: DeepBuffer Playback\n"
            "  state: START\n"
            "  stream: Playback\n"
            "  BE: Codec-AIF1 (1 active)\n"
            "  BE: SmartAmp-BE (0 active)\n"
            "FE: BT-Voice Capture\n"
            "  state: OPEN\n"
            "  stream: Capture\n"
        )
        links = parse_dpcm_text(dpcm_raw)
        self.assertEqual(len(links), 2)
        self.assertEqual(links[0].fe_name, "DeepBuffer Playback")
        self.assertEqual(links[0].state, "START")
        self.assertEqual(links[0].direction, "playback")
        self.assertEqual(links[0].be_names, ["Codec-AIF1", "SmartAmp-BE"])
        self.assertEqual(links[1].fe_name, "BT-Voice Capture")
        self.assertEqual(links[1].direction, "capture")
        self.assertEqual(links[1].be_names, [])

        stream = parse_pcm_status_text(
            0,
            0,
            "playback",
            "state: RUNNING\nrate: 48000 (48000/1)\nformat: S24_LE\nchannels: 2\n",
        )
        self.assertEqual(stream.state, "RUNNING")
        self.assertEqual(stream.rate, 48000)
        self.assertEqual(stream.channels, 2)
        self.assertEqual(stream.format, "S24_LE")

    def test_shell_collector_emits_dpcm_hw_params_and_valid_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            card = root / "asoc" / "CommunityCard"
            (card / "dapm").mkdir(parents=True)
            (root / "asound" / "card0" / "pcm0p" / "sub0").mkdir(parents=True)
            (root / "asound" / "cards").write_text(
                " 0 [CommunityCard]: CommunityCard - Community Audio\n", encoding="utf-8"
            )
            (card / "dapm" / "bias_level").write_text("On\n", encoding="utf-8")
            (card / "dapm" / "Headphone").write_text("Headphone: On in 1 out 0\n", encoding="utf-8")
            (card / "dpcm").write_text(
                "FE: Media-FE\n  state: START\n  stream: Playback\n", encoding="utf-8"
            )
            (root / "asound" / "card0" / "pcm0p" / "sub0" / "status").write_text(
                "state: RUNNING\n", encoding="utf-8"
            )
            (root / "asound" / "card0" / "pcm0p" / "sub0" / "hw_params").write_text(
                "access: MMAP_INTERLEAVED\nformat: S24_LE\nsubformat: STD\nchannels: 2\nrate: 48000 (48000/1)\n",
                encoding="utf-8",
            )

            env = dict(os.environ)
            env["DAPM_DEBUGFS_ROOT"] = str(root / "asoc")
            env["DAPM_PROC_ASOUND"] = str(root / "asound")
            res = subprocess.run(
                ["sh", str(SHELL_COL), "CommunityCard"],
                capture_output=True,
                text=True,
                env=env,
                timeout=10,
                check=True,
            )
            msgs = [json.loads(line) for line in res.stdout.splitlines() if line.strip()]
            snaps = [m for m in msgs if m.get("type") == "snapshot"]
            self.assertEqual(len(snaps), 1)
            msg = snaps[0]
            self.assertIn("Media-FE", msg.get("dpcm_raw", ""))
            streams = msg.get("streams", [])
            self.assertEqual(len(streams), 1)
            self.assertEqual(streams[0].get("state"), "RUNNING")
            self.assertEqual(streams[0].get("rate"), 48000)
            self.assertEqual(streams[0].get("channels"), 2)
            self.assertEqual(streams[0].get("format"), "S24_LE")
            self.assertIsInstance(msg.get("probe_warnings"), list)

    async def test_local_collector_async_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            card = root / "asoc" / "LocalBoard"
            (card / "dapm").mkdir(parents=True)
            (root / "asound").mkdir(parents=True)
            (root / "asound" / "cards").write_text(" 0 [LocalBoard]: LocalBoard - Local Board\n", encoding="utf-8")
            (card / "dapm" / "Line Out").write_text("Line Out: Off in 0 out 0\n", encoding="utf-8")
            (card / "dpcm").write_text(
                "FE: Unlinked FE\n  state: START\n  stream: Playback\n", encoding="utf-8"
            )

            col = LocalCollector(
                card="LocalBoard",
                debugfs_root=str(root / "asoc"),
                proc_asound=str(root / "asound"),
                cache=TopologyCache(root / "cache"),
            )
            snap = await col.get_snapshot_async()
            self.assertEqual(snap.card_name, "LocalBoard")
            self.assertEqual(col.mode, "local")
            self.assertEqual(len(snap.dpcm_links), 1)
            self.assertTrue(any(i.category == "dpcm" for i in snap.health_issues))

    def test_analyze_card_health_and_delta_ucm(self) -> None:
        sim = DapmSimulator()
        baseline = sim.build_snapshot()

        # Turn off active headphone switch while playback stream runs -> silent playback blocker
        sim.set_control(name="Headphone Playback Switch", values=[False])
        broken = sim.build_snapshot()
        self.assertTrue(any(i.category == "silent_stream" and i.severity == "error" for i in broken.health_issues))
        silent_issues = [i for i in broken.health_issues if i.category == "silent_stream"]
        self.assertEqual(silent_issues[0].suggested_control, "Headphone Playback Switch")

        # Turn headphone back on and enable speaker mux -> diff should contain ONLY those changed controls
        sim.set_control(name="Headphone Playback Switch", values=[True])
        sim.set_control(name="Speaker Mux", values=["Output Mixer"])
        speaker_on = sim.build_snapshot()
        ucm_delta = export_ucm_delta(baseline, speaker_on)
        self.assertIn("EnableSequence [", ucm_delta)
        self.assertIn("Speaker Mux", ucm_delta)
        self.assertIn("'Output Mixer'", ucm_delta)
        self.assertNotIn("PCM Playback Volume", ucm_delta)
        self.assertIn("DisableSequence [", ucm_delta)
        self.assertIn("'None'", ucm_delta)

        # Synthetic probe error check
        broken.probe_warnings.append("ASoC: no source widget found for BadWidget")
        issues_with_probe = analyze_card_health(broken)
        self.assertTrue(any(i.category == "probe_error" for i in issues_with_probe))

    async def test_bundle_collector_and_server_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sim_col = SimulatorCollector(cache=TopologyCache(root / "cache"))
            app = DapmStudioServer(sim_col)

            # Triage endpoint
            status, body, _ = await app._handle_api("GET", "/api/triage", b"")
            self.assertEqual(status, 200)
            triage = json.loads(body)
            self.assertIn("issues", triage)

            # Save baseline A, flip control, save B, get delta UCM
            await app._handle_api("POST", "/api/snapshots/save", json.dumps({"label": "base"}).encode())
            await app._handle_api(
                "POST",
                "/api/control",
                json.dumps({"name": "Speaker Mux", "values": ["Output Mixer"]}).encode(),
            )
            await app._handle_api("POST", "/api/snapshots/save", json.dumps({"label": "spk"}).encode())

            status, body, _ = await app._handle_api(
                "POST",
                "/api/export/ucm_diff",
                json.dumps({"a": "base", "b": "spk"}).encode(),
            )
            self.assertEqual(status, 200)
            diff_text = body.decode("utf-8")
            self.assertIn("Speaker Mux", diff_text)
            self.assertNotIn("Headphone Playback Volume", diff_text)

            # Export bundle JSON and write to disk
            status, bundle_bytes, _ = await app._handle_api("GET", "/api/export/bundle", b"")
            self.assertEqual(status, 200)
            bundle_path = root / "capture_bundle.json"
            bundle_path.write_bytes(bundle_bytes)

            # Import bundle into simulator preview -> locks writes until cleared
            status, import_body, _ = await app._handle_api("POST", "/api/snapshot/import", bundle_bytes)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(import_body)["snapshot"]["imported_preview"])
            status, _, _ = await app._handle_api(
                "POST",
                "/api/control",
                json.dumps({"name": "Speaker Mux", "values": ["None"]}).encode(),
            )
            self.assertEqual(status, 403)

            status, clear_body, _ = await app._handle_api("POST", "/api/snapshot/import/clear", b"")
            self.assertEqual(status, 200)
            self.assertFalse(json.loads(clear_body)["snapshot"]["imported_preview"])

            # BundleCollector enforces lock_read_only
            bundle_col = BundleCollector(bundle_path, cache=TopologyCache(root / "bcache"))
            bundle_app = DapmStudioServer(bundle_col)
            self.assertTrue(bundle_app.lock_read_only)
            status, _, _ = await bundle_app._handle_api(
                "POST", "/api/mode", json.dumps({"read_only": False}).encode()
            )
            self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
