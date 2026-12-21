"""Local manifest parsing only, with an independently pinned test set."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from uv5rmini_emu import catalogue


class Catalogue(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.directory = self.root / "calc"
        self.directory.mkdir()
        self.path = self.directory / "manifest.json"

    def test_exact_manifests(self):
        raw = b'{"name":"CALC","title":"Example","version":"1.1"}'
        other = b'{"name":"OTHER","title":"Demo","version":"1.0"}'
        self.path.write_bytes(raw)
        (self.root / "other").mkdir()
        (self.root / "other/manifest.json").write_bytes(other)
        digest = sha256(b"calc\0" + sha256(raw).digest() + b"other\0" + sha256(other).digest())
        with patch.dict(catalogue.SETS, {digest.hexdigest(): "test"}):
            revision, rows = catalogue.catalogue(self.root)
            self.assertEqual(revision, "test")
            self.assertEqual([r.title for r in rows], ["Demo", "Example"])
            self.assertIsNone(rows[0].digest)
            self.assertEqual(rows[1].digest, catalogue.RELEASES[1].digest)
            self.path.write_bytes(raw + b" ")
            with self.assertRaises(ValueError):
                catalogue.catalogue(self.root)

    def test_bounded(self):
        self.path.write_bytes(bytes(8193))
        with self.assertRaisesRegex(ValueError, "oversized"):
            catalogue.catalogue(self.root)
        self.path.unlink()
        self.path.symlink_to(self.root)
        with self.assertRaises(OSError):
            catalogue.catalogue(self.root)
        self.path.unlink()
        for i in range(128):
            (self.root / str(i)).touch()
        with self.assertRaisesRegex(ValueError, "too many"):
            catalogue.catalogue(self.root)
