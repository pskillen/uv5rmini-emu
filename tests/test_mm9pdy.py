"""Format 1 import using invented, short inputs and no radio data."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from uv5rmini_emu import mm9pdy as mm


def digest(data):
    return sha256(data).hexdigest()


def role(data):
    return {".ufw": {"size": len(data), "sha256": digest(data)}}


class Import(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.stock = b"abcdefgh"
        self.result = b"aXcdYZ!"
        self.app = b"guest"
        self.doc = dict(name="baofeng-uv5rmini-firmware", version="1.1.2", base="demo", format=1,
                        stock=role(self.stock), result=role(self.result), truncate=6, append="21",
                        edits=[dict(offset=1, hex="58"), dict(offset=4, hex="595a")])
        self.base = Path(folder) / "stock.ufw"
        self.file = Path(folder) / "release.patch.json"
        self.base.write_bytes(self.stock)
        self.pin()

    def pin(self, raw=None):
        data = raw if raw is not None else json.dumps(self.doc).encode()
        self.file.write_bytes(data)
        self.release = mm.Release("demo", len(data), digest(data), len(self.stock), digest(self.stock),
                                  len(self.result), digest(self.result), len(self.app), digest(self.app))
        self.enterContext(patch.object(mm, "RELEASES", (self.release,)))

    def test_pair_and_existing_build(self):
        with patch.object(mm.open_import, "_read_verified_app", return_value=self.app) as reader:
            before = self.file.read_bytes()
            guest = mm.read(self.base, self.file)
            self.assertEqual(guest.base, "demo")
            self.assertEqual(guest.app, self.app)
            reader.assert_called_once_with(self.result, None, len(self.app), digest(self.app))
            self.assertEqual(self.stock, self.base.read_bytes())
            self.assertEqual(before, self.file.read_bytes())
            self.assertEqual(set(self.base.parent.iterdir()), {self.base, self.file})
            self.base.write_bytes(self.result)
            self.assertEqual(guest, mm.read(self.base))
            self.base.write_bytes(self.app)
            self.assertEqual(guest, mm.read(self.base))
            self.assertEqual(reader.call_count, 2)

    def test_cli(self):
        self.base.write_bytes(self.app)
        with patch("sys.argv", ["mm9pdy", str(self.base)]), redirect_stdout(StringIO()) as output:
            mm.main()
        self.assertIn("Import only", output.getvalue())
        self.assertIn("demo", output.getvalue())
        self.assertNotIn("b'guest'", output.getvalue())
        self.assertNotIn("b'guest'", repr(mm.read(self.base)))

    def test_wrong_files(self):
        with patch.object(mm.open_import, "_read_verified_app") as reader:
            with self.assertRaisesRegex(ValueError, "patch"):
                mm.read(self.base)
            for data in (b"", self.stock[:-1], b"X" + self.stock[1:], self.result, bytes(520705)):
                self.base.write_bytes(data)
                with self.assertRaises(ValueError):
                    mm.read(self.base, self.file)
            self.base.write_bytes(self.stock)
            original = self.file.read_bytes()
            for data in (b"", b"X" + original[1:], original + b" ", bytes(100000)):
                self.file.write_bytes(data)
                with self.assertRaises(ValueError):
                    mm.read(self.base, self.file)
            reader.assert_not_called()

    def test_invalid_format_even_when_pinned(self):
        self.enterContext(patch.object(mm.open_import, "_read_verified_app", side_effect=AssertionError))
        good = deepcopy(self.doc)
        for field, bad in (
                ("format", True), ("format", 1.0), ("name", "other"), ("base", "other"), ("version", "0"),
                ("stock", role(self.result)), ("result", role(self.stock)), ("truncate", -1), ("truncate", 9),
                ("truncate", True), ("edits", []), ("edits", [dict(offset=0, hex="ab")]*500),
                ("append", "2"), ("append", "xx"), ("append", "21  "), ("append", "22")):
            with self.subTest(field=field):
                self.doc = dict(good, **{field: bad})
                self.pin()
                with self.assertRaises(ValueError):
                    mm.read(self.base, self.file)
        for edit in (dict(offset=1, hex="58"), dict(offset=0, hex="59"), dict(offset=5, hex="595a"),
                     dict(offset=-1, hex="00"), dict(offset=False, hex="00"), dict(offset=4, hex=""),
                     dict(offset=4, hex="595A"), dict(offset=4, hex="595a", extra=True)):
            self.doc = dict(good, edits=[good["edits"][0], edit])
            self.pin()
            with self.assertRaises(ValueError):
                mm.read(self.base, self.file)
        for bad in (b"{", b"[]", b"\xff", b'{"format":1,' + json.dumps(good).encode()[1:]):
            self.pin(bad)
            with self.assertRaises(ValueError):
                mm.read(self.base, self.file)
