"""Desktop operations without a display, external guest or host radio data."""
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from pi32v2_emu.encoding import enc
from uv5rmini_emu import board, launcher, mm9pdy, radio, saved, viewer


class Launcher(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root)}))
        self.image = enc("goto.s", n=0x7ff)
        self.file = self.root / "path with spaces;$(false).bin"
        self.file.write_bytes(self.image)
        self.req = launcher.Request("check", firmware=str(self.file))
        digest = sha256(self.image).hexdigest()
        self.enterContext(patch.dict(board.OPEN_BUILDS, {digest: "test"}))
        self.enterContext(patch.dict(radio.STOCK, {digest: radio.BUILDS[0].name}))

    def run_action(self, **changes):
        return launcher.execute(replace(self.req, **changes), lambda _: None)

    def test_demo_and_profile(self):
        with patch.object(viewer.viewer_gtk, "show") as show:
            self.run_action(action="demo", firmware="")
            show.assert_called_once()
        self.assertIn("Open 1.0.22 · test", self.run_action())
        self.assertIn(radio.BUILDS[0].name, self.run_action(mode="stock"))
        with self.assertRaises(ValueError):
            self.run_action(mode="mm9pdy")
        with patch.object(mm9pdy, "read", return_value=mm9pdy.Import("test", self.image)) as read:
            self.assertIn("MM9PDY 1.1.2 · test", self.run_action(mode="mm9pdy", patch=str(self.file)))
            read.assert_called_once_with(self.file, self.file, None)
        self.assertEqual(self.file.read_bytes(), self.image)

    def test_child_boundary(self):
        # The isolated child cannot see the in-process synthetic build pins.
        with self.assertRaisesRegex(RuntimeError, "Open"):
            launcher.invoke(self.req, self.fail)
        request = replace(self.req, mode="experimental", trusted=True)
        self.assertIn("compatibility unknown", launcher.invoke(request, self.fail))
        for change in ({"trusted": False}, {"name": "Test"}):
            with self.assertRaisesRegex(RuntimeError, "trusted"):
                launcher.invoke(replace(request, **change), self.fail)
        self.assertEqual(self.file.read_bytes(), self.image)

    def test_named_storage(self):
        self.assertEqual(saved.names(), [])
        self.assertIn("Installed apps · none", self.run_action(name="Lab"))
        self.assertEqual(saved.names(), [])
        with saved.open_radio("Lab", "open", self.image) as store:
            store.commit(*store.flash)
            with self.assertRaisesRegex(ValueError, "in use"):
                self.run_action(name="Lab")
        directory = self.root / "uv5rmini-emu/radios"
        (directory / "Alias").symlink_to(directory / "Lab")
        (directory / "Fake").mkdir()
        (directory / "Fake/current").symlink_to(directory / "Lab/current")
        self.assertEqual(saved.names(), ["Lab"])
        with patch.object(viewer, "play_saved") as play:
            self.run_action(action="restore", name="Lab")
            play.assert_called_once_with("Lab", "open", self.image, None, restore=True)
        with self.assertRaisesRegex(ValueError, "saved radio"):
            self.run_action(action="restore")

    def test_app_rejections(self):
        for mode, name in (("stock", "Test"), ("open", "")):
            with self.assertRaisesRegex(ValueError, "manage apps"):
                self.run_action(mode=mode, name=name, action="remove")
        for action in ("install", "update", "remove", "launch"):
            with self.assertRaises(ValueError):
                self.run_action(name="Lab", action=action, module=str(self.file))
        self.assertEqual(saved.names(), [])
