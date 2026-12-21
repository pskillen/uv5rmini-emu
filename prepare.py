"""Stage just the verified generic package from a checkout or source preview."""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parent
PIN = json.loads((ROOT / "uv5rmini_emu/dependency.json").read_bytes())


def dependency(source):
    if source.is_dir():
        files = {name: (source / "pi32v2_emu" / name).read_bytes() for name in PIN["files"]}
    else:
        data = source.read_bytes()
        if sha256(data).hexdigest() != PIN["archive"]:
            raise ValueError("wrong generic archive")
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            files = {name: archive.extractfile("pi32v2_emu/" + name).read() for name in PIN["files"]}
    for name, data in files.items():
        if sha256(data).hexdigest() != PIN["files"][name]:
            raise ValueError(f"wrong generic source: {name}")
    return files


def prepare(source, target):
    files = dependency(source)
    dest = target / "pi32v2_emu"
    if dest.exists():
        raise FileExistsError(f"use a fresh directory, already present: {dest}")
    with tempfile.TemporaryDirectory(dir=target) as tmp:
        package = Path(tmp) / "pi32v2_emu"
        package.mkdir()
        for name, data in files.items():
            (package / name).write_bytes(data)
        package.rename(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    prepare(parser.parse_args().source, ROOT)
    print("Prepared pi32v2-emu", PIN["commit"])
