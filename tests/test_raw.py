"""Raw entry and real GPIO/SPI operation without a firmware fixture."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pi32v2_emu.encoding import enc
from pi32v2_emu.viewer import Controller
from uv5rmini_emu import board, radio, viewer, viewer_mini


def sample():
    # Supply the demo's register and pixel inputs in guest instructions.
    code = []
    for addr, colour in ((0, 0xe007e007), (8192, 0x1f001f00)):
        code += [enc("li.u32", r=1, n=addr), enc("li.u32", r=0, n=colour),
                 enc("st.w", b=1, n=0, d=0)]
    for i, addr in enumerate((board.GPIO, board.GPIO + 64, board.GPIO + 128, board.P33, board.SPI1), 1):
        code.append(enc("li.u32", r=i, n=addr))
    return b"".join(code) + viewer_mini.guest(repeat=True)[0]


LOOP = enc("goto.s", n=0x7ff)


class Raw(unittest.TestCase):
    def test_entry(self):
        for build in radio.BUILDS:
            data = LOOP + bytes(build.version_at - len(LOOP)) + build.version + board.DELAY_LOOP
            with self.assertRaises(ValueError):
                radio.boot(data)
            with patch.object(board, "delay_loops", side_effect=AssertionError):
                s = viewer.RawSession(data, None)
                self.assertFalse(s.h.breakpoints)
                self.assertIsNone(s.h.on_fault)
                self.assertEqual(s.h.core.peek(board.FLASH, 256), bytes([255])*256)
                self.assertEqual(s.h.core.peek(board.APP, len(data)), data)
                self.assertEqual(s.h.core.get_reg(0), 0)
                self.assertEqual(s.h.pc, board.APP)
                s.h.core.poke(radio.TX_FLAG, b"\x01")  # unrelated to raw guest RF
                self.assertEqual(s.advance(100, 8).counts, 8)
                self.assertEqual(s.h.pc, board.APP)

    def test_files(self):
        with TemporaryDirectory() as tmp:
            for name, data in (("x.ufw", LOOP), ("x", b""), ("x", b"x"), ("x", bytes(board.FLASH_SIZE)),
                               ("x", b"\x7fELF"), ("x", b"PK\x03\x04")):
                p = Path(tmp) / name
                p.write_bytes(data)
                with self.assertRaises(ValueError):
                    viewer.raw(p)
            p.write_bytes(LOOP)
            with self.assertRaises(ValueError):
                viewer.stock(p)
            self.assertEqual(viewer.raw(p), LOOP)

    def test_cli(self):
        with TemporaryDirectory() as tmp:
            app = Path(tmp) / "app.bin"
            app.write_bytes(LOOP)
            args = ["viewer", str(app), "--check"]
            with patch("sys.argv", args), self.assertRaisesRegex(SystemExit, "stock Mini"):
                viewer.main()
            with patch("sys.argv", args + ["--experimental"]), redirect_stdout(StringIO()) as out:
                viewer.main()
                self.assertIn("limit reached after 4096 steps, 4096 counts", out.getvalue())
                app.write_bytes(b"\xff"*8)
                with self.assertRaisesRegex(SystemExit, "fault at 0x"):
                    viewer.main()

    def test_idle_budget(self):
        s = viewer.RawSession(enc("idle"), None)
        self.assertEqual(s.advance(100, 32).counts, 32)
        with self.assertRaises(ValueError):
            s.advance(1, s.quantum + 1)

    def test_display(self):
        s = viewer.RawSession(sample(), None)
        control = Controller(s)
        blank = control.frame()
        for _ in range(2):
            for down, expected in ((False, 31), (True, 2016), (False, 31)):
                s.set_key("UP", down)
                result = s.advance(1024, 1024)
                self.assertIn(result.reason, ("budget", "time"))
                self.assertEqual(s.h.lcd.frame[32*128+32], expected)
                self.assertNotEqual(control.frame(), blank)
            control.down(1, "UP")
            control.reset()
            self.assertFalse(control.held or s.h.keypad.pressed)
            self.assertEqual(control.frame(), blank)
            self.assertEqual((s.h.pc, s.h.now), (board.APP, 0))

    def test_fault(self):
        s = viewer.RawSession(b"\xff"*8, None)
        c = Controller(s)
        for _ in range(2):
            c.down(1, "MENU")
            c.resume(0)
            c.tick(1)
            self.assertRegex(c.reason, "fault.*0x")
            self.assertFalse(c.running or c.held or s.h.keypad.pressed)
            c.reset()

    def test_safety(self):
        for field, message in (("rf", "TX"), ("int_flash", "internal"), ("ext_flash", "external")):
            s = viewer.RawSession(LOOP, None)
            s.set_key("UP", True)
            if field == "rf":
                gpio = s.h.gpio
                gpio.write(128, 4, 2)
                for bit in f"{0x30:08b}{0xC1FE:016b}":
                    gpio.write(128, 4, int(bit))
                    gpio.write(0, 4, 8)
                    gpio.write(0, 4, 8 | (1 << 10))
                gpio.write(128, 4, 2)
            else:
                chip = getattr(s.h, field)
                for packet in (b"\x06", b"\x02\0\0\0X"):
                    chip.cs(0)
                    for byte in packet:
                        chip.xfer(byte)
                    chip.cs(1)
                self.assertEqual(chip.data[0], 255)
            self.assertIn(message, s.advance(1, 1).reason)
            self.assertFalse(s.h.keypad.pressed)
            self.assertEqual(s.advance(1, 1).steps, 0)
            s.reset()
            self.assertEqual(s.advance(1, 1).steps, 1)
