"""Synthetic shelf, identity and updater wire checks. No real modules."""
from hashlib import sha256
from struct import pack_into
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from zlib import crc32

from uv5rmini_emu import board, calc
from test_open import write


def fixture(case, index=0, second=False):
    """An independently assembled test record, with synthetic module bytes."""
    releases = list(calc.RELEASES)
    old = releases[index]
    module = bytearray(old.size)
    pack_into("<4sHHII", module, 0, b"MOD1", 1, 210, 0x1E42040, old.size)
    pack_into("<B3xH2xH", module, 32, old.ident, 3, old.version)
    release = calc.Release(old.version, old.size, crc32(module), sha256(module).hexdigest(), old.name, old.ident)
    releases[index] = release
    case.enterContext(patch.object(calc, "RELEASES", tuple(releases)))
    image = bytearray(calc.EMPTY)
    image[:16] = bytes(16)
    case.enterContext(patch.object(calc, "MARKER", sha256(image[:4096]).hexdigest()))
    a = 0x5000 if second else 0x1000
    pack_into("<4sIIBBBBHHHH16s", image, a, b"XAP1", release.size, release.crc, old.ident, 12, old.sectors, 0,
              release.version, 3, 1, 210, old.name.encode())
    pack_into("<I", image, a + 40, crc32(image[a:a+40]))
    image[a+256:a+256+len(module)] = module
    return bytes(module), bytes(image)


class Calc(TestCase):
    def test_identity(self):
        for index in (0, 1, 2):
            module, image = fixture(self, index)
            self.assertEqual(calc.validate(module), calc.RELEASES[index])
            for offset in (0, 4, 6, 8, 12, 32, 36, 40, -1):
                bad = bytearray(module)
                bad[offset] ^= 1
                with self.assertRaises(ValueError):
                    calc.validate(bad)
            for bad in (module[:-1], module + b"x"):
                with self.assertRaises(ValueError):
                    calc.validate(bad)
            for offset in (0, 4096, 4104, 4112, 4136, 4300, 4352, 4352 + len(module), -1):
                bad = bytearray(image)
                bad[offset] ^= 1
                with self.assertRaises(ValueError):
                    calc.installed(bad)

    def test_replacement(self):
        old, first = fixture(self)
        new, second = fixture(self, 1, True)
        self.assertEqual(calc.installed(first), (calc.RELEASES[0], 0x101000))
        self.assertEqual(calc.installed(second), (calc.RELEASES[1], 0x105000))
        with self.assertRaises(ValueError):
            calc.installed(first[:0x5000] + second[0x5000:])
        flash = board.erased(board.EXT_FLASH_SIZE)
        flash[calc.SHELF_START:calc.SHELF_END] = second
        for module in (old, new, None):
            with self.assertRaisesRegex(ValueError, "newer"):
                calc.check(b"", module, external=flash, update=True)
        with self.assertRaisesRegex(ValueError, "installed"):
            calc.check(b"", new, external=flash)
        with self.assertRaisesRegex(ValueError, "removal"):
            calc.check(b"", None, remove=True)
        with self.assertRaisesRegex(ValueError, "removal"):
            calc.check(b"", None, remove=True, launch=True, external=flash)

    def test_erase_and_update_order(self):
        chip = board.CalcShelf()
        chip.prepare({"CALC": (calc.RELEASES[0], 0x105000)}, "CALC", None)
        for address in (0x107000, 0x108000, 0x105000):
            write(chip, address, b"", 0x20)
        self.assertTrue(chip.finished())
        write(chip, 0x105000, b"", 0x20)
        self.assertTrue(chip.denied)
        for address in (0x101000, 0x109000, 0x305000, 0x105001):
            chip = board.CalcShelf()
            chip.data[calc.SHELF_START] = 0
            chip.prepare({"CALC": (calc.RELEASES[0], 0x101000)}, "CALC", calc.RELEASES[1])
            write(chip, address, b"", 0x20)
            self.assertTrue(chip.denied)
            self.assertFalse(chip.writes)
        for address in (0x100000, 0x101001, 0x109000, 0x305000):
            with self.assertRaises(ValueError):
                board.CalcShelf().prepare({"CALC": (calc.RELEASES[0], address)}, "CALC", None)

    def test_two_apps(self):
        _, first = fixture(self)
        module, second = fixture(self, 2, True)
        pair = first[:0x5000] + second[0x5000:]
        entries = calc.records(pair)
        self.assertEqual(entries, {"CALC": (calc.RELEASES[0], 0x101000),
                                   "ANTENNA": (calc.RELEASES[2], 0x105000)})
        with self.assertRaisesRegex(ValueError, "matching"):
            calc.check(b"", module)
        for offset in (0x5000, 0x5010, 0x5100, 0x5600, 0xbfff):
            altered = bytearray(pair)
            altered[offset] ^= 1
            with self.assertRaises(ValueError):
                calc.records(altered)
        chip = board.CalcShelf()
        chip.prepare(entries, "CALC", calc.RELEASES[1])
        self.assertEqual(chip.destination, 0x108000)
        entries["ANTENNA"] = calc.RELEASES[2], 0x106000
        with self.assertRaisesRegex(ValueError, "no room"):
            chip.prepare(entries, "CALC", calc.RELEASES[1])
        chip.prepare(entries, "ANTENNA", None)
        write(chip, 0x108000, b"", 0x20)
        self.assertTrue(chip.denied)
        self.assertFalse(chip.writes)

    def test_antenna_removal(self):
        chip = board.CalcShelf()
        chip.prepare({"ANTENNA": (calc.RELEASES[2], 0x105000)}, "ANTENNA", None)
        for address in (0x106000, 0x107000, 0x105000):
            write(chip, address, b"", 0x20)
        self.assertTrue(chip.finished())

    def test_no_consent(self):
        h = SimpleNamespace(ext_flash=board.CalcShelf())
        with patch.object(board, "boot_harness", return_value=h), patch.object(calc, "_run"), \
                patch.object(calc, "_inventory"), patch.object(calc, "_press"), \
                patch.object(calc, "_send", side_effect=[[], [b"@up no"]]) as send:
            with self.assertRaisesRegex(RuntimeError, "approve"):
                calc._manage(b"", None, None, {"CALC": (calc.RELEASES[0], 0x101000)}, "CALC", None)
        self.assertEqual(send.call_count, 2)
        self.assertFalse(h.ext_flash.writes)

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
        chip.prepare({}, "CALC", calc.RELEASES[0])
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
        self.assertEqual(chip.data[0x101100:0x102160], bytes(calc.RELEASES[0].size))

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
                chip.prepare({}, "CALC", calc.RELEASES[0])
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
        for entries in ([], [calc.RELEASES[0].entry, calc.RELEASES[0].entry], [calc.RELEASES[0].entry.replace(b"B88C36D2", b"00000000")]):
            with patch.object(calc, "_send", return_value=lines + entries), self.assertRaises(RuntimeError):
                calc._inventory(None, [calc.RELEASES[0]])
        with patch.object(calc, "_send", return_value=lines + [calc.RELEASES[0].entry]):
            calc._inventory(None, [calc.RELEASES[0]])
        full = [lines[0], lines[1].replace(b"free=FB", b"free=00")]
        with patch.object(calc, "_send", return_value=full), self.assertRaises(RuntimeError):
            calc._inventory(None, [])
