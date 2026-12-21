"""Verify and import a local MM9PDY Mini 1.1.2 application in memory only."""
import argparse
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import re

from . import open_import


@dataclass(frozen=True)
class Release:
    base: str
    patch_size: int
    patch_hash: str
    stock_size: int
    stock_hash: str
    result_size: int
    result_hash: str
    app_size: int
    app_hash: str


# MM9PDY 1.1.2 HW1.7, exact release files, user inputs and verified outputs.
RELEASES = (
    Release("nrf-v0.27",
            76935, "286624c0048f49db5cda886145f2befa37567aca95a5e7a61ba559f660d1b736",
            504832, "811b4b37253e0685c7efbd3ff0a24aac2bcad223e5453d95b5bfc3f42c089128",
            520704, "2f31238171f8e59063d27b4e927ea0814287e7c9508f70822f6b04de08ece4f4",
            490184, "ea11d86260366d844d9a19d461032a5eb8cf53cdd9b4742c93670b6f0bb62f90"),
    Release("nrfb-v0.04",
            76942, "d5009979c8efa4847fa367b69ae0a811e973981b143806e0ea1f079d0c0a67cf",
            520192, "02419efb44081227faeccf1525bca0e6b0340c9d988ab80b2141c2ee48a7f74e",
            520704, "3d7d8e79146226acb2a11eacd494d3410c95f629b2921187ff3fdee9d084c7fc",
            490780, "88be866b21ed88e692647c451b5cceb2e0c629d5c93590576ecf59687e121292"),
    Release("nrfb-v0.05",
            76944, "73784707dfe860179f73058d16cb0c6da2ea994f5d8d8a0c8cd35f6abdec85e9",
            504832, "054bddccd181b615b6f367179fada95f67b4f1b8611153e4f3d2836b86222772",
            520704, "5c53ce132fe060a4183dc4d9be49256942fc50335004cd6c933fccef712600dc",
            490828, "7560fdd4997f9dc028928b3421e71bbac651391fa5ba6ef907dc6557101de1fb"),
)


@dataclass(frozen=True)
class Import:
    base: str
    app: bytes = field(repr=False)


def _file(path, limit):
    if not path.is_file():
        raise ValueError("choose a regular local file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError(f"expected 1 to {limit} bytes in {path.name}")
    return data


def _unique(items):
    obj = dict(items)
    if len(items) != len(obj):
        raise ValueError("duplicate patch field")
    return obj


def _hex(value):
    if not isinstance(value, str) or len(value) % 2 or not re.fullmatch("[0-9a-f]*", value):
        raise ValueError("invalid patch hex")
    return bytes.fromhex(value)


def _role(value, size, digest):
    return (value == {".ufw": {"size": size, "sha256": digest}}
            and type(value[".ufw"]["size"]) is int)


def _apply(stock, patch, pin):
    # Only parse the exact release after checking both independent identities.
    if len(patch) != pin.patch_size or sha256(patch).hexdigest() != pin.patch_hash:
        raise ValueError(f"expected the original MM9PDY 1.1.2 patch for {pin.base}")
    if len(stock) != pin.stock_size or sha256(stock).hexdigest() != pin.stock_hash:
        raise ValueError(f"expected original stock .ufw for {pin.base}")
    try:
        doc = json.loads(patch.decode("utf-8"), object_pairs_hook=_unique)
    except (RecursionError, ValueError) as exc:
        raise ValueError("invalid patch JSON") from exc
    if not (isinstance(doc, dict) and doc.get("name") == "baofeng-uv5rmini-firmware"
            and type(doc.get("format")) is int and doc["format"] == 1
            and doc.get("version") == "1.1.2" and doc.get("base") == pin.base
            and _role(doc.get("stock"), pin.stock_size, pin.stock_hash)
            and _role(doc.get("result"), pin.result_size, pin.result_hash)):
        raise ValueError("incorrect patch identity or file declarations")
    stop, edits = doc.get("truncate"), doc.get("edits")
    tail = _hex(doc.get("append"))
    if not (type(stop) is int and 0 <= stop <= len(stock) and stop + len(tail) == pin.result_size
            and isinstance(edits, list) and 1 <= len(edits) <= 128):
        raise ValueError("invalid patch dimensions")
    result = bytearray(stock[:stop])
    end = 0
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"offset", "hex"}:
            raise ValueError("invalid edit fields")
        start, payload = edit["offset"], _hex(edit["hex"])
        if not payload or type(start) is not int or not end <= start <= stop - len(payload):
            raise ValueError("empty, overlapping or out-of-range patch edit")
        end = start + len(payload)
        result[start:end] = payload
    result.extend(tail)
    if len(result) != pin.result_size or sha256(result).hexdigest() != pin.result_hash:
        raise ValueError("patched update failed verification")
    return bytes(result)


def read(path, patch=None, tools=None):
    """Accept an exact stock/patch pair, completed update or raw application."""
    data = _file(path, 520704)
    digest = sha256(data).hexdigest()
    for pin in RELEASES:
        if digest == pin.stock_hash and len(data) == pin.stock_size:
            if patch is None:
                raise ValueError(f"stock {pin.base} needs its matching 1.1.2 --patch file")
            data = _apply(data, _file(patch, 80000), pin)
        elif patch is not None:
            continue
        elif digest == pin.app_hash and len(data) == pin.app_size:
            return Import(pin.base, data)
        elif digest != pin.result_hash or len(data) != pin.result_size:
            continue
        app = open_import._read_verified_app(data, tools, pin.app_size, pin.app_hash)
        return Import(pin.base, app)
    if patch is not None:
        raise ValueError("a patch requires matching original Mini stock .ufw")
    raise ValueError("expected an exact MM9PDY 1.1.2 Mini update or raw application")


def boot(guest):
    """Cold boot an exact MM9PDY 1.1.2 application on a fresh synthetic board."""
    return _boot(guest, None)


def _boot(guest, flash):
    from . import board, demo_spi, layouts, radio

    app = bytes(guest.app)
    digest = sha256(app).hexdigest()
    pin = next((r for r in RELEASES if r.base == guest.base and r.app_size == len(app)
                and r.app_hash == digest), None)
    if pin is None:
        raise ValueError("expected a verified MM9PDY 1.1.2 application and matching base")
    build = next(b for b in radio.BUILDS if b.name == pin.base)
    layout = layouts.synthetic(pin.base == "nrf-v0.27")
    internal, external = flash if flash is not None else (layout.image, demo_spi.build())
    h = board.boot_harness(app, int_flash=internal, ext_flash=external)
    layouts.attach(h, layout, app)
    h.profile = ("mm9pdy-1.1.2", pin.base, digest, layout.digest)
    device = radio.Radio(h, build, layout, app)

    # All three verified releases retain the base's late loader check. Model
    # a successful synthetic handoff once, before the viewer takes a snapshot.
    # This hook is local to this cold boot. The stock recognizer stays strict.
    def handoff(machine):
        machine.del_breakpoint(build.check_hang)
        return device._skip_check(machine)

    h.add_breakpoint(build.check_hang, handoff)
    device.run(radio.BOOT_STEPS)
    device.check_safe()
    device.run_ms(radio.BOOT_SETTLE_MS)
    device.check_safe()
    for _ in range(60):
        if device.check_skips:
            break
        device.run_ms(100)
        device.check_safe()
    if device.check_skips != 1 or build.check_hang in h.breakpoints:
        raise radio.RadioFault("MM9PDY synthetic loader handoff did not complete")
    return device


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("image", type=Path, help="stock .ufw with --patch, or existing MM9PDY .ufw or app.bin")
    parser.add_argument("--patch", type=Path, help="matching original release .patch.json")
    parser.add_argument("--open-tools", type=Path, help="local Open checkout or ufw.js for updates")
    args = parser.parse_args()
    try:
        guest = read(args.image, args.patch, args.open_tools)
    except (OSError, ValueError) as error:
        raise SystemExit(f"Mini import failed: {error}") from error
    print(f"Verified MM9PDY 1.1.2 {guest.base} in memory ({len(guest.app)} application bytes). "
          "Import only. No guest was started or saved.")


if __name__ == "__main__":
    main()
