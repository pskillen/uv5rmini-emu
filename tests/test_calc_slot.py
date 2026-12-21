"""Exercise the run slot with synthetic instructions and a no-op storage formatter."""
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from pi32v2_emu.encoding import enc
from uv5rmini_emu import board, calc_slot
from test_open import command, write


def fixture():
    image = board.erased(0x41000)
    i = 0x01E212C8 - board.APP
    image[i:i + 2] = enc("rts")
    return bytes(image)


class RunSlot(TestCase):
    def setUp(self):
        self.app = fixture()
        self.enterContext(patch.dict(board.OPEN_BUILDS, {sha256(self.app).hexdigest(): "test"}))

    def boot(self):
        return board.boot_harness(self.app, open_mini=True, calc_run=True)

    def test_profile(self):
        for extra in ({}, {"raw": True}, {"open_mini": True, "calc_install": True, "uart1_rx": True},
                      {"open_mini": True, "int_flash": b"x"}, {"open_mini": True, "ext_flash": b"x"}):
            with self.assertRaises(ValueError):
                board.boot_harness(self.app, calc_run=True, **extra)
        with self.assertRaises(ValueError):
            board.boot_harness(self.app + b"x", open_mini=True, calc_run=True)
        normal = board.boot_harness(self.app, open_mini=True)
        self.assertIsInstance(normal.int_flash, board.ReadOnlyNor)
        self.assertIn((board.CS_INT_FLASH, "internal"), normal.gpio.roles)
        self.assertIn((13, "internal"), self.boot().gpio.roles)
        normal.core.poke(calc_slot.XIP, b"occupied")
        with self.assertRaisesRegex(ValueError, "occupied"):
            calc_slot.Slot(self.app, normal.core)

    def test_bad_writes(self):
        for op, addr, size in (
            (0x20, 0x4100, 0), (0x20, 0x3D000, 0), (0x20, 0x40000, 0), (0x20, 0x13E000, 0),
            (0x20, 0x3E001, 0), (0x20, 0x3E000, 1), (0x20, 0x3F000, 0), (0x20, 0x56000, 0),
            (0x52, 0x3E000, 0), (0xD8, 0x3E000, 0), (0x81, 0x3E000, 0), (0x60, 0, 0), (0xC7, 0, 0),
            (2, 0x3E100, 255), (2, 0x3E100, 257), (2, 0x3E101, 256), (2, 0x13E100, 256),
            (2, 0x4100, 256), (2, 0x3E000, 256), (2, 0x3F100, 32),
        ):
            with self.subTest(op=op, addr=addr, size=size):
                h = self.boot()
                chip = h.int_flash
                if op == 2:
                    write(chip, 0x3E000, b"", 0x20)
                    write(chip, 0x3F000, b"", 0x20)
                before = bytes(chip.data), list(chip.writes), h.core.peek(calc_slot.XIP, 8192)
                write(chip, addr, bytes(size), op)
                self.assertTrue(chip.denied)
                self.assertEqual((chip.data, chip.writes, h.core.peek(calc_slot.XIP, 8192)), before)

    def test_read_bounds(self):
        for op, addr, n in ((3, 0x4100, 33), (3, 0x104100, 1), (3, 0x40000, 1),
                            (3, 0x56000, 65), (3, 0x3F100, 33), (11, 0x4100, 1)):
            chip = self.boot().int_flash
            command(chip, bytes([op]) + addr.to_bytes(3, "big") + bytes(n))
            self.assertTrue(chip.denied)
            self.assertFalse(chip.writes)

    def test_completed_write_invalidates_decode_and_reboots(self):
        h = self.boot()
        chip = h.int_flash
        pc = calc_slot.XIP + 256
        before = h.core.peek(board.APP, len(self.app))
        for op, a, b in calc_slot.WRITES:
            if op == 0x20:
                write(chip, a, b"", op)
            elif a == 0x3E100:
                # Decode one instruction at this address before the SPI write.
                h.core.poke(pc, enc("nop"))
                h.core.pc = pc
                self.assertEqual(h.core.run(1), 1)
                self.assertEqual(h.core.get_reg(3), 0)
                data = enc("add.ri.neg7", r=3, n=127)
                command(chip, b"\x06")
                chip.cs(0)
                for byte in b"\x02" + a.to_bytes(3, "big") + data.ljust(256, b"\xff"):
                    chip.xfer(byte)
                self.assertEqual(h.core.peek(pc, 2), enc("nop"))
                chip.cs(1)
                h.core.pc = pc
                self.assertEqual(h.core.run(1), 1)
                self.assertEqual(h.core.get_reg(3), 0xffffffff)
            else:
                write(chip, a, bytes(b - a))
        self.assertEqual(tuple(chip.writes), calc_slot.WRITES)
        self.assertFalse(chip.denied)
        after = h.core.peek(board.APP, len(self.app))
        offset = calc_slot.XIP - board.APP
        self.assertEqual(before[:offset], after[:offset])
        self.assertEqual(before[offset + 8192:], after[offset + 8192:])
        other = self.boot()
        other.int_flash.restore_cache(chip)
        self.assertEqual(other.core.peek(board.APP, len(self.app)), after)
        write(other.int_flash, 0x3E000, b"", 0x20)
        self.assertTrue(other.int_flash.denied)
        self.assertFalse(other.int_flash.writes)
        chip.data[0x3E100] ^= 1
        with self.assertRaises(ValueError):
            self.boot().int_flash.restore_cache(chip)
        with self.assertRaises(ValueError):
            self.boot().int_flash.restore_cache(self.boot().int_flash)

    def test_close_rejects_incomplete_and_protected_changes(self):
        chip = self.boot().int_flash
        chip.check_close()
        chip.data[0x4100] ^= 1
        with self.assertRaises(ValueError):
            chip.check_close()
        chip.data[0x4100] ^= 1
        write(chip, calc_slot.START, b"", 0x20)
        with self.assertRaises(ValueError):
            chip.check_close()

    def test_both_orders_and_cache_boundary(self):
        names = ("ANTENNA", "CALC")

        def boot():
            return board.boot_harness(self.app, open_mini=True, calc_run=names).int_flash

        def program(chip, plan):
            for op, a, b in plan:
                write(chip, a, b"" if op == 0x20 else bytes(b - a), op)
            chip.check_close()

        for first, second in (names, names[::-1]):
            chip = boot()
            program(chip, calc_slot.allocation(first, 0x3e000))
            restored = boot()
            restored.restore_cache(chip)
            base = 0x3f000 if first == "ANTENNA" else 0x40000
            program(restored, calc_slot.allocation(second, base))
            self.assertEqual(len(chip.writes) + len(restored.writes), 27)
            self.assertFalse(restored.denied)
            write(restored, 0x41000, b"", 0x20)
            self.assertTrue(restored.denied)
        with self.assertRaises(ValueError):
            self.boot().int_flash.restore_cache(chip)
        for invalid in (("OTHER",), ("CALC", "CALC")):
            with self.assertRaises(ValueError):
                board.boot_harness(self.app, open_mini=True, calc_run=invalid)

    def test_direct_panel_reset_after_switch(self):
        from uv5rmini_emu import calc, viewer

        names = ("CALC", "ANTENNA")

        def boot():
            return board.boot_harness(self.app, open_mini=True, calc_run=names)

        def program(chip, name, base):
            for op, a, b in calc_slot.allocation(name, base):
                write(chip, a, b"" if op == 0x20 else bytes(b - a), op)
            chip.check_close()

        for first, second in (names, names[::-1]):
            previous = boot()
            program(previous.int_flash, first, calc_slot.START)
            h = boot()
            chip = h.int_flash
            chip.restore_cache(previous.int_flash)
            opening = bytes(chip.data), h.core.peek(calc_slot.XIP, 12288)

            def switch(panel):
                for _ in range(2):
                    program(chip, second, 0x40000 if first == "CALC" else 0x3f000)
                    self.assertNotEqual(h.core.peek(calc_slot.XIP, 12288), opening[1])
                    panel.set_key("2", True)
                    panel.reset()
                    self.assertIs(panel.h, h)
                    self.assertFalse(h.keypad.pressed or chip.writes)
                    self.assertEqual((bytes(chip.data), h.core.peek(calc_slot.XIP, 12288)), opening)
                    chip.check_close()

            with patch.object(viewer, "artwork"), patch.object(viewer.viewer_gtk, "show", switch), \
                    patch.object(calc, "apps", return_value={first: (calc.RELEASES[0], 0x101000)}):
                calc._play(h, "Test", first)
