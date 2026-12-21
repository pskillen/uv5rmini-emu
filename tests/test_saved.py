"""Local radio state with synthetic guest identities and no real images."""
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from pi32v2_emu.encoding import enc
from uv5rmini_emu import board, radio, saved, viewer


class Saved(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root)}))
        self.app = enc("goto.s", n=0x7ff)
        self.other = self.app * 2
        pins = {sha256(data).hexdigest(): "test" for data in (self.app, self.other)}
        self.enterContext(patch.dict(board.OPEN_BUILDS, pins))
        self.enterContext(patch.dict(radio.STOCK, {sha256(self.app).hexdigest(): radio.BUILDS[0].name}))

    def opened(self, name="home", **options):
        return saved.open_radio(name, "open", self.app, **options)

    def change(self, value):
        with self.opened() as store:
            internal, external = store.flash
            data = bytearray(external)
            data[0xa800] = value
            store.commit(internal, data)

    def test_cold_reopen(self):
        self.change(1)
        with self.opened() as store:
            self.assertEqual(store.flash[1][0xa800], 1)
            with self.assertRaisesRegex(ValueError, "in use"):
                with self.opened():
                    self.fail()
            with self.opened("other") as other:
                self.assertEqual(other.flash[1][0xa800], 255)
        for mode, app in (("stock", self.app), ("open", self.other), ("experimental", self.app)):
            with self.assertRaises(ValueError):
                with saved.open_radio("home", mode, app):
                    self.fail()

    def test_restore_and_factory(self):
        self.change(1)
        self.change(2)
        with self.opened(restore=True) as old:
            self.assertEqual(old.flash[1][0xa800], 1)
            old.commit(*old.flash)
        with self.opened() as store:
            self.assertEqual(store.flash[1][0xa800], 1)
        with self.opened(factory=True) as store:
            self.assertEqual(store.flash[1][0xa800], 255)
            store.commit(*store.flash)
        with self.opened() as store:
            self.assertEqual(store.flash[1][0xa800], 255)
        with self.opened(restore=True) as old:
            self.assertEqual(old.flash[1][0xa800], 1)

    def test_integrity(self):
        self.change(1)
        self.change(2)
        path = next(self.root.rglob("current"))
        data = path.read_bytes()
        for bad in (b"", data[:-1], data + b"x", data[:-1]+bytes([data[-1]^1])):
            path.write_bytes(bad)
            with self.assertRaises(ValueError):
                with self.opened():
                    self.fail()
        with self.opened(restore=True) as old:
            self.assertEqual(old.flash[1][0xa800], 1)
            old.commit(*old.flash)
        with self.opened() as store:
            self.assertEqual(store.flash[1][0xa800], 1)

    def test_interrupt(self):
        self.change(1)
        real = os.replace
        def interrupt(src, dest, **kwargs):
            if dest == "current":
                raise OSError("interrupted")
            real(src, dest, **kwargs)
        with patch.object(os, "replace", interrupt), self.assertRaises(OSError):
            self.change(2)
        with self.opened() as store:
            self.assertEqual(store.flash[1][0xa800], 1)

    def test_no_escape(self):
        for name in ("../away", "/tmp/x", ".", "..", "", "x/y", "a"*65):
            with self.assertRaises(ValueError):
                with self.opened(name):
                    self.fail()
        self.change(1)
        path = next(self.root.rglob("current"))
        target = self.root / "target"
        target.write_bytes(b"unchanged")
        path.unlink()
        path.symlink_to(target)
        with self.assertRaises(OSError):
            self.change(2)
        (path.parent.parent / "other").symlink_to(self.root)
        with self.assertRaises(OSError):
            with self.opened("other"):
                self.fail()
        self.assertEqual(target.read_bytes(), b"unchanged")

    def test_protected(self):
        for mode in ("open", "stock"):
            with saved.open_radio(mode, mode, self.app) as store:
                for chip, offset in ((0, 0), (1, 0xf000)):
                    flash = list(map(bytearray, store.flash))
                    flash[chip][offset] ^= 1
                    with self.assertRaises(ValueError):
                        store.commit(*flash)

    def test_panel(self):
        self.change(12)
        def play(s):
            self.assertEqual(s.h.ext_flash.data[0xa800], 12)
            s.h.ext_flash.data[0xa800] = 13
            s.reset()
            self.assertEqual(s.h.ext_flash.data[0xa800], 12)
            s.h.ext_flash.data[0xa800] = 14
        args = ["viewer", "--open", "firmware.bin", "--radio", "home"]
        with patch("sys.argv", args), patch.object(viewer.open_import, "read", return_value=self.app), \
                patch.object(viewer, "artwork"), patch.object(viewer.viewer_gtk, "show", play):
            viewer.main()
        with self.opened() as store:
            self.assertEqual(store.flash[1][0xa800], 14)

    def test_failed_session_preserves_save(self):
        self.change(1)
        def fail(s):
            s.h.ext_flash.data[0xa800] = 99
            s.h.rf.tx_writes += 1
            s.advance(1, 1)
            s.reset()
        args = ["viewer", "--open", "firmware.bin", "--radio", "home"]
        with patch("sys.argv", args), patch.object(viewer.open_import, "read", return_value=self.app), \
                patch.object(viewer, "artwork"), patch.object(viewer.viewer_gtk, "show", fail), \
                self.assertRaisesRegex(SystemExit, "previous save retained"):
            viewer.main()
        with self.opened() as store:
            self.assertEqual(store.flash[1][0xa800], 1)

    def test_cross_radio_and_schema(self):
        self.change(1)
        with self.opened("other") as store:
            store.commit(*store.flash)
        names = {p.parent.name: p for p in self.root.rglob("current")}
        data = names["home"].read_bytes()
        names["other"].write_bytes(data)
        with self.assertRaisesRegex(ValueError, "mismatch"):
            with self.opened("other"):
                self.fail()
        with patch.object(saved, "SCHEMA", b"MINI-NOR-2\0"), self.assertRaisesRegex(ValueError, "mismatch"):
            with self.opened():
                self.fail()
