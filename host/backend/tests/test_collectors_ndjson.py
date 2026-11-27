# SPDX-License-Identifier: MIT
"""Integration tests bridging C `dapmd` and POSIX `dapm_collect.sh` with Python engine."""

import asyncio
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from dapm_studio.collectors import DapmdTargetCollector, SshShellCollector, parse_ndjson_snapshot
from dapm_studio.server import DapmStudioServer
from dapm_studio.topology_cache import TopologyCache


REPO_ROOT = Path(__file__).resolve().parents[3]
DAPMD_BIN = REPO_ROOT / "target" / "dapmd" / "dapmd"
SHELL_COL = REPO_ROOT / "target" / "collector_sh" / "dapm_collect.sh"


class TargetCollectorBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_dapmd_subprocess_live_diff_bridge(self) -> None:
        if not DAPMD_BIN.is_file():
            self.skipTest(f"dapmd binary not built at {DAPMD_BIN}")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            card = root / "asoc" / "TestBoard"
            (card / "dapm").mkdir(parents=True)
            (card / "codec0" / "dapm").mkdir(parents=True)
            (root / "asound").mkdir()
            (root / "asound" / "cards").write_text(" 0 [TestBoard]: TestBoard - Test Audio\n", encoding="utf-8")
            (card / "dapm" / "Speaker").write_text("Speaker: Off in 0 out 0\n", encoding="utf-8")
            (card / "codec0" / "dapm" / "DAC").write_text(
                'DAC: Off in 0 out 0 - R4(0x0) mask 0x1\n stream Playback inactive\n',
                encoding="utf-8",
            )

            updates = []
            event = asyncio.Event()

            async def on_snap(snap):
                updates.append(snap)
                if len(updates) >= 2:
                    event.set()

            col = DapmdTargetCollector(
                [
                    str(DAPMD_BIN),
                    "--stdio",
                    "--debugfs-root",
                    str(root / "asoc"),
                    "--proc-asound",
                    str(root / "asound"),
                    "--card",
                    "TestBoard",
                    "--interval-ms",
                    "80",
                ],
                cache=TopologyCache(root / "cache"),
            )
            await col.start(on_snapshot=on_snap)
            try:
                snap1 = await col.get_snapshot_async()
                self.assertFalse(snap1.widgets["__ROOT__::Speaker"].power)

                # Mutate debugfs file like kernel DAPM transition
                (card / "dapm" / "Speaker").write_text(
                    'Speaker: On in 1 out 0\n in  "static" "DAC" "codec0"\n',
                    encoding="utf-8",
                )
                (card / "codec0" / "dapm" / "DAC").write_text(
                    'DAC: On in 1 out 1 - R4(0x1) mask 0x1\n stream Playback active\n out "static" "Speaker" "(null)"\n',
                    encoding="utf-8",
                )
                await asyncio.wait_for(event.wait(), timeout=2.0)
                latest = updates[-1]
                self.assertTrue(latest.widgets["__ROOT__::Speaker"].power)
                self.assertTrue(latest.widgets["codec0::DAC"].power)
                self.assertEqual(
                    latest.edges["codec0::DAC--[static]-->__ROOT__::Speaker"].state,
                    "active",
                )
            finally:
                await col.stop()

    def test_shell_collector_emits_valid_ndjson(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            card = root / "asoc" / "ShellBoard"
            (card / "dapm").mkdir(parents=True)
            (root / "asound").mkdir()
            (root / "asound" / "cards").write_text(" 1 [ShellBoard]: ShellBoard - Shell Board\n", encoding="utf-8")
            (card / "dapm" / "bias_level").write_text("On\n", encoding="utf-8")
            (card / "dapm" / "Headphone").write_text("Headphone: On in 1 out 0\n", encoding="utf-8")

            env = dict(os.environ)
            env["DAPM_DEBUGFS_ROOT"] = str(root / "asoc")
            env["DAPM_PROC_ASOUND"] = str(root / "asound")
            res = subprocess.run(
                [str(SHELL_COL), "ShellBoard"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            msgs = [json.loads(line) for line in res.stdout.splitlines() if line.strip()]
            snap_msg = next(m for m in msgs if m["type"] == "snapshot")
            snap = parse_ndjson_snapshot(snap_msg)
            self.assertEqual(snap.card_name, "ShellBoard")
            self.assertEqual(snap.alsa_index, 1)
            self.assertEqual(snap.bias_levels["__ROOT__"], "On")
            self.assertTrue(snap.widgets["__ROOT__::Headphone"].power)

    def test_ssh_target_validation_and_live_ro_default(self) -> None:
        with self.assertRaises(ValueError):
            SshShellCollector("-oProxyCommand=touch/tmp/pwn")
        col = SshShellCollector("root@192.168.1.50", script_path=SHELL_COL)
        srv = DapmStudioServer(col)
        self.assertTrue(srv.read_only)


if __name__ == "__main__":
    unittest.main()
