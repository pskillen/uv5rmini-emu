"""Build and exercise the reviewed source preview from trusted, stationary inputs."""
import argparse
import gzip
import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parent
ARCHIVE = "uv5rmini-emu.tar.gz"
CHECKOUT = {".gitignore", ".github/workflows/test.yml"}
FILES = """
DEMO.md
LICENSE
Makefile
NOTICE.md
README.md
examples/mini.py
packaging/Dockerfile
packaging/build.py
packaging/check.sh
packaging/smoke.sh
packaging/start.py
packaging/uv5rmini-emu.desktop
prepare.py
pyproject.toml
tests/node_reader.py
tests/run.py
tests/test_buses.py
tests/test_calc.py
tests/test_calc_slot.py
tests/test_catalogue.py
tests/test_import.py
tests/test_launcher.py
tests/test_mini.py
tests/test_mm9pdy.py
tests/test_mod_viewer.py
tests/test_open.py
tests/test_profile.py
tests/test_raw.py
tests/test_recovery.py
tests/test_saved.py
tests/test_spi_clock.py
tests/test_viewer.py
uv5rmini_emu/__init__.py
uv5rmini_emu/board.py
uv5rmini_emu/calc.py
uv5rmini_emu/calc_slot.py
uv5rmini_emu/catalogue.py
uv5rmini_emu/demo_codeplug.toml
uv5rmini_emu/demo_font.py
uv5rmini_emu/demo_spi.py
uv5rmini_emu/dependency.json
uv5rmini_emu/desktop.py
uv5rmini_emu/keypad.py
uv5rmini_emu/launcher.py
uv5rmini_emu/layouts.py
uv5rmini_emu/mini.jpg
uv5rmini_emu/mini.py
uv5rmini_emu/mm9pdy.py
uv5rmini_emu/open_import.py
uv5rmini_emu/radio.py
uv5rmini_emu/recovery.py
uv5rmini_emu/rf.py
uv5rmini_emu/saved.py
uv5rmini_emu/shared_model.py
uv5rmini_emu/spi_clock.py
uv5rmini_emu/viewer.py
uv5rmini_emu/viewer_mini.py
preview.py
""".split()
PYTHON = [sys.executable, "-I"]


def sources(root):
    result = {}
    for name in sorted(FILES):
        path = root
        for component in Path(name).parts:
            path /= component
            if path.is_symlink():
                raise ValueError(f"symlink: {path}")
        if not path.is_file():
            raise ValueError(f"missing required regular file: {name}")
        result[name] = path.read_bytes()
    return result


def check_git(root, files):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root)

    expected = set(files) | CHECKOUT
    tracked = set(git("ls-files", "-z").decode().split("\0")[:-1])
    committed = set(git("ls-tree", "-rz", "--name-only", "HEAD").decode().split("\0")[:-1])
    for inventory in (tracked, committed):
        if inventory != expected:
            raise ValueError(f"review tracked paths: {sorted(inventory ^ expected)}")
    for name, data in files.items():
        if git("cat-file", "blob", "HEAD:" + name) != data:
            raise ValueError(f"source differs from HEAD: {name}")
    print("source", git("rev-parse", "HEAD").decode().strip())


def pack(files):
    output = io.BytesIO()
    with gzip.GzipFile(fileobj=output, mode="wb", mtime=0, compresslevel=9) as stream:
        with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as archive:
            for name in sorted(files):
                member = tarfile.TarInfo(name)
                member.size = len(files[name])
                archive.addfile(member, io.BytesIO(files[name]))
    return output.getvalue()


def unpack(data, files, dest):
    # Reject even extra headers or trailing bytes before decoding anything.
    if data != pack(files):
        raise ValueError("archive differs from canonical source")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        if archive.getnames() != sorted(FILES):
            raise ValueError("unexpected inventory")
        dest.mkdir()
        for member in archive:
            if member.type != tarfile.REGTYPE:
                raise ValueError(f"unexpected type: {member.name}")
            content = archive.extractfile(member).read()
            if content != files[member.name]:
                raise ValueError(f"wrong contents: {member.name}")
            path = dest / member.name
            path.parent.mkdir(exist_ok=True, parents=True)
            with path.open("xb") as stream:
                stream.write(content)


def controls(root, files, tmp):
    def rejects(function, *args):
        try:
            function(*args)
        except ValueError as error:
            print("expected rejection:", error)
        else:
            raise RuntimeError(f"unexpected success: {function.__name__}")

    (root / "dummy.bin").write_bytes(b"excluded")
    if sources(root) != files:
        raise RuntimeError("unexpected export")
    for name in ("tests/test_profile.py", "uv5rmini_emu/dependency.json", "uv5rmini_emu/mini.jpg", "examples"):
        path = root / name
        saved = tmp / "saved"
        path.rename(saved)
        rejects(sources, root)
        path.symlink_to(saved)
        rejects(sources, root)
        path.unlink()
        saved.rename(path)
    for name in ("dummy.bin", "../outside", "/absolute"):
        rejects(unpack, pack({**files, name: b""}), files, tmp / "bad")


def exercise(tmp, root):
    target = tmp / "installed"
    env = dict(PATH=os.environ["PATH"], HOME=str(tmp), LC_ALL="C.UTF-8")

    def run(*args, cwd=tmp):
        subprocess.run(args, cwd=cwd, env=env, check=True)

    for tree in (root, target):
        env["PI32V2_EMU_BUILD"] = str(tmp / (tree.name + "-cache"))
        if tree == target:
            run(*PYTHON, "-m", "pip", "--isolated", "install", "--no-index", "--no-deps",
                "--no-cache-dir", "--no-build-isolation", "--target", target, root)
            for folder in ("examples", "tests"):
                shutil.copytree(root / folder, target / folder, ignore=shutil.ignore_patterns("__pycache__"))
        if tree == root:
            run(*PYTHON, root / "prepare.py", ROOT)
        else:
            # Use the exact same verified generic source in the isolated installation.
            run(*PYTHON, "-c", "import sys; sys.path.insert(0, sys.argv[1]); "
                "from prepare import Path, prepare; prepare(Path(sys.argv[2]), Path(sys.argv[3]))",
                root, ROOT, target)
        run(*PYTHON, tree / "tests/run.py")
        run(*PYTHON, tree / "examples/mini.py")
        run(*PYTHON, "-c", "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); "
            "runpy.run_module('uv5rmini_emu.viewer_mini', run_name='__main__')", tree, "--check")
        bad = tree / "pi32v2_emu/buses.py"
        saved = bad.read_bytes()
        bad.write_bytes(saved + b"\n# changed")
        result = subprocess.run([*PYTHON, "-c", "import sys; sys.path.insert(0,sys.argv[1]); import uv5rmini_emu", tree],
                                cwd=tmp, env=env, capture_output=True)
        if not result.returncode or b"dependency mismatch: buses.py" not in result.stderr:
            raise RuntimeError("changed dependency was not rejected")
        bad.write_bytes(saved)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    files = sources(ROOT)
    if (ROOT / ".git").exists():
        check_git(ROOT, files)
    data = pack(files)
    out = ROOT / "dist"
    if out.is_symlink() or (out / ARCHIVE).is_symlink():
        raise ValueError("symlink in output path")
    out.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=out, delete=False) as stream:
        stream.write(data)
    Path(stream.name).replace(out / ARCHIVE)
    print(hashlib.sha256(data).hexdigest(), out / ARCHIVE, len(files), "files")
    if args.check:
        with tempfile.TemporaryDirectory(dir="/tmp") as directory:
            tmp = Path(directory)
            root = tmp / "source"
            unpack((out / ARCHIVE).read_bytes(), files, root)
            controls(root, files, tmp)
            subprocess.run([*PYTHON, root / "preview.py"], cwd=tmp, check=True)
            if (root / "dist" / ARCHIVE).read_bytes() != data:
                raise RuntimeError("re-export differs")
            exercise(tmp, root)


if __name__ == "__main__":
    main()
