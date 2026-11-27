# SPDX-License-Identifier: MIT
"""Tests for Simulator power propagation, TopologyCache, and Path Diagnostics."""

import tempfile
import unittest

from dapm_studio.diagnostics import (
    diagnose_path,
    diff_snapshots,
    export_amixer_script,
    export_ucm_sequence,
)
from dapm_studio.models import ROOT_COMPONENT, WidgetType, make_widget_id
from dapm_studio.simulator import DapmSimulator
from dapm_studio.topology_cache import TopologyCache


class SimulatorAndDiagnosticsTests(unittest.TestCase):
    def test_power_propagation_and_topology_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = TopologyCache(tmp)
            sim = DapmSimulator(cache=cache)

            snap_hp = sim.build_snapshot()
            hp_jack = make_widget_id(ROOT_COMPONENT, "Headphone Jack")
            spk = make_widget_id(ROOT_COMPONENT, "Speaker")
            sysclk = make_widget_id("cs42l51.0-004a", "SYSCLK")
            mic_bias = make_widget_id("cs42l51.0-004a", "Mic Bias")
            adc = make_widget_id("cs42l51.0-004a", "Left ADC")

            # Initially HiFi Playback -> Headphone Jack is On, Speaker & Capture are Off
            self.assertTrue(snap_hp.widgets[hp_jack].power)
            self.assertTrue(snap_hp.widgets[sysclk].power)
            self.assertFalse(snap_hp.widgets[spk].power)
            self.assertFalse(snap_hp.widgets[adc].power)
            self.assertFalse(snap_hp.widgets[mic_bias].power)
            self.assertEqual(snap_hp.widgets[sysclk].widget_type, WidgetType.CLOCK)

            # Route Speaker Mux -> Output Mixer, then verify Speaker powers On
            sim.set_control(name="Speaker Mux", values=["Output Mixer"])
            snap_both = sim.build_snapshot()
            self.assertTrue(snap_both.widgets[spk].power)

            # Switch Speaker Mux back to None -> cached edge must stay as learned_inactive
            sim.set_control(name="Speaker Mux", values=["None"])
            snap_after = sim.build_snapshot()
            self.assertFalse(snap_after.widgets[spk].power)
            spk_edge = "cs42l51.0-004a::Left Output Mixer--[Output Mixer]-->cs42l51.0-004a::Speaker Mux"
            self.assertIn(spk_edge, snap_after.edges)
            self.assertEqual(snap_after.edges[spk_edge].state, "learned_inactive")

            # Diagnose path from AIF1 Playback -> Speaker: must identify learned_inactive Speaker Mux!
            diag = diagnose_path(
                snap_after,
                make_widget_id("soc-i2s-dsp", "AIF1 Playback"),
                spk,
            )
            self.assertTrue(diag.found)
            self.assertFalse(diag.is_fully_active)
            self.assertTrue(any(b.kind == "disconnected_edge" and b.suggested_control == "Speaker Mux" for b in diag.blockers))

            # Diff snap_hp vs snap_both
            diff = diff_snapshots(snap_hp, snap_both)
            changed_wids = {w["id"] for w in diff["widget_changes"]}
            self.assertIn(spk, changed_wids)
            self.assertTrue(any(c["name"] == "Speaker Mux" for c in diff["control_changes"]))

            # Export amixer + UCM scripts
            script = export_amixer_script(snap_both)
            self.assertIn("amixer -c \"$CARD\" cset name='Speaker Mux' 'Output Mixer'", script)
            ucm = export_ucm_sequence(snap_both)
            self.assertIn("EnableSequence [", ucm)

    def test_capture_stream_and_mic_bias_supply(self) -> None:
        sim = DapmSimulator()
        sim.set_stream_active("HiFi Capture", True)
        snap = sim.build_snapshot()
        self.assertTrue(snap.widgets[make_widget_id("cs42l51.0-004a", "Left ADC")].power)
        self.assertTrue(snap.widgets[make_widget_id("cs42l51.0-004a", "Mic Bias")].power)
        self.assertTrue(snap.widgets[make_widget_id(ROOT_COMPONENT, "Internal Mic")].power)


if __name__ == "__main__":
    unittest.main()
