import unittest

from pi32v2_emu.viewer import Advance, Controller


class MiniGuest(unittest.TestCase):
    def setUp(self):
        from uv5rmini_emu.viewer_mini import MiniSession
        self.s = MiniSession()
        self.c = Controller(self.s)
        self.m = self.s.board

    def test_pixels(self):
        self.c.resume(0)
        for i, key in enumerate((None, "UP", "UP", None, "DOWN", None), 1):
            if key:
                self.c.down("keyboard", key)
            else:
                self.c.up("keyboard")
            self.c.tick(0)
            self.assertEqual(self.m.now, self.s.quantum*i)
            self.assertEqual(self.m.core.pc, 0x400000)
            self.assertEqual(self.m.spi1.bytes, 8203*i)
            self.assertEqual(self.m.lcd.pixels, 4096*i)
            self.assertEqual(self.m.keypad.pressed, {key} if key else set())
            colour = 2016 if key == "UP" else 31
            row = [0]*32 + [colour]*64 + [0]*32
            self.assertEqual(self.m.lcd.frame, [0]*4096 + row*64 + [0]*4096)
            pixel = b"\x00\xff\x00" if key == "UP" else b"\x00\x00\xff"
            line = bytes(96) + pixel*64 + bytes(96)
            self.assertEqual(self.c.frame().pixels, bytes(12288) + line*64 + bytes(12288))
        self.assertFalse(self.m.int_flash.writes or self.m.ext_flash.writes or self.m.rf.writes)

    def test_step_and_replay(self):
        snapshots = []
        for _ in range(2):
            self.c.down(1, "UP")
            self.c.step()
            self.assertEqual(self.m.now, 1)
            self.assertEqual(self.s.advance(10, 3), Advance(3, 3, "time"))
            self.s.advance(self.s.quantum - 4, self.s.quantum)
            snapshots.append((self.m.lcd.png(), self.m.now, self.m.core.pc))
            self.s.advance(40, 40)
            self.assertTrue(self.m.lcd.selected)
            self.c.reset()
            self.assertFalse(self.m.lcd.selected or self.m.keypad.pressed or self.m.now)
            self.assertFalse(any(self.c.frame().pixels))
        self.assertEqual(*snapshots)
