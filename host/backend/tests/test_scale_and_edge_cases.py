# SPDX-License-Identifier: MIT
"""Torture, edge-case, and 250+ widget scale tests for real-world hardware readiness."""

import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from dapm_studio.classifier import classify_widgets_and_edges
from dapm_studio.collectors import parse_ndjson_snapshot
from dapm_studio.ctl_parser import parse_amixer_contents
from dapm_studio.debugfs_parser import parse_debugfs_directory
from dapm_studio.diagnostics import diagnose_path
from dapm_studio.models import ControlInfo
from dapm_studio.resolver import resolve_controls
from dapm_studio.topology_cache import TopologyCache


REPO_ROOT = Path(__file__).resolve().parents[3]
SHELL_COL = REPO_ROOT / "target" / "collector_sh" / "dapm_collect.sh"


class ScaleAndEdgeCaseTests(unittest.TestCase):
    def test_amixer_dbminmax_bytes_and_duplicate_index_priority(self) -> None:
        raw = """numid=1,iface=MIXER,name='Line Playback Volume',index=0
  ; type=INTEGER,access=rw---R--,values=2,min=0,max=31,step=1
  : values=15,15
  | dBminmax-min=-46.50dB,max=0.00dB
numid=2,iface=MIXER,name='DAC Switch',index=0
  ; type=BOOLEAN,access=rw------,values=1
  : values=on
numid=3,iface=MIXER,name='DAC Switch',index=1
  ; type=BOOLEAN,access=rw------,values=1
  : values=off
numid=4,iface=MIXER,name='DSP Coeffs',index=0
  ; type=BYTES,access=rw------,values=4
  : values=0x01,0x02,0x03,0x04
"""
        ctls = parse_amixer_contents(raw)
        self.assertEqual(len(ctls), 4)
        self.assertIsNotNone(ctls[0].db_scale)
        assert ctls[0].db_scale is not None
        self.assertAlmostEqual(ctls[0].db_scale.min_db, -46.5)
        self.assertAlmostEqual(ctls[0].db_scale.step_db, 1.5)
        self.assertEqual(ctls[3].ctl_type, "BYTES")

    def test_shell_collector_escapes_backslashes_quotes_tabs_and_collects_streams(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            card = root / "asoc" / "Vendor-Board_v2"
            (card / "dapm").mkdir(parents=True)
            (card / "codec.1" / "dapm").mkdir(parents=True)
            (root / "asound" / "card0" / "pcm0p" / "sub0").mkdir(parents=True)

            # Intentional mismatch between debugfs dir name and proc card [id] with single card
            (root / "asound" / "cards").write_text(" 0 [VendorAudio    ]: Vendor-Board - Vendor\n", encoding="utf-8")
            (root / "asound" / "card0" / "pcm0p" / "sub0" / "info").write_text("name: HiFi Playback\n", encoding="utf-8")
            (root / "asound" / "card0" / "pcm0p" / "sub0" / "status").write_text(
                "state: RUNNING\nrate: 48000\nformat: S24_LE\nchannels: 2\n",
                encoding="utf-8",
            )
            # Widget raw with backslashes, tabs, quotes
            (card / "codec.1" / "dapm" / 'Weird "Widget"').write_text(
                'Weird "Widget": On in 1 out 0\n\tcomment \\path\\test\n',
                encoding="utf-8",
            )

            env = dict(os.environ)
            env["DAPM_DEBUGFS_ROOT"] = str(root / "asoc")
            env["DAPM_PROC_ASOUND"] = str(root / "asound")
            res = subprocess.run([str(SHELL_COL)], env=env, capture_output=True, text=True, check=True)
            msgs = [json.loads(line) for line in res.stdout.splitlines() if line.strip()]
            snap_msg = next(m for m in msgs if m["type"] == "snapshot")
            self.assertEqual(snap_msg["alsa_index"], 0)
            self.assertEqual(len(snap_msg["streams"]), 1)
            self.assertEqual(snap_msg["streams"][0]["state"], "RUNNING")

            snap = parse_ndjson_snapshot(snap_msg)
            self.assertIn('codec.1::Weird "Widget"', snap.widgets)

    def test_250_widget_sof_multi_codec_scale_pipeline(self) -> None:
        """Simulate a large 250-widget SOF DSP + dual-amp card and verify speed and accuracy."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            card = root / "sof-soundwire"
            (card / "dapm").mkdir(parents=True)
            (card / "soc-dsp" / "dapm").mkdir(parents=True)
            (card / "rt711.0-00" / "dapm").mkdir(parents=True)
            (card / "rt1316.1-00" / "dapm").mkdir(parents=True)

            # Build 250 widgets across 3 components + root pins
            controls: list[ControlInfo] = []
            prev_comp = "soc-dsp"
            prev_name = "AIF1 Playback"
            (card / "soc-dsp" / "dapm" / prev_name).write_text(
                f"{prev_name}: On in 1 out 1\n stream HiFi Playback active\n",
                encoding="utf-8",
            )

            for i in range(1, 249):
                comp = "soc-dsp" if i < 120 else ("rt711.0-00" if i < 200 else "rt1316.1-00")
                wname = f"Stage_{i:03d} Mixer" if i % 5 == 0 else f"Stage_{i:03d}"
                ctl = f"S{i} Switch" if i % 5 == 0 else "static"
                if ctl != "static":
                    controls.append(ControlInfo(numid=i, name=f"{wname} {ctl}", ctl_type="BOOL", count=1, values=[True]))
                prev_comp_lbl = "(null)" if prev_comp == "__ROOT__" else prev_comp
                (card / comp / "dapm" / wname).write_text(
                    f'{wname}: On in 1 out 1\n in  "{ctl}" "{prev_name}" "{prev_comp_lbl}"\n',
                    encoding="utf-8",
                )
                prev_comp, prev_name = comp, wname

            (card / "dapm" / "Speaker").write_text(
                f'Speaker: On in 1 out 0\n in  "static" "{prev_name}" "{prev_comp}"\n',
                encoding="utf-8",
            )

            t0 = time.monotonic()
            widgets, bias, edges, diags = parse_debugfs_directory(card)
            cache = TopologyCache(root / "cache")
            merged = cache.learn_and_merge("sof-soundwire", widgets, edges)
            bindings = resolve_controls(widgets, merged, controls)
            classify_widgets_and_edges(widgets, merged, controls, bindings)
            elapsed_ms = (time.monotonic() - t0) * 1000.0

            self.assertEqual(len(widgets), 250)
            self.assertEqual(len(merged), 249)
            self.assertEqual(diags, [])
            self.assertLess(elapsed_ms, 1000.0, f"250-widget pipeline took too long: {elapsed_ms:.1f}ms")

            from dapm_studio.models import CardSnapshot

            snap = CardSnapshot(
                card_name="sof-soundwire",
                alsa_index=0,
                timestamp_ms=int(time.time() * 1000),
                collector_mode="snapshot_dir",
                bias_levels=bias,
                widgets=widgets,
                edges=merged,
                controls=controls,
                bindings=bindings,
            )
            diag = diagnose_path(snap, "soc-dsp::AIF1 Playback", "__ROOT__::Speaker")
            self.assertTrue(diag.found)
            self.assertTrue(diag.is_fully_active)
            self.assertEqual(len(diag.path_widget_ids), 250)


if __name__ == "__main__":
    unittest.main()
