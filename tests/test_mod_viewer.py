"""Synthetic tests for the separately pinned MM9PDY viewer."""
from dataclasses import replace
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from pi32v2_emu.encoding import enc
from uv5rmini_emu import board, mm9pdy, radio, viewer


class ModViewer(TestCase):
    def setUp(self):
        self.app = enc("goto.s", n=0x7ff) + enc("goto.s", n=0x7ff)
        self.pins = tuple(replace(r, app_size=len(self.app), app_hash=sha256(self.app).hexdigest())
                          for r in mm9pdy.RELEASES)
        self.enterContext(patch.object(mm9pdy, "RELEASES", self.pins))

    def test_boundaries(self):
        base = self.pins[0].base
        for name, data in (("different", self.app), (base, self.app[:-1]), (base, b"x"+self.app[1:])):
            with self.assertRaisesRegex(ValueError, "MM9PDY"):
                mm9pdy.boot(mm9pdy.Import(name, data))
        with self.assertRaises(ValueError):
            radio.boot(self.app)
        with self.assertRaises(ValueError):
            viewer.OpenSession(self.app, None)
        self.assertFalse(viewer.RawSession(self.app, None).h.breakpoints)
        with patch.object(mm9pdy, "RELEASES", self.pins[:1]), self.assertRaises(ValueError):
            mm9pdy.boot(mm9pdy.Import(self.pins[1].base, self.app))

    def test_cli(self):
        guest = mm9pdy.Import(self.pins[0].base, self.app)
        args = ["viewer", "--mm9pdy", "app.bin", "--check"]
        with patch("sys.argv", args), patch.object(mm9pdy, "read", return_value=guest), \
                patch.object(viewer, "run_mod") as run:
            viewer.main()
            run.assert_called_once_with(guest, True)

    def small_boot(self, build):
        # Put the stand-in contract at the first of two synthetic loops.
        with patch.object(build, "check_hang", board.APP), patch.object(build, "check_pass", board.APP + 2), \
                patch.object(radio, "BOOT_STEPS", 2), patch.object(radio, "BOOT_SETTLE_MS", 0):
            return mm9pdy.boot(mm9pdy.Import(build.name, self.app))

    def test_one_handoff(self):
        for build in radio.BUILDS:
            d = self.small_boot(build)
            self.assertIs(d.build, build)
            self.assertEqual(d.layout.name, "synthetic-v027" if build.name == "nrf-v0.27" else "synthetic")
            self.assertEqual((d.h.pc, d.check_skips), (board.APP + 2, 1))
            self.assertNotIn(board.APP, d.h.breakpoints)
            self.assertEqual(d.h.core.peek(board.APP, len(self.app)), self.app)
            d.h.pc = board.APP
            d.run(5)
            self.assertEqual((d.h.pc, d.check_skips), (board.APP, 1))

    def test_panel_safety(self):
        for violation in ("tx", "internal", "external"):
            d = self.small_boot(radio.BUILDS[0])
            s = viewer.MiniRadio(d, None)
            s.set_key("UP", True)
            if violation == "tx":
                d.h.rf.tx_writes += 1
            elif violation == "internal":
                d.h.int_flash.writes.append((2, 0, 1))
            else:
                d.h.ext_flash.writes.append((2, 0xf000, 0xf001))
            with self.assertRaises(radio.UnsafeAction):
                s.advance(1, 1)
            self.assertFalse(d.h.keypad.pressed)
            with self.assertRaises(radio.UnsafeAction):
                s.reset()
