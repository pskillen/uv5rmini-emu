"""List a local UV-5R-Mini-Apps manifest set without running repository code."""
import argparse
from dataclasses import dataclass
from hashlib import sha256
from itertools import islice
import json
import os
import stat

from .calc import RELEASES


# SHA-256 over sorted directory names, NUL and the raw manifest SHA-256.
SETS = {
    "8eabdce34366e93cf047f601c09b73c53bdb3c2922de2d7af7c6e4b459c49b63": "912cbe36f40be09b1903bbbac4547855cfdd4ad5",
    "c8f85d8a102bca5bc8018cf9712e91b551a6649ee71baf238e9789bcd51d108e": "3305de9a0d5ea50d5c16d84e3bc2379c32700c77",
}


@dataclass(frozen=True)
class Entry:
    name: str
    title: str
    version: str
    digest: str | None


def _read(root, name):
    directory = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
    try:
        try:
            fd = os.open("manifest.json", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("expected a regular manifest")
            raw = stream.read(8193)
            if len(raw) > 8192:
                raise ValueError("oversized manifest")
            return raw
    finally:
        os.close(directory)


def catalogue(path):
    root = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    files = {}
    try:
        with os.scandir(root) as entries:
            for index, item in enumerate(islice(entries, 129)):
                if index == 128:
                    raise ValueError("too many entries in app checkout")
                if item.is_dir(follow_symlinks=False):
                    raw = _read(root, item.name)
                    if raw is not None:
                        files[item.name] = raw
    finally:
        os.close(root)
    digest = sha256()
    for name, raw in sorted(files.items()):
        digest.update(os.fsencode(name) + b"\0" + sha256(raw).digest())
    revision = SETS.get(digest.hexdigest())
    if not revision:
        raise ValueError("expected the complete app manifests from 912cbe3 or 3305de9")
    # These labels describe known builds only. Installation always verifies
    # the user's actual binary independently, even for a matching manifest.
    verified = {r.label: r.digest for r in RELEASES}
    rows = []
    for raw in files.values():
        doc = json.loads(raw)
        label = doc["name"] + " " + doc["version"]
        rows.append(Entry(doc["name"], doc["title"], doc["version"], verified.get(label)))
    return revision, sorted(rows, key=lambda item: item.title.casefold())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout")
    try:
        revision, rows = catalogue(parser.parse_args().checkout)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print("Open v1.0.22 · app manifests", revision)
    for row in rows:
        status = "verified build SHA-256 " + row.digest if row.digest else "unverified"
        print(f"{row.title} ({row.name}) {row.version} · {status}")


if __name__ == "__main__":
    main()
