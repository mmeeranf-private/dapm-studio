# SPDX-License-Identifier: MIT
"""Tests for amixer, tinymix, and dapmd control parsers."""

import unittest

from dapm_studio.ctl_parser import (
    parse_amixer_contents,
    parse_dapmd_controls,
    parse_tinymix_contents,
)


class CtlParserTests(unittest.TestCase):
    def test_parse_amixer_contents(self) -> None:
        sample = """numid=5,iface=MIXER,name='HP Mux'
  ; type=ENUMERATED,access=rw------,values=1,items=3
  ; Item #0 'Output Mixer'
  ; Item #1 'DAC Direct'
  ; Item #2 'Mic Monitor'
  : values=0
numid=8,iface=MIXER,name='Headphone Playback Volume'
  ; type=INTEGER,access=rw---R--,values=2,min=0,max=63,step=1
  : values=48,48
  | dBscale-min=-51.50dB,step=1.00dB,mute=1
numid=9,iface=MIXER,name='Status ReadOnly'
  ; type=BOOLEAN,access=r--i----,values=1
  : values=off
"""
        ctls = parse_amixer_contents(sample)
        self.assertEqual(len(ctls), 3)

        mux = ctls[0]
        self.assertEqual(mux.ctl_type, "ENUM")
        self.assertEqual(mux.items, ["Output Mixer", "DAC Direct", "Mic Monitor"])
        self.assertEqual(mux.values, ["Output Mixer"])
        self.assertTrue(mux.is_writable)

        vol = ctls[1]
        self.assertEqual(vol.ctl_type, "INT")
        self.assertEqual(vol.values, [48, 48])
        self.assertIsNotNone(vol.db_scale)
        assert vol.db_scale is not None
        self.assertAlmostEqual(vol.db_scale.min_db, -51.5)
        self.assertTrue(vol.db_scale.mute)

        ro = ctls[2]
        self.assertFalse(ro.is_writable)
        self.assertTrue(ro.inactive)
        self.assertEqual(ro.values, [False])

    def test_parse_tinymix_contents(self) -> None:
        sample = """Number of controls: 3
ctl\ttype\tnum\tname\tvalue
0\tBOOL\t1\tMaster Playback Switch\tOn
1\tINT\t2\tMaster Playback Volume\t49, 49 (range 0->63)
2\tENUM\t1\tADC Mux\t> Internal Mic, Line In
"""
        ctls = parse_tinymix_contents(sample)
        self.assertEqual(len(ctls), 3)
        self.assertEqual(ctls[0].values, [True])
        self.assertEqual(ctls[1].values, [49, 49])
        self.assertEqual(ctls[1].min_val, 0)
        self.assertEqual(ctls[1].max_val, 63)
        self.assertEqual(ctls[2].items, ["Internal Mic", "Line In"])
        self.assertEqual(ctls[2].values, ["Internal Mic"])

    def test_parse_dapmd_json_controls(self) -> None:
        raw = [
            {
                "numid": 12,
                "name": "HP Mux",
                "type": "ENUM",
                "count": 1,
                "items": ["DAC", "Line"],
                "values": ["DAC"],
                "access": ["READ", "WRITE"],
            }
        ]
        ctls = parse_dapmd_controls(raw)
        self.assertEqual(len(ctls), 1)
        self.assertEqual(ctls[0].numid, 12)
        self.assertEqual(ctls[0].values, ["DAC"])


if __name__ == "__main__":
    unittest.main()
