# SPDX-License-Identifier: MIT
"""Tests for debugfs_parser."""

import tempfile
import unittest
from pathlib import Path

from dapm_studio.debugfs_parser import (
    build_edges_from_widgets,
    parse_debugfs_directory,
    parse_pcm_status_text,
    parse_widget_text,
)
from dapm_studio.models import ROOT_COMPONENT


class DebugfsParserTests(unittest.TestCase):
    def test_parse_modern_widget_with_reg_stream_and_routes(self) -> None:
        raw = (
            'Left DAC: On (forced) in 1 out 2 - R4(0x3) mask 0x3\n'
            ' stream HiFi Playback active\n'
            ' in  "static" "DSP Playback" "soc-i2s-dsp"\n'
            ' out "DAC Switch" "Left Output Mixer" "cs42l51.0-004a"\n'
        )
        w = parse_widget_text("cs42l51.0-004a", "Left DAC", raw)
        self.assertEqual(w.name, "Left DAC")
        self.assertTrue(w.power)
        self.assertTrue(w.forced)
        self.assertEqual(w.in_count, 1)
        self.assertEqual(w.out_count, 2)
        self.assertEqual(w.stream_name, "HiFi Playback")
        self.assertTrue(w.stream_active)
        self.assertIsNotNone(w.reg)
        assert w.reg is not None
        self.assertEqual(w.reg.reg, "4")
        self.assertEqual(w.reg.reg_hex, "0x3")
        self.assertIsNone(w.reg.val)
        self.assertEqual(w.reg.mask, "0x3")
        self.assertEqual(len(w.raw_routes), 2)
        self.assertEqual(w.raw_routes[0].peer_component, "soc-i2s-dsp")

    def test_parse_null_component_and_long_reg_format(self) -> None:
        raw = (
            "Headphone Jack: Off in 0 out 1\n"
            " reg 1a, shift 3, mask 1, val 0, invert 1\n"
            ' in  "static" "Left Headphone PGA" "cs42l51.0-004a"\n'
        )
        w = parse_widget_text("(null)", "Headphone Jack", raw)
        self.assertEqual(w.component, ROOT_COMPONENT)
        self.assertFalse(w.power)
        self.assertIsNotNone(w.reg)
        assert w.reg is not None
        self.assertEqual(w.reg.shift, 3)
        self.assertTrue(w.reg.invert)

    def test_parse_directory_skips_bias_level_and_deduplicates_edges(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp) / "TestCard"
            (card / "dapm").mkdir(parents=True)
            (card / "codec.0" / "dapm").mkdir(parents=True)

            (card / "dapm" / "bias_level").write_text("Standby\n", encoding="utf-8")
            (card / "dapm" / "dapm_pop_time").write_text("0\n", encoding="utf-8")
            (card / "dapm" / "Speaker").write_text(
                'Speaker: On in 1 out 0\n in  "static" "SPK PGA" "codec.0"\n',
                encoding="utf-8",
            )
            (card / "codec.0" / "dapm" / "bias_level").write_text("On\n", encoding="utf-8")
            (card / "codec.0" / "dapm" / "SPK PGA").write_text(
                'SPK PGA: On in 1 out 1 - R7(0x1) mask 0x1\n out "static" "Speaker" "(null)"\n',
                encoding="utf-8",
            )

            widgets, bias, edges, diags = parse_debugfs_directory(card)
            self.assertEqual(len(widgets), 2)
            self.assertEqual(bias[ROOT_COMPONENT], "Standby")
            self.assertEqual(bias["codec.0"], "On")
            self.assertEqual(len(edges), 1)
            edge = next(iter(edges.values()))
            self.assertEqual(edge.state, "active")
            self.assertEqual(diags, [])

    def test_asymmetric_out_route_recovered(self) -> None:
        w1 = parse_widget_text("c0", "A", 'A: On in 0 out 1\n out "static" "B" "c0"\n')
        w2 = parse_widget_text("c0", "B", "B: Off in 0 out 0\n")
        edges, diags = build_edges_from_widgets({w1.id: w1, w2.id: w2})
        self.assertEqual(len(edges), 1)
        self.assertEqual(next(iter(edges.values())).state, "connected")
        self.assertTrue(any("Asymmetric" in d for d in diags))

    def test_two_field_cross_component_route_resolution(self) -> None:
        """Pre-6.10 kernels omit the 3rd component field on in/out lines."""
        w_sai = parse_widget_text(
            "soc-sai.0",
            "SAI CPU-Capture",
            'SAI CPU-Capture: On  in 24 out 1\n stream CPU-Capture active\n in  "static" "ADC Capture"\n',
        )
        w_adc = parse_widget_text(
            "codec-adc.0-004c",
            "ADC Capture",
            'ADC Capture: On  in 4 out 1\n stream Capture active\n out "static" "SAI CPU-Capture"\n',
        )
        edges, diags = build_edges_from_widgets({w_sai.id: w_sai, w_adc.id: w_adc})
        self.assertEqual(diags, [])
        self.assertEqual(len(edges), 1)
        edge = next(iter(edges.values()))
        self.assertEqual(edge.src_id, "codec-adc.0-004c::ADC Capture")
        self.assertEqual(edge.dst_id, "soc-sai.0::SAI CPU-Capture")
        self.assertEqual(edge.state, "active")

    def test_parse_pcm_status(self) -> None:
        info = "card: 0\ndevice: 0\nsubdevice: 0\nstream: PLAYBACK\nid: HiFi Playback\nname: HiFi Playback\n"
        status = "state: RUNNING\nowner_pid   : 1422\ntrigger_time: 12.0\nrate: 48000\nformat: S24_LE\nchannels: 2\n"
        pcm = parse_pcm_status_text(0, 0, "playback", status, info)
        self.assertEqual(pcm.name, "HiFi Playback")
        self.assertEqual(pcm.state, "RUNNING")
        self.assertEqual(pcm.owner_pid, 1422)
        self.assertEqual(pcm.rate, 48000)
        self.assertEqual(pcm.format, "S24_LE")
        self.assertEqual(pcm.channels, 2)


if __name__ == "__main__":
    unittest.main()
