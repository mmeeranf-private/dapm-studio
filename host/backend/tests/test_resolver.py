# SPDX-License-Identifier: MIT
"""Tests for ControlResolver including 43-char ALSA truncation and stereo splitting."""

import unittest

from dapm_studio.debugfs_parser import build_edges_from_widgets, parse_widget_text
from dapm_studio.models import ControlInfo
from dapm_studio.resolver import resolve_controls


class ResolverTests(unittest.TestCase):
    def test_resolves_truncated_43_char_and_stereo_split_controls(self) -> None:
        w_src = parse_widget_text("c0", "Left DAC", 'Left DAC: On in 1 out 1\n out "Playback Switch" "Left Headphone PGA" "c0"\n')
        w_l = parse_widget_text(
            "c0",
            "Left Headphone PGA",
            'Left Headphone PGA: On in 1 out 1\n in  "Playback Switch" "Left DAC" "c0"\n',
        )
        w_r = parse_widget_text(
            "c0",
            "Right Headphone PGA",
            'Right Headphone PGA: On in 1 out 1\n in  "Playback Switch" "Left DAC" "c0"\n',
        )
        w_long = parse_widget_text(
            "c0",
            "Very Long Speaker Output Mixer Stage",
            'Very Long Speaker Output Mixer Stage: Off in 0 out 0\n in  "DAC Playback Switch" "Left DAC" "c0"\n',
        )
        widgets = {w.id: w for w in (w_src, w_l, w_r, w_long)}
        edges, _ = build_edges_from_widgets(widgets)

        # Kernel truncates 'Very Long Speaker Output Mixer Stage DAC Playback Switch' to 43 chars
        long_full = "Very Long Speaker Output Mixer Stage DAC Playback Switch"
        trunc_43 = long_full[:43]
        self.assertEqual(len(trunc_43), 43)

        controls = [
            ControlInfo(numid=1, name="Headphone PGA Playback Switch", ctl_type="BOOL", count=2, values=[True, False]),
            ControlInfo(numid=2, name="Headphone Playback Volume", ctl_type="INT", count=2, values=[40, 40]),
            ControlInfo(numid=3, name=trunc_43, ctl_type="BOOL", count=1, values=[False]),
        ]

        bindings = resolve_controls(widgets, edges, controls)
        by_edge = {b.edge_id: b for b in bindings if b.edge_id}

        l_edge_id = "c0::Left DAC--[Playback Switch]-->c0::Left Headphone PGA"
        r_edge_id = "c0::Left DAC--[Playback Switch]-->c0::Right Headphone PGA"
        long_edge_id = "c0::Left DAC--[DAC Playback Switch]-->c0::Very Long Speaker Output Mixer Stage"

        self.assertIn(l_edge_id, by_edge)
        self.assertEqual(by_edge[l_edge_id].channel_index, 0)
        self.assertEqual(by_edge[l_edge_id].match_tier, "stereo_split")

        self.assertIn(r_edge_id, by_edge)
        self.assertEqual(by_edge[r_edge_id].channel_index, 1)

        self.assertIn(long_edge_id, by_edge)
        self.assertEqual(by_edge[long_edge_id].match_tier, "truncated_43")
        self.assertEqual(by_edge[long_edge_id].control_numid, 3)

        # Widget-level volume binding should also attach to Left/Right Headphone PGA
        vol_bindings = [b for b in bindings if b.control_name == "Headphone Playback Volume"]
        self.assertEqual(len(vol_bindings), 2)
        self.assertEqual({b.channel_index for b in vol_bindings}, {0, 1})


if __name__ == "__main__":
    unittest.main()
