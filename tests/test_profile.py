"""Synthetic profile tests. No radio images are involved."""
from hashlib import sha256
import sys
from types import ModuleType
import unittest
from unittest.mock import patch

from pi32v2_emu import Plain
from pi32v2_emu.encoding import enc
from pi32v2_emu.viewer import Frame
from uv5rmini_emu import board, demo_spi, keypad, layouts, radio, verify_dependency, viewer


class Profile(unittest.TestCase):
    def loader(self, **options):
        class Identity(Plain):
            def apply(self, data):
                return data

        h = board.models.Harness()
        h.map_ram(board.RAM, board.RAM_SIZE, alias=(board.IRAM,))
        flash = board.erased(board.INT_FLASH_SIZE)
        p33, gpio, nor, spi, uart = board.loader_devices(
            h, flash, efuse=bytes(32), reset=lambda value: None,
            guard=lambda *args: None, transform=Identity(), **options)
        self.assertEqual((p33.base, gpio.base, spi.base, uart.base),
                         (board.P33, board.GPIO, board.SPI0, board.UART0 + 0x100))
        self.assertIs(nor.data, flash)
        self.assertEqual(spi.slaves, [nor])
        self.assertIs(h.on_fault, board.rom_fault)
        self.assertTrue(h.idle_skip)
        return h, uart

    def test_loader_devices(self):
        h, uart = self.loader()
        self.assertTrue(uart.latch_count_on_rdc)
        with self.assertRaises(ValueError):
            self.loader(latch_count_on_rdc=1)

    def test_loader_receive_policy(self):
        for latch in (True, False):
            with self.subTest(latch=latch):
                h, uart = self.loader(latch_count_on_rdc=latch)
                h.poke(board.RAM, enc("idle"))
                h.core.pc = board.RAM
                for off, value in ((0, 1), (8, 1249), (0x1c, board.RAM + 128), (0x24, 4)):
                    uart.write(off, 4, value)
                uart.receive(b"abcd", 9600)
                pending = h.snapshot()
                other, _ = self.loader(latch_count_on_rdc=not latch)
                other.poke(board.RAM, enc("idle"))
                other.core.pc = board.RAM
                with self.assertRaisesRegex(ValueError, "incompatible machine state"):
                    other.restore(pending)
                for _ in range(2):
                    h.restore(pending)
                    h.run(8, until=200001)
                    self.assertEqual(h.peek(board.RAM + 128, 4), b"abcd")
                    uart.write(0, 4, 0x81)
                    self.assertEqual((uart.wp, uart.read(0x28, 4)), (0, 4))
                    uart.write(0, 4, 0x1001)
                    uart.write(0, 4, 0x81)
                    self.assertEqual((uart.read(0, 4), uart.read(0x28, 4)), (1, 0 if latch else 4))

    def test_panel(self):
        self.assertEqual(sha256(viewer.ART.read_bytes()).hexdigest(), viewer.ART_SHA256)
        skin = viewer.panel(Frame(1024, 1536, bytes(1024*1536*3)))
        self.assertEqual(set(dict(skin.buttons)), set(keypad.KEYS))
        self.assertEqual(len(skin.buttons), 20)
        self.assertNotIn("PTT", keypad.KEYS)
        with self.assertRaises(ValueError):
            viewer.panel(Frame(1, 1, bytes(3)))

    def test_unknown(self):
        for build in radio.BUILDS:
            data = bytes(build.version_at) + build.version
            with self.assertRaises(ValueError):
                radio.boot(data)
            h = board.boot_harness(data)
            r = radio.Radio(h, build, layouts.synthetic(), data)
            self.assertNotIn(build.check_hang, h.breakpoints)
            self.assertEqual(r.check_skips, 0)

    def test_handoff_scope(self):
        data = enc("idle")
        one, two = radio.BUILDS[:2]
        with patch.dict(radio.STOCK, {sha256(data).hexdigest(): one.name}):
            for build, layout, allowed in ((one, layouts.synthetic(), True), (one, layouts.synthetic(True), False),
                                           (two, layouts.synthetic(), False)):
                h = board.boot_harness(data)
                r = radio.Radio(h, build, layout, data)
                self.assertEqual(build.check_hang in h.breakpoints, allowed)
                if allowed:
                    self.assertTrue(h.breakpoints[build.check_hang](h))
                    self.assertEqual((h.pc, r.check_skips), (build.check_pass, 1))
                    self.assertEqual(h.core.peek(board.APP, len(data)), data)

    def test_demo(self):
        image = demo_spi.build()
        self.assertEqual(len(image), 2 << 20)
        self.assertEqual(image[0xF250:0xF254], b"DEMO")
        self.assertNotEqual(layouts.synthetic().digest, layouts.synthetic(True).digest)
        self.assertEqual(board.delay_loops(b"xx" + board.DELAY_LOOP), [board.APP + 2])

    def test_modeled_safety(self):
        def rf_write(gpio, value):
            gpio.write(128, 4, 2)
            for bit in f"{0x30:08b}{value:016b}":
                gpio.write(128, 4, int(bit))
                gpio.write(0, 4, 8)
                gpio.write(0, 4, 8 | (1 << 10))
            gpio.write(128, 4, 2)

        def program(chip, address):
            for packet in (bytes([6]), bytes([2]) + address.to_bytes(3, "big") + b"X"):
                chip.cs(0)
                for byte in packet:
                    chip.xfer(byte)
                chip.cs(1)
            self.assertEqual(chip.data[address], ord("X"))
            self.assertEqual(chip.writes[-1], (2, address, address + 1))

        for scenario in ("tx", "external", "internal", "healthy"):
            with self.subTest(scenario=scenario):
                app = enc("nop") + enc("idle")
                layout = layouts.synthetic()
                h = board.boot_harness(app, int_flash=layout.image)
                layouts.attach(h, layout, app)
                session = viewer.MiniRadio(radio.Radio(h, layout=layout, app=app), None)
                session.set_key("UP", True)
                rf_write(h.gpio, 0xC1FE if scenario == "tx" else 2)
                self.assertEqual(h.rf.tx_writes, int(scenario == "tx"))
                self.assertEqual(len(h.rf.writes), 1)
                program(h.ext_flash, 0xF000 if scenario == "external" else 0xEFFF)
                program(h.int_flash, layout.vm[0] - 1 if scenario == "internal" else layout.vm[0])
                if scenario == "healthy":
                    self.assertEqual(session.advance(1, 1).steps, 1)
                    self.assertEqual(h.pc, board.APP + 2)
                    session.reset()
                    self.assertEqual(h.pc, board.APP)
                    session.close()
                else:
                    with self.assertRaises(radio.UnsafeAction):
                        session.advance(1, 1)
                    self.assertEqual(h.pc, board.APP)
                    with self.assertRaises(radio.UnsafeAction):
                        session.reset()
                self.assertFalse(h.keypad.pressed)

    def test_viewer_and_safety(self):
        for violation in ("tx", "external", "internal"):
            data = enc("idle")
            layout = layouts.synthetic()
            h = board.boot_harness(data, int_flash=layout.image)
            layouts.attach(h, layout, data)
            session = viewer.MiniRadio(radio.Radio(h, layout=layout, app=data), None)
            for key in keypad.KEYS:
                session.set_key(key, True)
                self.assertEqual(h.keypad.pressed, {key})
                session.set_key(key, False)
            session.reset()
            session.set_key("MENU", True)
            if violation == "tx":
                h.rf.tx_writes += 1
            elif violation == "external":
                h.ext_flash.writes.append((2, 0xF000, 0xF001))
            else:
                h.int_flash.writes.append((2, 0, 1))
            with self.assertRaises(radio.UnsafeAction):
                session.advance(1, 1)
            self.assertFalse(h.keypad.pressed)
            h.rf.tx_writes = 0
            h.ext_flash.writes.clear()
            h.int_flash.writes.clear()
            with self.assertRaises(radio.UnsafeAction):
                session.reset()

    def test_origins(self):
        with patch.dict(sys.modules, {"pi32v2_emu.viewer": ModuleType("elsewhere")}):
            with self.assertRaises(ImportError):
                verify_dependency()
        with self.assertRaises(ImportError):
            verify_dependency((self.test_origins, "viewer"))
