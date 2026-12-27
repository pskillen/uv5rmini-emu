"""Synthetic guests and clock boundaries on both Mini machines."""
from unittest import TestCase

from pi32v2_emu.encoding import enc
from uv5rmini_emu import Mini, board, recovery
from uv5rmini_emu.spi_clock import enable_spi1
from test_recovery import identity, store

HZ = 48_000_000
BASE = 0x400000


def timed(h, **kwargs):
    return enable_spi1(h, ticks_hz=HZ, source_hz=HZ, **kwargs)


def blank():
    return Mini(enc("idle"), base=BASE)


def panel_guest(wait=True, change_dc=False):
    # Load CON and loop back three halfwords if bit 15 is clear.
    poll = enc("ld.w", b=2, d=1, n=0) + enc("beq.and.ri", r=1, n=15, m=509)
    code = enc("li.u32", r=2, n=board.SPI1)
    code += store(board.GPIO + 64, 0) + store(board.SPI1 + 4, 3)
    for cmd, params in ((0x2A, (0, 32, 0, 159)), (0x2B, (0, 0, 0, 127)), (0x2C, ())):
        code += store(board.SPI1 + 8, cmd)
        if not change_dc or cmd != 0x2C:
            code += poll
        for data in (2, 0) if params else (2,):
            for offset, value in ((8, 1), (12, 0), (8, 17), (12, 0x99), (8, 17), (12, data), (8, 17), (8, 0)):
                code += store(board.P33 + offset, value)
            if data:
                for byte in params:
                    code += store(board.SPI1 + 8, byte) + poll
    code += store(board.SPI1, 1 << 14)
    code += store(board.SPI1 + 12, 0) + store(board.SPI1 + 16, 4)
    if wait:
        code += poll
    return code + store(board.GPIO + 64, 32) + enc("idle")


class SpiClock(TestCase):
    def test_guest(self):
        for native in ((), ("p33", "tick", "ipmask", "mmu")):
            for clock, wait, change_dc, error in (
                    (False, False, False, ""), (True, False, False, "chip select"),
                    (True, True, True, "LCD D/C"), (True, True, False, "")):
                with self.subTest(native=native, clock=clock, wait=wait, change_dc=change_dc):
                    h = Mini(panel_guest(wait, change_dc), base=BASE, native=native)
                    spi = timed(h) if clock else h.spi1
                    h.dma_write(0, b"\x12\x34\xab\xcd")
                    result = h.run_batches(1000)
                    if change_dc:
                        self.assertEqual(result.reason, "budget")  # awaiting suppressed DONE
                    else:
                        self.assertEqual(result.reason, "idle")
                    self.assertTrue(spi.error.startswith(error) if error else not spi.error)
                    self.assertEqual(h.lcd.frame[:2], [0, 0] if error else [0x1234, 0xabcd])
                    self.assertEqual(spi.bytes, 10 if change_dc else 11 if error else 15)
                    if clock and not error:
                        self.assertEqual((spi.completed, spi.wire_ticks), (12, 480))
                        self.assertGreaterEqual(result.now, spi.wire_ticks)

    def test_byte_dma_and_clear(self):
        h = blank()
        spi = h.spi1
        spi.write(8, 4, 0)  # synchronous prefix, DONE still set
        h.gpio.write(64, 4, 0)
        timed(h)
        spi.write(4, 4, 3)
        spi.write(8, 4, 0x2C)
        self.assertEqual((spi.deadline, spi.started, spi.completed), (32, 1, 0))
        self.assertFalse(spi.read(0, 4) & spi.DONE)
        spi.write(0, 4, spi.CLR)
        h.run(10, until=31)
        self.assertFalse(h.lcd.commands)
        h.run(10, until=32)
        self.assertEqual(h.lcd.commands, {0x2C: 1})
        self.assertTrue(spi.read(0, 4) & spi.DONE)
        spi.write(0, 4, 0)
        self.assertTrue(spi.con & spi.DONE)
        spi.write(0, 4, spi.CLR | spi.DONE)
        self.assertFalse(spi.con & (spi.CLR | spi.DONE))
        spi.dc(2)
        h.dma_write(0, b"\x07\xe0" * 16384)
        for address, count in ((0, 8192), (8192, 24576)):
            spi.write(12, 4, address)
            spi.write(16, 4, count)
            self.assertTrue(spi.busy)
            self.assertFalse(spi.con & spi.DONE)
            self.assertEqual(spi.deadline, h.now + 32 * count)
            h.run(2, until=spi.deadline - 1)
            self.assertEqual(h.lcd.pixels, address // 2)
            h.run(2, until=spi.deadline)
            self.assertEqual(h.lcd.pixels, (address + count) // 2)
        self.assertEqual(h.lcd.frame, [0x07E0] * 16384)
        self.assertEqual((spi.bytes, spi.timed_bytes, spi.dma_bytes), (32770, 32769, 32768))
        self.assertEqual((spi.started, spi.completed, spi.wire_ticks), (3, 3, 32769 * 32))

    def test_flash_read_and_rounding(self):
        h = blank()
        spi = enable_spi1(h, ticks_hz=5, source_hz=3)
        h.gpio.write(0, 4, 0)
        spi.write(8, 4, 0x9F)
        self.assertEqual(spi.deadline, 14)
        h.run(10, until=14)
        spi.write(0, 4, spi.RX)
        spi.write(16, 4, 3)
        self.assertEqual(spi.deadline, 54)
        h.run(2, until=53)
        self.assertEqual(h.dma_read(0, 3), bytes(3))
        h.run(2, until=54)
        self.assertEqual(h.dma_read(0, 3), h.ext_flash.jedec.to_bytes(3, "big"))
        h.gpio.write(0, 4, 8)
        self.assertFalse(spi.error)

    def test_conflicts_are_sticky(self):
        for action, error in (
                (lambda h: h.spi1.write(8, 4, 7), "conflicting"),
                (lambda h: h.spi1.write(16, 4, 1), "conflicting"),
                (lambda h: h.spi1.write(4, 4, 3), "conflicting"),
                (lambda h: h.spi1.write(0, 4, 4096), "conflicting"),
                (lambda h: h.gpio.write(0, 4, 0), "chip select"),
                (lambda h: h.dma_write(0, b"X"), "SPI1 DMA buffer")):
            h = blank()
            spi = timed(h)
            h.gpio.write(64, 4, 0)
            spi.write(16, 4, 2)
            action(h)
            h.run(5, until=50)
            self.assertTrue(spi.error.startswith(error), spi.error)
            spi.write(8, 4, 1)
            self.assertFalse(spi.busy or spi.deadline or spi.con & spi.DONE or spi.bytes or h.lcd.commands)
            self.assertEqual((spi.started, spi.completed), (1, 0))

    def test_limits(self):
        h = blank()
        for value in (0, -1, 1.5, True, 2**64):
            self.assertRaises(ValueError, enable_spi1, h, ticks_hz=value, source_hz=HZ)
            self.assertRaises(ValueError, enable_spi1, h, ticks_hz=HZ, source_hz=value)
            self.assertRaises(ValueError, timed, h, stall_at=value)
        spi = enable_spi1(h, ticks_hz=2**63, source_hz=1)
        self.assertRaises(ValueError, timed, h)
        self.assertRaisesRegex(ValueError, "deadline", spi.write, 8, 4, 1)
        self.assertEqual(spi.started, 0)
        spi = timed(blank())
        spi.write(16, 4, 0)
        self.assertTrue(spi.con & spi.DONE)
        self.assertRaisesRegex(ValueError, "1 MiB", spi.write, 16, 4, 2**20 + 1)
        spi.write(12, 4, board.RAM_SIZE - 1)
        self.assertRaises(ValueError, spi.write, 16, 4, 2)
        self.assertFalse(spi.busy or spi.started or spi.bytes)

    def test_snapshots_and_stall(self):
        h = blank()
        spi = timed(h, stall_at=2)
        spi.write(16, 4, 7)
        h.run(5, until=12)
        snap = h.export_state()
        other = blank()
        timed(other)
        self.assertRaises(ValueError, other.import_state, snap)
        for _ in range(2):
            h.import_state(snap)
            self.assertEqual((h.now, spi.deadline, spi.started), (12, 56, 1))
            h.run(5, until=56)
            spi.write(8, 4, 1)
            h.run(5, until=1000)
            self.assertTrue(spi.busy)
            self.assertFalse(spi.deadline or spi.error or spi.con & spi.DONE)
            self.assertEqual((spi.started, spi.completed, spi.bytes), (2, 1, 7))

    def test_recovery(self):
        for native in ((), ("p33", "tick", "ipmask", "mmu")):
            program = panel_guest()
            internal = board.erased(board.INT_FLASH_SIZE)
            internal[0x4100:0x4100 + len(program)] = program
            b = recovery.RecoveryBoard("NRF", internal, board.erased(board.EXT_FLASH_SIZE),
                                       decode=identity, native=native)
            h = b.h
            spi = timed(h)
            h.dma_write(0, b"\x12\x34\xab\xcd")
            self.assertEqual(h.run(1000)[1], "idle")
            self.assertEqual(h.lcd.frame[:2], [0x1234, 0xabcd])
            self.assertEqual((spi.completed, spi.wire_ticks), (12, 480))
            spi.write(16, 4, 4)
            self.assertTrue(spi.busy)
            b.reset()
            fresh = b.h.spi1
            self.assertFalse(fresh.clock or fresh.bytes or fresh.busy or fresh.started or fresh.con)
            self.assertEqual(b.h.lcd.frame[:2], [0, 0])
            self.assertFalse(b.trace)
