"""Synthetic Open profile checks, without firmware or external files."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from pi32v2_emu.encoding import enc
from uv5rmini_emu import board, radio, viewer
from test_raw import sample


def command(chip, data):
    chip.cs(0)
    for value in data:
        chip.xfer(value)
    chip.cs(1)


def write(chip, at, data=b"X", op=2):
    command(chip, b"\x06")
    command(chip, bytes([op]) + at.to_bytes(3, "big") + data)


class Open(TestCase):
    def setUp(self):
        self.data = enc("goto.s", n=0x7ff) + b"v1.0.22-c5e5edf"
        self.pin = patch.dict(board.OPEN_BUILDS, {sha256(self.data).hexdigest(): "test"})
        self.pin.start()
        self.addCleanup(self.pin.stop)

    def test_panel_tick_leaves_time_for_repaint(self):
        session = viewer.OpenSession(self.data, None)
        control = viewer.viewer.Controller(session)
        control.resume(1.0)
        control.tick(1.1)
        self.assertGreater(session.h.now, 0)
        self.assertLessEqual(session.h.now, 2 * viewer.keypad.MS)

    def test_identity(self):
        with self.assertRaisesRegex(ValueError, "Open"):
            viewer.OpenSession(self.data + b"x", None)
        with self.assertRaises(ValueError):
            radio.boot(self.data)
        raw = viewer.RawSession(self.data, None)
        write(raw.h.ext_flash, 0xa800)
        self.assertIn("external", raw.advance(1, 1).reason)
        s = viewer.OpenSession(self.data, None)
        self.assertFalse(s.h.breakpoints)
        self.assertIsNone(s.h.on_fault)
        self.assertNotIn("ff", s.h.native)
        self.assertEqual(s.h.core.peek(board.APP, len(self.data)), self.data)
        self.assertEqual(s.h.core.get_reg(0), 0)
        s.h.ext_flash.writes.append((2, 0xf000, 0xf001))
        self.assertIn("external", s.advance(1, 1).reason)

    def test_panel(self):
        data = sample()
        with patch.dict(board.OPEN_BUILDS, {sha256(data).hexdigest(): "test"}):
            s = viewer.OpenSession(data, None)
            for pressed, colour in ((False, 31), (True, 2016), (False, 31)):
                s.set_key("UP", pressed)
                s.advance(1024, 1024)
                self.assertFalse(s.reason)
                self.assertEqual(s.h.lcd.frame[32*128+32], colour)

    def test_cli_mismatch(self):
        with TemporaryDirectory() as tmp:
            app = Path(tmp) / "firmware.bin"
            app.write_bytes(self.data + b"x")
            with patch("sys.argv", ["viewer", "--open", str(app)]), patch.object(viewer, "artwork") as art:
                with self.assertRaisesRegex(SystemExit, "expected a tested Open"):
                    viewer.main()
                art.assert_not_called()

    def test_timers(self):
        s = viewer.OpenSession(self.data, None)
        for t in (s.h.timer2, s.h.timer3):
            t.write(8, 4, 1000)
            t.write(0, 4, 0x39)
        self.assertEqual(s.h.timer3.irq, 7)
        self.assertEqual(s.advance(1280, 1280).counts, 1280)
        for t in (s.h.timer2, s.h.timer3):
            self.assertEqual(t.read(4, 4), 10)

    def test_settings(self):
        s = viewer.OpenSession(self.data, None)
        for at in (0x8000, 0x8010, 0x9000, 0x9070, 0xa800, 0xa900):
            write(s.h.ext_flash, at)
            self.assertEqual(s.h.ext_flash.data[at], ord("X"))
        self.assertEqual(s.advance(1, 1).steps, 1)
        s.set_key("UP", True)
        s.reset()
        self.assertFalse(s.h.keypad.pressed)
        self.assertFalse(s.h.ext_flash.writes)
        self.assertEqual(s.h.ext_flash.data[0xa800], 255)
        self.assertEqual((s.h.pc, s.h.now), (board.APP, 0))

    def test_protected(self):
        s = viewer.OpenSession(self.data, None)
        cases = [(0x7fff, 2), (0x8007, 2), (0x9f6f, 2), (0xa81f, 2), (0xa920, 2),
                 (0xf000, 2), (0x209010, 2), (0x90ff, 2), (0x9000, 0x20), (0, 0xc7)]
        for addr, op in cases:
            chip = s.h.ext_flash
            chip.data[0x9000] = 0
            write(chip, addr, b"XX", op)
            self.assertFalse(chip.writes)
            self.assertEqual(chip.data[0x9000], 0)
            self.assertIn("external", s.advance(1, 1).reason)
            s.reset()
        write(s.h.int_flash, 0x9000)
        self.assertIn("internal", s.advance(1, 1).reason)
        s.reset()
        s.h.rf.tx_writes = 1
        self.assertIn("TX", s.advance(1, 1).reason)
