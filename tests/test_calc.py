"""Synthetic shelf, identity and updater wire checks. No real modules."""
from hashlib import sha256
from struct import pack_into
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from zlib import crc32

from uv5rmini_emu import board, calc
from test_open import write


class Calc(TestCase):
    def test_identity(self):
        module = bytearray(calc.SIZE)
        pack_into("<4sHHII", module, 0, b"MOD1", 1, 210, 0x1E42040, calc.SIZE)
        pack_into("<B3xH2xH", module, 32, 30, 3, 256)
        with self.assertRaisesRegex(ValueError, "unknown"):
            calc.validate(module)
        with patch.object(calc, "DIGEST", sha256(module).hexdigest()), patch.object(calc, "CRC", crc32(module)):
            calc.validate(module)
            for offset in (0, 4, 6, 8, 12, 32, 36, 40, -1):
                bad = module.copy()
                bad[offset] ^= 1
                with self.assertRaises(ValueError):
                    calc.validate(bad)
            with self.assertRaises(ValueError):
                calc.validate(module[:-1])
            with self.assertRaises(ValueError):
                calc.validate(module + b"x")

    def test_scope(self):
        for options in ({}, {"raw": True, "uart1_rx": True}, {"open_mini": True}):
            with self.assertRaises(ValueError):
                board.boot_harness(b"", calc_install=True, **options)
        with self.assertRaises(ValueError):
            board.boot_harness(b"", calc_install=True, open_mini=True, uart1_rx=True)
        normal = board.OpenSettings()
        write(normal, 0x100000, bytes(16))
        self.assertTrue(normal.denied)
        self.assertFalse(normal.writes)

    def test_first_allocation(self):
        chip = board.CalcShelf()
        write(chip, 0x100000, bytes(16))
        for addr in range(0x101000, 0x105000, 4096):
            chip.data[addr] = 0
            write(chip, addr, b"", 0x20)
            self.assertEqual(chip.data[addr], 255)
        for addr in range(0x101100, 0x102100, 256):
            write(chip, addr, bytes(256))
        write(chip, 0x102100, bytes(96))
        write(chip, 0x101000, bytes(44))
        self.assertFalse(chip.denied)
        self.assertEqual(len(chip.writes), 23)
        self.assertEqual(chip.data[0x101100:0x102160], bytes(calc.SIZE))

    def test_denied_before_mutation(self):
        for op, addr, size in (
            (2, 0x100000, 17), (2, 0x101100, 257), (2, 0x101101, 256),
            (2, 0x102100, 97), (2, 0x103000, 256), (2, 0x301100, 256),
            (0x20, 0x101001, 0), (0x20, 0x101000, 1), (0x20, 0x100000, 0),
            (0x20, 0x105000, 0), (0x20, 0x301000, 0), (0x20, 0x8000, 0),
            (0x81, 0x101000, 0), (0x52, 0x101000, 0), (0xd8, 0x101000, 0),
            (0x60, 0, 0), (0xc7, 0, 0),
        ):
            with self.subTest(op=op, addr=addr, size=size):
                chip = board.CalcShelf()
                chip.data[0x101000] = 0
                before = bytes(chip.data)
                write(chip, addr, bytes(size), op)
                self.assertTrue(chip.denied)
                self.assertFalse(chip.writes)
                self.assertEqual(chip.data, before)

    def test_wire(self):
        def receive(packet, baud):
            self.assertEqual((packet, baud), (b"!up state\r\n", 115200))
        uart = SimpleNamespace(tx=bytearray(), receive=receive, MAX_TX=4096, lost=0)
        h = SimpleNamespace(uarts=[None, uart])
        for reply in (b"", b"@ok", b"@err\r\n", b"@ok\r\n@ok\r\n", b"@err\r\n@ok\r\n"):
            with patch.object(calc, "_run", side_effect=lambda *_: uart.tx.extend(reply)), self.assertRaises(RuntimeError):
                calc._send(h, b"state")
        parts = iter((b"@up go\r\n@o", b"k\r\n"))
        with patch.object(calc, "_run", side_effect=lambda *_: uart.tx.extend(next(parts))):
            self.assertEqual(calc._send(h, b"state"), [b"@up go"])

    def test_inventory(self):
        lines = [b"@sys kind=01 layout=03 api=000100D2 sum=0", b"@shelf run=01E42000 len=004000 free=FB of=FF max=40"]
        for entries in ([], [calc.ENTRY, calc.ENTRY], [calc.ENTRY.replace(b"B88C36D2", b"00000000")]):
            with patch.object(calc, "_send", return_value=lines + entries), self.assertRaises(RuntimeError):
                calc._inventory(None, True)
        with patch.object(calc, "_send", return_value=lines + [calc.ENTRY]):
            calc._inventory(None, True)
