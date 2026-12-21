"""Synthetic profile tests. No radio images are involved."""
from hashlib import sha256
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import patch

from pi32v2_emu.encoding import enc
from pi32v2_emu.viewer import Frame
from uv5rmini_emu import board, demo_spi, keypad, layouts, radio, verify_dependency, viewer


class Profile(unittest.TestCase):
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
