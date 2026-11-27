# SPDX-License-Identifier: MIT
"""Regression suite spanning kernel ASoC eras (5.x / 6.4 / 6.10+), tinymix, and DOT export."""

import tempfile
import unittest
from pathlib import Path

from dapm_studio.classifier import classify_widgets_and_edges
from dapm_studio.ctl_parser import parse_tinymix_contents
from dapm_studio.debugfs_parser import parse_debugfs_directory
from dapm_studio.diagnostics import export_dot_graph
from dapm_studio.models import CardSnapshot
from dapm_studio.resolver import resolve_controls


class KernelMatrixTests(unittest.TestCase):
    def test_kernel_5x_long_reg_tinymix_and_dot_export(self) -> None:
        """Verify Linux 5.x reg/shift/mask/val/invert lines + tinymix + DOT export."""
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp) / "LegacyCard"
            (card / "dapm").mkdir(parents=True)
            (card / "codec-i2c.0-001a" / "dapm").mkdir(parents=True)
            (card / "dapm" / "bias_level").write_text("On\n", encoding="utf-8")
            (card / "codec-i2c.0-001a" / "dapm" / "DAC").write_text(
                'DAC: On  in 1 out 1 - reg 0x10, shift 3, mask 0x1f, val 0x12, invert 0\n'
                ' stream HiFi Playback active\n'
                ' out "Switch" "Headphone"\n',
                encoding="utf-8",
            )
            (card / "dapm" / "Headphone").write_text(
                'Headphone: On  in 1 out 0\n in "Switch" "DAC"\n',
                encoding="utf-8",
            )

            widgets, bias, edges, diags = parse_debugfs_directory(card)
            self.assertEqual(diags, [])
            dac = widgets["codec-i2c.0-001a::DAC"]
            self.assertIsNotNone(dac.reg)
            assert dac.reg is not None
            self.assertEqual(dac.reg.reg, "0x10")
            self.assertEqual(dac.reg.shift, 3)
            self.assertEqual(dac.reg.val, "0x12")

            ctls = parse_tinymix_contents(
                "Mixer name: 'LegacyCard'\n"
                "Number of controls: 2\n"
                "ctl\ttype\tnum\tname                                     value\n"
                "0\tBOOL\t1\tHeadphone Switch                         On\n"
                "1\tINT\t2\tDAC Playback Volume                      18, 18 (range 0->31)\n"
            )
            bindings = resolve_controls(widgets, edges, ctls)
            classify_widgets_and_edges(widgets, edges, ctls, bindings)
            self.assertTrue(any(b.control_name == "Headphone Switch" for b in bindings))

            snap = CardSnapshot(
                card_name="LegacyCard",
                alsa_index=0,
                timestamp_ms=1,
                collector_mode="snapshot_dir",
                bias_levels=bias,
                widgets=widgets,
                edges=edges,
                controls=ctls,
                bindings=bindings,
            )
            dot = export_dot_graph(snap)
            self.assertIn('digraph "LegacyCard"', dot)
            self.assertIn("codec-i2c.0-001a::DAC", dot)
            self.assertIn('-> "__ROOT__::Headphone"', dot)

    def test_kernel_6_10_three_field_null_component_and_mux_enum(self) -> None:
        """Verify modern 3-field routes with '(null)' component and SND_SOC_DAPM_MUX enum binding."""
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp) / "ModernCard"
            (card / "dapm").mkdir(parents=True)
            (card / "soc-dsp" / "dapm").mkdir(parents=True)
            (card / "soc-dsp" / "dapm" / "I2S In").write_text(
                'I2S In: On in 0 out 1\n stream Playback active\n out "I2S0" "Out Mux" "(null)"\n',
                encoding="utf-8",
            )
            (card / "dapm" / "Out Mux").write_text(
                'Out Mux: On in 1 out 0 - R8(0x0008) mask 0x3\n in "I2S0" "I2S In" "soc-dsp"\n',
                encoding="utf-8",
            )
            widgets, _, edges, diags = parse_debugfs_directory(card)
            self.assertEqual(diags, [])
            self.assertIn("soc-dsp::I2S In--[I2S0]-->__ROOT__::Out Mux", edges)


if __name__ == "__main__":
    unittest.main()
