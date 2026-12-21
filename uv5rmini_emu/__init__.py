"""UV-5R Mini emulator with a source-verified pi32v2 dependency."""
from hashlib import sha256
from importlib.util import find_spec
import sys
import json
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
_PIN = json.loads((_ROOT / "dependency.json").read_bytes())


def verify_dependency(*methods):
    spec = find_spec("pi32v2_emu")
    if spec is None or spec.origin is None:
        raise ImportError("prepare or install the pinned pi32v2-emu package first")
    root = Path(spec.origin).parent
    for name, expected in _PIN["files"].items():
        path = root / name
        if path.is_symlink() or not path.is_file() or sha256(path.read_bytes()).hexdigest() != expected:
            raise ImportError(f"pi32v2 dependency mismatch: {name}")

    for name, module in tuple(sys.modules.items()):
        if name == "pi32v2_emu" or name.startswith("pi32v2_emu."):
            file = name.partition(".")[2] + ".py" if "." in name else "__init__.py"
            if file not in _PIN["files"] or getattr(module, "__file__", None) != str(root / file):
                raise ImportError(f"unexpected dependency origin: {name}")
    for method, expected in methods:
        if (method.__module__ != "pi32v2_emu." + expected
                or method.__code__.co_filename != str(root / (expected + ".py"))):
            raise ImportError(f"unexpected implementation: {expected}")


verify_dependency()
# Bind both the dependency pin and the companion source to snapshots.
MODEL_DIGEST = sha256(b"".join(
    sha256(path.read_bytes()).digest() for path in sorted(_ROOT.iterdir())
    if path.suffix in {".py", ".json", ".toml"}
)).hexdigest()

from .mini import Mini

__all__ = ["Mini"]


from pi32v2_emu import Machine, Core, buses
verify_dependency((Machine.run_batches, "machine"), (Core.run, "emu"), (buses.JlSpi.write, "buses"))
