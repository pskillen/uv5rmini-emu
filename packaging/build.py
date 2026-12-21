"""Build an offline Ubuntu amd64 package from the two reviewed source archives."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import prepare
import preview

NAME = "uv5rmini-emu"
CORE = "pi32v2-emu.tar.gz"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)


def build(output, core, commit, epoch, revision):
    if os.uname().machine != "x86_64" or not re.fullmatch("[a-f0-9]{40}", commit) or epoch <= 0:
        raise ValueError("expected an amd64 build, full Mini commit and commit time")
    os.umask(0o022)
    version = f"0.1.0~dev0+git{epoch}.{commit[:12]}-{revision}"
    files = preview.sources(ROOT)
    if (ROOT / ".git").exists():
        preview.check_git(ROOT, files)
        if subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD"], text=True).strip() != commit:
            raise ValueError("unexpected Mini commit")
    mini = preview.pack(files)
    generic = prepare.dependency(core)
    sources = {preview.ARCHIVE: mini, CORE: core.read_bytes()}
    if sha256(sources[CORE]).hexdigest() != prepare.PIN["archive"]:
        raise ValueError("wrong generic archive")
    output.mkdir(parents=True, exist_ok=False)
    env = dict(PATH="/usr/bin:/bin", LC_ALL="C.UTF-8", SOURCE_DATE_EPOCH=str(epoch))
    with tempfile.TemporaryDirectory() as tmp:
        # The build container can run under a host UID with no passwd entry.
        env["HOME"] = tmp
        root = Path(tmp) / NAME
        lib = root / "usr/lib" / NAME
        doc = root / "usr/share/doc" / NAME
        for name, data in files.items():
            if name.startswith("uv5rmini_emu/"):
                write(lib / name, data)
        for name, data in generic.items():
            write(lib / "pi32v2_emu" / name, data)
        write(lib / "start.py", files["packaging/start.py"])
        (lib / "start.py").chmod(0o755)
        (root / "usr/bin").mkdir()
        (root / "usr/bin" / NAME).symlink_to("../lib/uv5rmini-emu/start.py")
        write(root / "usr/share/applications/uv5rmini-emu.desktop", files["packaging/uv5rmini-emu.desktop"])
        command = [sys.executable, "-I", "-B", lib / "pi32v2_emu/_build.py", "--stage"]
        native = Path(subprocess.check_output(command, text=True, env=env).strip())
        record = {"version": version, "mini": commit, "generic": prepare.PIN["commit"],
                  "native": native.parent.name, "library": sha256(native.read_bytes()).hexdigest(),
                  "sources": {k: sha256(v).hexdigest() for k, v in sources.items()}, "epoch": epoch}
        print(json.dumps(record, indent=2))
        write(doc / "build.json", (json.dumps(record, indent=2, sort_keys=True) + "\n").encode())
        for name, data in sources.items():
            write(doc / "source" / name, data)
        with tarfile.open(core) as archive:
            notices = (files["NOTICE.md"], archive.extractfile("NOTICE.md").read(), files["LICENSE"],
                       generic["CC0-1.0.txt"])
        write(doc / "copyright", b"\n\n".join(notices))
        write(root / "DEBIAN/control", f"""Package: {NAME}
Version: {version}
Architecture: amd64
Section: hamradio
Priority: optional
Maintainer: UV-5R Mini emulator contributors <noreply@github.com>
Homepage: https://github.com/pskillen/uv5rmini-emu
Depends: libc6 (>= 2.39), python3 (>= 3.11), python3-gi, python3-gi-cairo, gir1.2-gtk-4.0, gir1.2-gdkpixbuf-2.0
Suggests: nodejs (>= 18)
Description: Local UV-5R Mini emulator with GTK desktop
 Run a synthetic demo or supported user-supplied firmware offline.
 Firmware is not included. Update import requires Node.js and a local reader.
""".encode())
        deb = output / f"{NAME}_{version}_amd64.deb"
        subprocess.run(["dpkg-deb", "--root-owner-group", "--threads-max=1", "-Zxz", "--build", root, deb],
                       env=env, check=True)
    for name, data in sources.items():
        write(output / name, data)
    lines = [f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in sorted(output.iterdir())]
    write(output / "SHA256SUMS", "".join(lines).encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("generic_archive", type=Path)
    parser.add_argument("commit")
    parser.add_argument("epoch", type=int)
    parser.add_argument("--revision", type=int, choices=(0, 1), default=1)
    args = parser.parse_args()
    build(args.output, args.generic_archive, args.commit, args.epoch, args.revision)
