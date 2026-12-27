"""Synthetic Open layout 4 checks. No firmware or device required."""
from unittest import TestCase

from pi32v2_emu.encoding import enc
from uv5rmini_emu import board, recovery
from test_buses import command, shift
from test_open import write


def identity(address, block):
    return block


def store(address, value):
    return (enc("li.u32", r=0, n=address) + enc("li.u32", r=1, n=value)
            + enc("st.w", b=0, d=1, n=0))


def spi(packet):
    return (store(board.GPIO, 8) + b"".join(store(board.SPI0 + 8, byte) for byte in packet)
            + store(board.GPIO, 8 | 1 << 13))


class Recovery(TestCase):
    def setUp(self):
        self.internal = board.erased(1 << 20)
        self.external = board.erased(2 << 20)

    def boot(self, variant="NRF", decode=identity):
        return recovery.RecoveryBoard(variant, self.internal, self.external, decode=decode)

    def test_inputs(self):
        with self.assertRaises(ValueError):
            self.boot("other")
        for decode in (None, lambda a, block: b"", lambda a, block: bytearray(block)):
            with self.assertRaises(ValueError):
                self.boot(decode=decode)
        for images in ((self.internal, b""), (b"x", self.external), (1 << 20, self.external)):
            with self.assertRaises(ValueError):
                recovery.RecoveryBoard("NRF", *images, decode=identity)

    def test_reset_and_uart(self):
        self.internal[0x4100:0x4102] = enc("idle")
        for variant in ("NRF", "NRFB"):
            b = self.boot(variant)
            for _ in range(2):
                h = b.h
                self.assertEqual((h.pc, h.now, h.core.get_reg(0), h.variant), (board.APP, 0, 0, variant))
                self.assertFalse(h.on_fault or h.breakpoints or h.keypad.pressed)
                self.assertNotIn("ff", h.native)
                for pin in (13, 3, 0x15, 0x21):
                    self.assertEqual(h.gpio.level(pin), 1)
                self.assertNotIn((board.CS_INT_FLASH, "internal"), h.gpio.roles)
                self.assertIs(h.device_at(board.TIMER0 + 0x200)[1], h.timer2)
                self.assertIs(h.device_at(board.TIMER0 + 0x300)[1], h.timer3)
                h.keypad.down("SK1")
                h.gpio.write(0x88, 4, 4)
                self.assertEqual(h.gpio.level(0x22), 0)
                self.assertEqual(h.peek(128, 4), bytes(4))
                uart = h.uarts[1]
                self.assertFalse(uart.tx or uart.incoming or uart.sent or uart.lost or uart.wp)
                for off, value in ((0, 0x41), (8, 1249), (0x1c, 128), (0x24, 8), (0x10, 50)):
                    uart.write(off, 4, value)
                uart.receive(b"test", 9600)
                h.run(8, until=200051)
                self.assertTrue(uart.read(0, 4) & uart.OTP)
                uart.write(0, 4, 0xC1)
                self.assertEqual((uart.read(0x28, 4), h.peek(128, 4)), (4, b"test"))
                uart.write(0x14, 4, 128)
                uart.write(0x18, 4, 4)
                self.assertEqual(uart.tx, b"test")
                uart.receive(b"again", 9600)
                b.reset()

    def test_xip_from_actual_bits_and_instruction_refetch(self):
        # A synthetic stored representation distinct from the executable view.
        def swap(address, block):
            return b"".join(block[i:i + 2][::-1] for i in range(0, len(block), 2))

        pc = board.FLASH + 0x6000
        self.internal[0x4000:0x4002] = b"BA"
        self.internal[0xA000:0xA002] = enc("nop")[::-1]
        original = bytes(self.internal)
        b = self.boot(decode=swap)
        h = b.h
        f = h.int_flash
        self.assertEqual(h.peek(board.FLASH, 2), b"AB")
        self.assertEqual(command(f, 3, 0, 0x40, 0, 0, 0)[-2:], b"BA")
        h.pc = pc
        self.assertEqual(h.run(1), (1, "steps"))
        write(f, 0xA000, b"", 0x20)
        self.assertEqual(h.peek(pc, 4096), b"\xff" * 4096)
        code = enc("add.ri.neg7", r=3, n=127)
        write(f, 0xA000, code[::-1])
        h.pc = pc
        self.assertEqual(h.run(1), (1, "steps"))
        self.assertEqual(h.core.get_reg(3), 0xffffffff)
        write(f, 0xA000, b"\xff\xff")
        self.assertEqual(h.peek(pc, 2), code)
        command(f, 6)
        f.cs(0)
        for byte in b"\x02\0\xa0\0\0":
            f.xfer(byte)
        b.reset()
        self.assertFalse(b.trace[-1].allowed or b.trace[-1].complete)
        self.assertEqual(b.h.peek(pc, 2), code)
        self.assertIs(b.h.int_flash.data, f.data)
        self.assertFalse(b.h.int_flash.wel or b.h.int_flash.selected)
        self.assertEqual(self.internal, original)
        with self.assertRaisesRegex(RuntimeError, "discarded"):
            f.cs(1)

    def test_decoder_failure_stops_further_commits(self):
        def decode(address, block):
            return block if len(block) == 4096 else b""

        b = self.boot(decode=decode)
        with self.assertRaisesRegex(ValueError, "decoder"):
            write(b.h.int_flash, 0xA000, b"A")
        with self.assertRaisesRegex(RuntimeError, "XIP refresh"):
            write(b.h.int_flash, 0xA000, b"B")
        b.reset()
        self.assertEqual(b.h.peek(board.FLASH + 0x6000, 1), b"A")

    def test_partial_xip_after_reset_failure_is_unrunnable(self):
        fail = False

        def decode(address, block):
            return b"" if fail and address == 0x5000 else block

        self.internal[0x4100:0x4102] = enc("nop")
        b = self.boot(decode=decode)
        fail = True
        with self.assertRaisesRegex(ValueError, "decoder"):
            b.reset()
        self.assertEqual(b.h.run(1), (0, "stopped"))
        self.assertEqual(b.reason, "XIP refresh failed")
        fail = False
        b.reset()
        self.assertEqual(b.h.run(1), (1, "steps"))

    def test_guest_cut_and_denial(self):
        for at, reason in ((0xA000, "power cut"), (0x4100, "denied")):
            image = spi(b"\x06") + spi(b"\x02" + at.to_bytes(3, "big") + b"A") + store(0, 1)
            self.internal[0x4100:0x4100 + len(image)] = image
            b = self.boot()
            b.cut_after = lambda e: e.address == at
            self.assertEqual(b.h.run(1000)[1], "fault")
            self.assertIn(reason, b.reason)
            self.assertEqual(b.h.peek(0, 4), bytes(4))
            self.assertEqual([(e.op, e.address, e.size, e.allowed) for e in b.trace],
                             [(6, None, 0, True), (2, at, 1, at == 0xA000)])
            self.assertEqual(b.internal[0x4100:0x4100 + len(image)], image)
            b.reset()
            self.assertFalse(b.reason or b.cut_after)
            self.assertEqual(b.h.peek(board.FLASH + 0x6000, 1), b"A" if at == 0xA000 else b"\xff")
            self.assertEqual((b.trace[-1].boot, b.trace[-1].cut), (1, at == 0xA000))
            command(b.h.int_flash, 6)
            self.assertEqual(b.trace[-1].boot, 2)

    def test_terminal_stops(self):
        program = spi(b"\x06") + spi(b"\x02\x00\xa0\x00X")
        erase = spi(b"\x06") + spi(b"\x20\x00\x40\x00")
        tx = store(board.GPIO + 128, 0)
        for bit in f"{0x30:08b}{0xC3FA:016b}":
            tx += store(board.GPIO + 128, int(bit)) + store(board.GPIO, 0x2008) + store(board.GPIO, 0x2408)

        def bad_page(address, data):
            return data if len(data) == 4096 else b""

        for name, code, decode in (("power cut", program, identity), ("denied", erase, identity),
                                   ("modeled TX", tx, identity), ("XIP refresh", program, bad_page)):
            with self.subTest(reason=name):
                image = code + store(0, 1)
                self.internal[0x4100:0x4100 + len(image)] = image
                b = self.boot(decode=decode)
                b.cut_after = lambda e: True
                h = b.h
                self.assertEqual(h.run(1000)[1], "fault")
                self.assertIn(name, b.reason)
                self.assertEqual(h.peek(0, 4), bytes(4))
                state = (h.pc, h.now, h.core.mmio_error, b.reason, list(b.trace))
                self.assertEqual(h.run(100), (0, "stopped"))
                self.assertEqual(h.run_until(h.pc, 100), (0, "stopped"))
                self.assertEqual(h.step(100), 0)
                batch = h.run_batches(100, trace=True)
                self.assertEqual((batch.steps, batch.reason, batch.trace), (0, "stop", []))
                for run in (h.core.step, lambda: h.core.run(100), lambda: h.core.run_raw_trace(100)):
                    with self.assertRaisesRegex(RuntimeError, name):
                        run()
                self.assertEqual((h.pc, h.now, h.core.mmio_error, b.reason, b.trace), state)
                self.assertEqual(h.peek(0, 4), bytes(4))
                b.reset()
                self.assertEqual(b.h.run(1), (1, "steps"))

    def test_retired_boot_cannot_execute(self):
        image = store(0, 1) + spi(b"\x06")
        self.internal[0x4100:0x4100 + len(image)] = image
        b = self.boot("NRFB")
        h = b.h
        b.reset()
        for run in (lambda: h.run(50), lambda: h.run_until(h.pc, 1), h.step,
                    lambda: h.run_batches(50), h.core.step, lambda: h.core.run(50),
                    lambda: h.core.run_raw_trace(50)):
            with self.assertRaisesRegex(RuntimeError, "discarded"):
                run()
        self.assertFalse(h.now or b.trace or b.reason or h.read32(0))
        self.assertEqual(b.h.run(3), (3, "steps"))
        self.assertEqual(b.h.read32(0), 1)

    def test_rejected_page_spans(self):
        for at, count, spans in (
            (0x55fff, 2, ((0x55fff, 0x56000), (0x55f00, 0x55f01))),
            (0xA0ff, 2, ((0xA0ff, 0xA100), (0xA000, 0xA001))),
            (0xA000, 257, ((0xA000, 0xA100),)),
            (0xA001, 512, ((0xA001, 0xA100), (0xA000, 0xA001))),
        ):
            with self.subTest(at=at, count=count):
                b = self.boot()
                with self.assertRaisesRegex(RuntimeError, "denied"):
                    write(b.h.int_flash, at, bytes(count))
                e = b.trace[-1]
                self.assertEqual((e.requested, e.size, e.allowed), (at, count, False))
                self.assertEqual(e.spans, spans)
                self.assertEqual(b.internal, self.internal)

    def test_allowed_edges_and_complete_trace(self):
        b = self.boot()
        f = b.h.int_flash
        for start, end in ((0xA000, 0x56000), (0x6D000, 0x6E000), (0x6E000, 0x6F000)):
            write(f, start, b"", 0x20)
            write(f, start, bytes(256))
            write(f, end - 1, b"a")
            self.assertEqual((b.internal[start], b.internal[end - 1]), (0, 97))
        for _ in range(1100):
            command(f, 5, 0)
        self.assertEqual(len(b.trace), 1118)
        self.assertTrue(all(e.allowed for e in b.trace))
        self.assertEqual(len([e for e in b.trace if e.op == 6]), len(f.writes))

    def test_denied_footprints(self):
        for chip, op, at, payload in (
            ("internal", 2, 0x9fff, b"X"), ("internal", 2, 0xA0ff, b"XY"),
            ("internal", 2, 0xA000, bytes(257)), ("internal", 2, 0x6E000, b""),
            ("internal", 2, 0x10A000, b"Z"), ("internal", 2, 0x56000, b"Y"),
            ("internal", 0x20, 0x4000, b""), ("internal", 0x20, 0xA001, b""),
            ("internal", 0x20, 0x6C000, b""), ("internal", 0x20, 0x6F000, b""),
            ("internal", 0x20, 0xFA000, b""), ("internal", 0x20, 0xA000, b"Z"),
            ("internal", 0xD8, 0xA000, b""), ("internal", 0x52, 0x55000, b""),
            ("internal", 0x81, 0xA000, b""), ("external", 2, 0xCA000, b"a"),
            ("external", 0x20, 0xCA000, b""), ("external", 0x20, 0xF000, b""),
            ("external", 2, 0xC9000, b"invalid"), ("external", 2, 0xC9010, b"X"),
        ):
            with self.subTest(chip=chip, op=op, at=at):
                b = self.boot()
                f = b.h.int_flash if chip == "internal" else b.h.ext_flash
                with self.assertRaisesRegex(RuntimeError, "denied"):
                    write(f, at, payload, op)
                self.assertFalse(f.writes or f.wel)
                e = b.trace[-1]
                self.assertEqual((e.op, e.chip, e.requested, e.allowed), (op, chip, at, False))
                if op == 0xD8:
                    self.assertEqual((e.address, e.size), (0, 65536))
                self.assertEqual((b.internal, b.external), (self.internal, self.external))

    def test_unsupported_or_incomplete(self):
        b = self.boot()
        for packet in (b"\x06x", b"\x60", b"\xc7", b"\x01", b"\x20\0", b"\x02\0\xa0\0X"):
            with self.assertRaisesRegex(RuntimeError, "denied"):
                command(b.h.int_flash, *packet)
            self.assertFalse(b.trace[-1].allowed)
            self.assertFalse(b.h.int_flash.writes)
            b.reset()

    def test_stage_ownership(self):
        for offset in (0xC9000, 0xC9FFF, 0xCA000, 0xFFFFF):
            self.external[offset] = 0
            with self.assertRaisesRegex(ValueError, "marker"):
                self.boot()
            self.external[offset] = 255
        b = self.boot()
        write(b.h.ext_flash, 0xC9000, b"", 0x20)
        write(b.h.ext_flash, 0xC9000, recovery.MARK)
        write(b.h.ext_flash, 0xCA000, bytes(256))
        b.cut_after = lambda e: e.address == 0xCA000 and e.op == 0x20
        with self.assertRaisesRegex(RuntimeError, "power cut"):
            write(b.h.ext_flash, 0xCA000, b"", 0x20)
        b.reset()
        self.assertEqual(b.external[0xCA000:0xCB000], b"\xff" * 4096)
        write(b.h.ext_flash, 0xFFFFF, b"Z")
        self.assertEqual(self.external, board.erased(board.EXT_FLASH_SIZE))
        for address, data, op in ((0x100000, b"a", 2), (0xFFFFF, b"ab", 2), (0xC9000, b"", 0x20)):
            with self.assertRaisesRegex(RuntimeError, "denied"):
                write(b.h.ext_flash, address, data, op)
            b.reset()
            self.assertEqual(b.external[0xFFFFF], 90)

    def test_tx(self):
        b = self.boot()
        with self.assertRaisesRegex(RuntimeError, "TX"):
            shift(b.h.gpio, f"{0x30:08b}{0xC1FE:016b}")
        self.assertEqual(b.h.rf.tx_writes, 1)
        self.assertIn("TX", b.reason)
