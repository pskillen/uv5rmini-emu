"""Synthetic import boundary, independent of Node and upstream files."""
from hashlib import sha256
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from uv5rmini_emu import open_import as oi, viewer


class Import(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.source = root / "guest file.ufw"
        self.tool = root / "ufw.js"
        self.data = b"test package"
        self.app = b"test application"
        self.source.write_bytes(self.data)
        self.tool.write_bytes(b"test module")
        pins = {sha256(self.data).hexdigest(): (len(self.data), sha256(self.app).hexdigest())}
        for p in (patch.object(oi, "CONTAINERS", pins), patch.object(oi, "APP_SIZE", len(self.app)),
                  patch.object(oi, "MODULE_SHA256", sha256(self.tool.read_bytes()).hexdigest())):
            p.start()
            self.addCleanup(p.stop)

    def test_cli(self):
        renamed = self.source.with_suffix(".bin")
        self.source.rename(renamed)
        args = ["viewer", "--open", str(renamed), "--open-tools", str(self.tool), "--check"]
        with patch("sys.argv", args), patch.object(oi.subprocess, "run") as proc, patch.object(viewer, "run_raw") as run:
            proc.return_value = CompletedProcess([], 0, self.app)
            viewer.main()
            run.assert_called_once_with(self.app, True, open_mini=True)
            self.assertEqual(renamed.read_bytes(), self.data)
            self.assertNotIn(str(renamed), str(proc.call_args.args))
            self.assertIn("timeout", proc.call_args.kwargs)
            self.assertFalse(proc.call_args.kwargs.get("shell"))

    def test_refuse_before_tool(self):
        with patch.object(oi.subprocess, "run") as proc:
            for bad in (b"", self.data[:-1], self.data + b"x", b"X" + self.data[1:], bytes(520705)):
                self.source.write_bytes(bad)
                with self.assertRaises(ValueError):
                    oi.read(self.source, self.tool)
            self.source.write_bytes(self.data)
            with patch.dict(oi.os.environ, {}, clear=True), self.assertRaisesRegex(ValueError, "open-tools"):
                oi.read(self.source)
            self.tool.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "module"):
                oi.read(self.source, self.tool)
            proc.assert_not_called()

    def test_bad_output(self):
        with patch.object(oi.subprocess, "run") as proc:
            for code, data in ((0, b"X" + self.app[1:]), (0, self.app + b"x"), (1, self.app)):
                proc.return_value = CompletedProcess([], code, data)
                with self.assertRaises(ValueError):
                    oi.read(self.source, self.tool)
            for error in (FileNotFoundError(), TimeoutExpired("node", 10)):
                proc.side_effect = error
                with self.assertRaisesRegex(ValueError, "Node"):
                    oi.read(self.source, self.tool)

    def test_raw(self):
        self.source.write_bytes(self.app)
        self.enterContext(patch.dict(oi.OPEN_BUILDS, {sha256(self.app).hexdigest(): "test"}))
        with patch.object(oi.subprocess, "run") as proc:
            self.assertEqual(oi.read(self.source), self.app)
            proc.assert_not_called()
