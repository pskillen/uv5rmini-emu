"""Offline import through the user's own pinned Open UV-5R Mini reader."""
from hashlib import sha256
import os
from pathlib import Path
import subprocess

from .board import OPEN_BUILDS

# web/lib/ufw.js in MegaTheLEGEND/Open-UV5R-Mini at 2543288.
MODULE_SHA256 = "7ff2acefb5d3bb39cfc9afc534777901ab9a954c6c1f375408e42f0085447c20"
APP_SIZE = 330592
# Bind each complete v1.0.22 export to its original raw build independently
# of the extension, internal labels, module output and container checksums.
NRF = "2ca44e8d8f53519b6468ec04751276d0705b5885e47bdba4ce2913047ac08e01"
NRFB = "f861871b29961d99997d6090b131adaf315ca7f7d4d45255d539f5121e79232c"
CONTAINERS = {
    "8920993bb3cbe32088deaeeae21ae7f41e3fb3fec3efca8bcc3c61e564976a91": (520704, NRF),
    "3511c66efefce948c59a66a110acc0ccee14ebe18ddae8823dc0922407314636": (520192, NRFB),
    "1d366340ec09f209e49306ecb4be0bf09b85c9dfab4c2be89ef1e77a3aa11ab5": (520704, NRFB),
}

# Only the already verified module and package bytes cross stdin. Do not
# reopen user paths, unpack to disk or forward third-party diagnostic text.
_BRIDGE = """
import {readFileSync} from 'node:fs';
const input = readFileSync(0);
const split = Number(process.argv[1]);
const module = input.subarray(0, split).toString('base64');
const reader = await import('data:text/javascript;base64,' + module);
const image = new Uint8Array(input.subarray(split));
const {files, n} = reader.ufwFiles(image);
if (n !== 2 || Object.keys(files).sort().join() !== 'flash.bin,ota.bin') process.exit(1);
const {off, len} = files['flash.bin'];
if (off + len > image.length) process.exit(1);
const [valid, slot] = reader.areaReport(image.subarray(off, off + len));
if (!valid) process.exit(1);
const app = slot.subarray(0, Number(process.argv[2]));
if (!reader.ufwcheck(image, app).ok) process.exit(1);
process.stdout.write(app);
"""


def _module(tools):
    location = tools or os.getenv("UV5RMINI_OPEN_TOOLS")
    if not location:
        raise ValueError("this update needs --open-tools /path/to/ufw.js or a matching raw application")
    path = Path(location)
    if path.is_dir():
        path = path / "web/lib/ufw.js"
    if not path.is_file():
        raise ValueError("Open reader module missing, select ufw.js or a matching Open checkout")
    with path.open("rb") as stream:
        module = stream.read(128 * 1024)
    if sha256(module).hexdigest() != MODULE_SHA256:
        raise ValueError("unexpected Open reader module, use the revision linked in the README")
    return module


def read(path, tools=None):
    """Return an exact raw build or the verified application from a known export."""
    if not path.is_file():
        raise ValueError("select a local Open firmware.bin or .ufw file")
    with path.open("rb") as stream:
        data = stream.read(520704 + 1)
    digest = sha256(data).hexdigest()
    if digest in OPEN_BUILDS:
        return data
    pin = CONTAINERS.get(digest)
    if not pin or len(data) != pin[0]:
        if len(data) == APP_SIZE:
            raise ValueError("expected a tested Open v1.0.22 build, check the build options and SHA-256")
        raise ValueError("expected a tested Open v1.0.22 file, unsupported or damaged input. "
                         "Check the original firmware.bin or .ufw against the README")
    return _read_verified_app(data, tools, APP_SIZE, pin[1])


def _read_verified_app(data, tools, size, expected):
    """Read an already authenticated update and verify its pinned application."""
    module = _module(tools)
    try:
        result = subprocess.run(
            ["node", "--input-type=module", "-e", _BRIDGE, str(len(module)), str(size)],
            input=module + data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=10, env={"PATH": os.environ.get("PATH", os.defpath)})
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("cannot run the Open reader, check Node.js or use a matching raw application") from error
    if result.returncode or len(result.stdout) != size or sha256(result.stdout).hexdigest() != expected:
        raise ValueError("Open reader failed validation, check Node.js and the original update")
    return result.stdout
