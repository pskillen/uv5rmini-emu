"""Install or open the verified CALC module on an Open UV-5R Mini."""
import argparse
from base64 import b64encode
from contextlib import nullcontext
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from struct import unpack_from
from zlib import crc32

from . import board, calc_slot, keypad, open_import


@dataclass(frozen=True)
class Release:
    version: int
    size: int
    crc: int
    digest: str

    @property
    def entry(self):
        return f"@xapp 1E {self.version:04X} {self.size:04X} {self.crc:08X} 04 CALC".encode()

    @property
    def label(self):
        return f"CALC {self.version >> 8}.{self.version & 255}"


RELEASES = (
    Release(0x100, 4192, 0xB88C36D2, "64e73728b0bd25065261f754910f5a477011db7e9ed1e24dff68bb912bd47406"),
    Release(0x101, 4172, 0xE06E9A8E, "8e10520e73590de8e86cefdc3e878fcb0cc7f8d84db649b9312fdff4a2cb2c79"),
)
# The two upstream releases have different help text. Compare the guest LCD.
HELP = {
    0x100: "2c21b436368d507c7270e0791af698b8692994bd5dbb1d3092ee60d1db77973c",
    0x101: "97d0b6ab9b77dbf5f2dde47ddf4cdc6a3bc1e1695ad5b4884179622380c7de13",
}
SHELF_START, SHELF_END = 0x100000, 0x109000
EMPTY = bytes(board.erased(SHELF_END - SHELF_START))
# Unmodified v1.0.22 marker sector and the two possible inactive allocation
# tails. SHELF_Remove erases the header and data sectors, leaving sector 2.
MARKER = "bc6e43e970d3efde2d88a5b6942ecf5679fb2eb595bcbdfda861d97cf363077a"
RETIRED = (
    "872fbbd72ceebcc894bb8187f18209735168d5baf92cf1b125f0d56b5c2bf437",
    "9f4c80f530aa01ff3e9109955ef57d299e12e4175f3c0ff0cb383b62a5ca5f76",
)


def validate(data):
    release = next((r for r in RELEASES if len(data) == r.size), None)
    if (not release or unpack_from("<4sHHII", data) != (b"MOD1", 1, 210, 0x1E42040, release.size)
            or unpack_from("<B3xH2xH", data, 32) != (30, 3, release.version)):
        raise ValueError("expected a supported CALC module for Open v1.0.22, layout 3")
    if crc32(data) != release.crc or sha256(data).hexdigest() != release.digest:
        raise ValueError("unknown CALC build, check the compiler and source versions")
    return release


def installed(shelf):
    """Return the one live (release, address), or None after verified removal."""
    if shelf == EMPTY:
        return None
    if len(shelf) != len(EMPTY) or sha256(shelf[:4096]).hexdigest() != MARKER:
        raise ValueError("unrecognized or damaged CALC shelf")
    active = None
    for offset in (0x1000, 0x5000):
        unit = shelf[offset:offset + 0x4000]
        if unit == EMPTY[:0x4000] or sha256(unit).hexdigest() in RETIRED:
            continue
        # Validate the guest's ShelfHead_t and every byte outside the module.
        size = unpack_from("<I", unit, 4)[0]
        release = validate(unit[256:256 + size])
        header = (b"XAP1", release.size, release.crc, 30, 12, 4, 0, release.version,
                  3, 1, 210, b"CALC".ljust(16, b"\0"), crc32(unit[:40]))
        if (active or unpack_from("<4sIIBBBBHHHH16sI", unit) != header
                or unit[44:256] != EMPTY[:212] or unit[256 + size:] != EMPTY[:len(unit) - 256 - size]):
            raise ValueError("unexpected CALC shelf record")
        active = release, SHELF_START + offset
    return active


def inventory(external):
    if len(external) != board.EXT_FLASH_SIZE or external.count(255, SHELF_END) != len(external) - SHELF_END:
        raise ValueError("unexpected external app storage")
    return installed(external[SHELF_START:SHELF_END])


def has_calc(external):
    return inventory(external) is not None


def _run(h, ms):
    end = h.now + ms * keypad.MS
    while h.now < end:
        before = h.now
        _, reason = h.run(480000, until=min(end, before + 480000))
        if reason not in ("time", "steps") or h.now <= before:
            raise RuntimeError(f"guest stopped at {h.pc:#x} ({reason})")
        internal = h.int_flash
        if (h.rf.tx_writes or internal.denied or h.ext_flash.denied
                or (internal.writes and not isinstance(internal, calc_slot.Slot))):
            raise RuntimeError(f"blocked transmit or flash operation at {h.pc:#x}")


def _send(h, command):
    uart = h.uarts[1]
    uart.tx.clear()
    uart.receive(b"!up " + command + b"\r\n", 115200)
    for _ in range(1500 if command == b"end" else 100):
        _run(h, 10)
        reply = bytes(uart.tx)
        if uart.lost or len(reply) >= uart.MAX_TX or b"@err" in reply:
            raise RuntimeError("guest refused or lost an updater command")
        if reply.endswith(b"\r\n"):
            lines = reply.splitlines()
            if lines and lines[-1] == b"@ok":
                if lines.count(b"@ok") != 1:
                    raise RuntimeError("duplicate updater response")
                return lines[:-1]
    raise RuntimeError("no complete reply from Open updater")


def _inventory(h, release):
    lines = _send(h, b"info")
    shelf = b"@shelf run=01E42000 len=004000 free=" + (b"FB" if release else b"FF") + b" of=FF "
    if (not lines or not lines[0].startswith(b"@sys ") or b" layout=03 api=000100D2 " not in lines[0]
            or len([line for line in lines if line.startswith(b"@shelf")]) != 1
            or not any(line.startswith(shelf) for line in lines)
            or [line for line in lines if line.startswith(b"@xapp")] != ([release.entry] if release else [])):
        raise RuntimeError("unexpected guest API or app inventory")


def _manage(app, module, external, old):
    target = validate(module) if module is not None else None
    h = board.boot_harness(app, open_mini=True, uart1_rx=True, calc_install=True)
    if external is not None:
        h.ext_flash.data[:] = external
    chip = h.ext_flash
    chip.prepare(old[1] if old else None, target.size if target else None)
    _run(h, 3000)
    _inventory(h, old[0] if old else None)
    if _send(h, b"ask 0 1 CALC" if target else b"ask 0 1 DELETE CALC"):
        raise RuntimeError("unexpected prompt response")
    _run(h, 150)
    _press(h, "MENU", after=200)
    if _send(h, b"state") != [b"@up go"]:
        raise RuntimeError("guest did not approve CALC operation")
    if target:
        _transfer(h, module, target)
    elif _send(h, b"xrm 1E"):
        raise RuntimeError("guest did not remove CALC")
    _inventory(h, target)
    if not chip.finished() or inventory(chip.data) != ((target, chip.destination) if target else None):
        raise RuntimeError("unexpected guest shelf transaction")
    return chip.data


def _transfer(h, module, target):
    if _send(h, f"xmod {target.size:x} {target.crc:x}".encode()):
        raise RuntimeError("guest did not begin transfer")
    for offset in range(0, target.size, 96):
        chunk = module[offset:offset + 96]
        encoded = b64encode(chunk).rstrip(b"=")
        if _send(h, b"d %x %s=%04x" % (offset, encoded, crc32(chunk) & 65535)):
            raise RuntimeError(f"guest did not accept data at {offset}")
    if _send(h, b"end"):
        raise RuntimeError("guest did not finish installation")


def check(app, module, *, launch=False, external=None, remove=False, update=False):
    """Manage CALC through the guest, then verify a fresh boot before saving."""
    old = inventory(external) if external is not None else None
    if remove:
        if module is not None or update or launch or not old:
            raise ValueError("removal requires an installed CALC and no module or launch")
    elif update:
        if not old or module is None or validate(module).version <= old[0].version:
            raise ValueError("update requires an installed CALC and a newer verified module")
    elif module is not None and old:
        raise ValueError("CALC already installed, use --update or omit the module to reopen")
    elif module is None and not old:
        raise ValueError("CALC not installed, supply the CALC module file")
    if remove or module is not None:
        external = _manage(app, module, external, old)
    current = inventory(external)
    cold = board.boot_harness(app, open_mini=True, uart1_rx=True, calc_run=launch)
    cold.ext_flash.data[:] = external
    _run(cold, 3000)
    _inventory(cold, current[0] if current else None)
    if not launch:
        return cold
    _open(cold)
    if tuple(cold.int_flash.writes) != calc_slot.WRITES:
        raise RuntimeError("incomplete CALC run slot")
    for key in ("2", "UP", "3", "MENU"):
        _press(cold, key)
    if _screen(cold) != "42418b15564655d8e3ed4868462e89799826e94cb7bc96c6466499d837ff1b35":
        raise RuntimeError("CALC did not display 5 after 2 + 3")

    _press(cold, "SK2", hold=850, after=300)
    if _screen(cold) != HELP[current[0].version]:
        raise RuntimeError("unexpected CALC key help for the installed version")

    again = board.boot_harness(app, open_mini=True, calc_run=True)
    again.ext_flash.data[:] = cold.ext_flash.data
    again.int_flash.restore_cache(cold.int_flash)
    _run(again, 3000)
    _open(again)
    if again.int_flash.writes:
        raise RuntimeError("CALC was rewritten on reboot")
    return again


def _press(h, key, after=240, hold=150):
    h.keypad.down(key)
    try:
        _run(h, hold)
    finally:
        h.keypad.up()
    _run(h, after)


def _screen(h):
    return sha256(b"".join(h.lcd.rgb())).hexdigest()


def _open(h):
    # MENU > APPS > CALC on the two pinned builds with a single shelf app.
    for key in ("MENU", "DOWN", "DOWN", "DOWN", "MENU", "DOWN", "DOWN", "DOWN", "MENU"):
        _press(h, key)
    _run(h, 800)
    if _screen(h) != "243dd5d818760958766ec5f3c163cad2b234df02c91ae172dd3c645c239a467f":
        raise RuntimeError("expected the CALC screen with a zero")


def _play(h, name):
    from . import viewer

    class Panel(viewer.OpenSession):
        def __init__(self):
            self.h = h
            self.skin = viewer.artwork()
            self.name = f"Open {h.variant} · {inventory(h.ext_flash.data)[0].label} · {name or 'temporary'}"
            self.reason = ""
            self.initial = h.snapshot()

        def reset(self):
            self.close()
            if self._safe():
                self.h.restore(self.initial)

    panel = Panel()
    try:
        viewer.viewer_gtk.show(panel)
    finally:
        panel.close()
    if panel.stopped or not panel._safe():
        raise RuntimeError("radio stopped, previous save retained")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("module", type=Path, nargs="?", help="required for installation and updates")
    parser.add_argument("--radio", help="install on or reopen a named Open radio")
    parser.add_argument("--open-tools", type=Path)
    parser.add_argument("--launch", action="store_true", help="calculate 2 + 3 and relaunch from cache after reboot")
    parser.add_argument("--play", action="store_true", help="run the launch check, then open the calculator panel")
    change = parser.add_mutually_exclusive_group()
    change.add_argument("--remove", action="store_true", help="remove CALC from a named radio")
    change.add_argument("--update", action="store_true", help="replace CALC with a newer verified version")
    args = parser.parse_intermixed_args()
    if (args.remove or args.update) and args.radio is None:
        parser.error("removing or updating CALC requires --radio")
    try:
        module = None
        if args.module is not None:
            if not args.module.is_file():
                raise ValueError("select a local CALC module")
            with args.module.open("rb") as stream:
                module = stream.read(max(r.size for r in RELEASES) + 1)
            validate(module)
        elif args.radio is None:
            parser.error("supply a module or --radio")
        app = open_import.read(args.firmware, args.open_tools)
        session = nullcontext()
        if args.radio is not None:
            from .saved import open_radio
            session = open_radio(args.radio, "open", app)
        with session as store:
            if args.play:
                print("Checking CALC before opening the panel. This may take a minute.", flush=True)
            launch = args.launch or args.play
            cold = check(app, module, launch=launch, external=store.flash[1] if store else None,
                         remove=args.remove, update=args.update)
            if args.play:
                _play(cold, args.radio)
            if store:
                store.commit_board(cold)
        if args.remove:
            print(f"Open {cold.variant} removed CALC from {args.radio}. Cold boot confirmed an empty inventory.")
            return
        result = "displayed 2 + 3 = 5 and reopened from cache after reboot" if launch else "listed after cold boot"
        print(f"Open {cold.variant} {inventory(cold.ext_flash.data)[0].label} {result}.", f"Radio {args.radio}." if store else "Temporary check only.")
    except (ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
