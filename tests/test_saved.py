"""Local radio state with synthetic guest identities and no real images."""
from hashlib import sha256
import os
import stat
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from pi32v2_emu.encoding import enc
from uv5rmini_emu import board, calc, radio, saved, viewer
from test_calc import fixture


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

    def assert_pair(self, current, previous):
        for restore, expected in ((False, current), (True, previous)):
            with self.opened(restore=restore) as store:
                self.assertEqual(store.flash[1][0xa800], expected)

    def test_restore_and_factory(self):
        self.change(1)
        self.change(2)
        with self.opened(restore=True) as old:
            self.assertEqual(old.flash[1][0xa800], 1)
            old.commit(*old.flash)
        with self.opened() as store:
            self.assertEqual(store.flash[1][0xa800], 1)
        self.assert_pair(1, 2)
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

    def test_recover_missing_or_corrupt_current(self):
        self.change(1)
        self.change(2)
        path = next(self.root.rglob("current"))
        pair = path.read_bytes()
        half = len(pair) // 2
        for bad in (pair[:half], pair[:-1] + bytes([pair[-1] ^ 1])):
            path.write_bytes(bad)
            with self.opened(restore=True) as old:
                self.assertEqual(old.flash[1][0xa800], 1)
                old.commit(*old.flash)
            self.assert_pair(1, 1)
        path.write_bytes(bytes([pair[0] ^ 1]) + pair[1:])
        with self.opened() as store:
            self.assertEqual(store.flash[1][0xa800], 2)
        with self.assertRaises(ValueError):
            with self.opened(restore=True):
                self.fail()

    def test_interrupt(self):
        self.change(1)
        self.change(2)
        path = next(self.root.rglob("current"))
        original = path.read_bytes()
        real_open, real_sync, real_replace = os.open, os.fsync, os.replace
        def create(name, flags, *args, **kwargs):
            if flags & os.O_CREAT and stage == "create":
                raise OSError("interrupted")
            return real_open(name, flags, *args, **kwargs)
        real_fdopen = os.fdopen
        def wrap(fd, mode):
            stream = real_fdopen(fd, mode)
            if mode == "wb" and stage == "write":
                write = stream.write
                def partial(data):
                    write(data[:len(data) // 2])
                    raise OSError("interrupted")
                stream.write = partial
            return stream
        def sync(fd):
            directory = stat.S_ISDIR(os.fstat(fd).st_mode)
            if stage == ("directory sync" if directory else "file sync"):
                raise OSError("interrupted")
            real_sync(fd)
        def replace(src, dest, **kwargs):
            if dest == "current" and stage == "replace":
                raise OSError("interrupted")
            real_replace(src, dest, **kwargs)
        for stage in ("create", "write", "file sync", "replace", "directory sync"):
            with self.subTest(stage=stage):
                with patch.object(os, "open", create), patch.object(os, "fdopen", wrap), \
                        patch.object(os, "fsync", sync), patch.object(os, "replace", replace), \
                        self.assertRaisesRegex(OSError, "interrupted"):
                    self.change(3)
                if stage == "directory sync":
                    self.assert_pair(3, 2)
                else:
                    self.assertEqual(path.read_bytes(), original)
                    self.assert_pair(2, 1)
                self.assertFalse(list(path.parent.glob(".saving-*")))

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
        with patch.object(saved, "OPEN_SCHEMA", b"MINI-NOR-5\0"), self.assertRaisesRegex(ValueError, "mismatch"):
            with self.opened():
                self.fail()

    def legacy(self):
        # Original C1 wire format, independent of the new encoder.
        self.change(1)
        path = next(self.root.rglob("current"))
        def record(value):
            identity = sha256(f"home/open/{sha256(self.app).hexdigest()}".encode()).digest()
            body = b"MINI-NOR-1\0" + identity + bytes([value]) * 7974
            return body + sha256(body).digest()
        path.write_bytes(record(1) + record(2))
        return path

    def test_legacy_rotation(self):
        path = self.legacy()
        before = path.read_bytes()
        self.assert_pair(2, 1)
        with self.opened() as store:
            self.assertEqual(store.flash[1][calc.SHELF_START:calc.SHELF_END], calc.EMPTY)
            store.commit(*store.flash)
        self.assertEqual(path.read_bytes(), before)
        with patch.object(os, "replace", side_effect=OSError("interrupted")), self.assertRaises(OSError):
            self.change(3)
        self.assertEqual(path.read_bytes(), before)
        self.assert_pair(2, 1)
        with self.opened(restore=True) as store:
            store.commit(*store.flash)
        self.assert_pair(1, 2)
        self.assertTrue(path.read_bytes().startswith(b"MINI-NOR-4\0"))

    def test_legacy_recovery(self):
        path = self.legacy()
        for length in (8049, 16097):
            path.write_bytes(self.legacy().read_bytes()[:length])
            with self.assertRaises(ValueError):
                with self.opened():
                    self.fail()
            with self.opened(restore=True) as store:
                self.assertEqual(store.flash[1][0xa800], 1)
                store.commit(*store.flash)
            self.assert_pair(1, 1)

    def test_verified_shelf(self):
        path = self.legacy()
        _, image = fixture(self)
        with self.opened() as store:
            internal, external = store.flash
            ext = bytearray(external)
            ext[calc.SHELF_START:calc.SHELF_END] = image
            store.commit(internal, ext)
        good = path.read_bytes()
        self.assert_pair(2, 2)
        with self.opened() as store:
            self.assertEqual(store.flash[1], ext)
            ext[calc.SHELF_START + 0x1100] ^= 1
            with self.assertRaises(ValueError):
                store.commit(internal, ext)
        self.assertEqual(path.read_bytes(), good)
        # Recomputing the outer damage checksum cannot authorize executable changes.
        for index in (0, 0x1000, 0x1100, len(image) - 1):
            bad = bytearray(good)
            half = len(good) // 2
            bad[-32 - len(image) + index] ^= 1
            bad[-32:] = sha256(bad[half:-32]).digest()
            path.write_bytes(bad)
            with self.assertRaisesRegex(ValueError, "damaged"):
                with self.opened():
                    self.fail()
            with self.opened(restore=True) as store:
                self.assertEqual(store.flash[1], external)
        path.write_bytes(good)
        with self.opened(factory=True) as store:
            store.commit(*store.flash)
        with self.opened(restore=True) as store:
            self.assertEqual(store.flash[1][calc.SHELF_START:calc.SHELF_END], image)
            store.commit(*store.flash)
        with self.opened("other") as store:
            self.assertEqual(store.flash[1][calc.SHELF_START:calc.SHELF_END], calc.EMPTY)

    def test_failed_install(self):
        path = self.legacy()
        before = path.read_bytes()
        module = self.root / "module"
        module.write_bytes(b"demo")
        argv = ["calc", "firmware.bin", str(module), "--radio", "home"]
        with patch("sys.argv", argv), patch("sys.stderr"), patch.object(calc.open_import, "read", return_value=self.app), \
                patch.object(calc, "validate", return_value=calc.RELEASES[0]), patch.object(calc, "_manage", side_effect=RuntimeError("failed")), \
                self.assertRaises(SystemExit):
            calc.main()
        self.assertEqual(path.read_bytes(), before)
        with self.assertRaisesRegex(ValueError, "not installed"):
            calc.check(self.app, None)

    def test_refuse_extra_shelf_before_boot(self):
        with self.opened() as store:
            internal, external = store.flash
            ext = bytearray(external)
            ext[calc.SHELF_END] = 0
            with self.assertRaisesRegex(ValueError, "app storage"):
                viewer.OpenSession(self.app, None, flash=(internal, ext))
            with self.assertRaisesRegex(ValueError, "app storage"):
                calc.check(self.app, None, external=ext)

    def test_single_allocation_migration(self):
        path = self.legacy()
        old = path.read_bytes()
        _, shelf = fixture(self)
        def record(start, image):
            body = b"MINI-NOR-2\0" + old[start + 11:start + 8017] + image[:0x5000]
            return body + sha256(body).digest()
        pair = record(0, calc.EMPTY) + record(8049, shelf)
        path.write_bytes(pair)
        self.assert_pair(2, 1)
        with self.opened() as store:
            self.assertTrue(calc.has_calc(store.flash[1]))
            store.commit(*store.flash)
        self.assertEqual(path.read_bytes(), pair)
        with self.opened(restore=True) as store:
            self.assertFalse(calc.has_calc(store.flash[1]))
            store.commit(*store.flash)
        self.assert_pair(1, 2)
        large = path.read_bytes()
        self.assertTrue(large.startswith(b"MINI-NOR-4\0"))
        for data in (pair[:-1], large[:len(large) // 2], large[:-1]):
            path.write_bytes(data)
            with self.assertRaises(ValueError):
                with self.opened():
                    self.fail()
            with self.opened(restore=True) as store:
                self.assertEqual(calc.has_calc(store.flash[1]), data.startswith(b"MINI-NOR-4\0"))

    def test_replacement_pair_migration(self):
        path = self.legacy()
        old = path.read_bytes()
        _, first = fixture(self)
        _, second = fixture(self, 1, True)

        def record(start, shelf):
            body = b"MINI-NOR-3\0" + old[start + 11:start + 8017] + shelf[:0x9000]
            return body + sha256(body).digest()

        pair = record(0, first) + record(8049, second)
        path.write_bytes(pair)
        with self.opened() as store:
            self.assertEqual(calc.inventory(store.flash[1]), (calc.RELEASES[1], 0x105000))
        with self.opened(restore=True) as store:
            self.assertEqual(calc.inventory(store.flash[1]), (calc.RELEASES[0], 0x101000))
            store.commit(*store.flash)
        self.assert_pair(1, 2)
        with self.opened(restore=True) as store:
            self.assertEqual(calc.inventory(store.flash[1]), (calc.RELEASES[1], 0x105000))
