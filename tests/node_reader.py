"""Optional Node integration with a synthetic upstream reader, no firmware."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from uv5rmini_emu import open_import as oi


READER = b"""
export function ufwFiles() {
    return {n: 2, files: {'flash.bin': {off: 2, len: 5}, 'ota.bin': {off: 0, len: 2}}};
}
export function areaReport(bytes) { return [true, bytes]; }
export function ufwcheck(image, app) {
    return {ok: image.length === 7 && app.length === 3 && image[0] === 1};
}
"""


class Bridge(TestCase):
    def test_node(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            module = root / "web/lib/ufw.js"
            module.parent.mkdir(parents=True)
            module.write_bytes(READER)
            package = root / "sample.ufw"
            pin = (7, sha256(b"app").hexdigest())
            for flag in (1, 0):
                data = bytes([flag, 0]) + b"app--"
                package.write_bytes(data)
                with patch.multiple(oi, MODULE_SHA256=sha256(READER).hexdigest(), APP_SIZE=3,
                                    CONTAINERS={sha256(data).hexdigest(): pin}):
                    if flag:
                        self.assertEqual(oi.read(package, root), b"app")
                    else:
                        with self.assertRaisesRegex(ValueError, "validation"):
                            oi.read(package, root)
