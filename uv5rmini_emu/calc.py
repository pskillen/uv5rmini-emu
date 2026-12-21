"""Install or open verified CALC and ANTENNA modules on an Open UV-5R Mini."""
import argparse
from base64 import b64encode
from contextlib import nullcontext
from typing import NamedTuple
from hashlib import sha256
from pathlib import Path
from struct import unpack_from
from zlib import crc32

from . import board, calc_slot, keypad, open_import


class Release(NamedTuple):
    version: int
    size: int
    crc: int
    digest: str
    name: str = "CALC"
    ident: int = 30

    @property
    def sectors(self):
        return 2 + (self.size + 4095) // 4096

    @property
    def entry(self):
        return f"@xapp {self.ident:02X} {self.version:04X} {self.size:04X} {self.crc:08X} {self.sectors:02X} {self.name}".encode()

    @property
    def label(self):
        return f"{self.name} {self.version >> 8}.{self.version & 255}"


RELEASES = (
    Release(0x100, 4192, 0xB88C36D2, "64e73728b0bd25065261f754910f5a477011db7e9ed1e24dff68bb912bd47406"),
    Release(0x101, 4172, 0xE06E9A8E, "8e10520e73590de8e86cefdc3e878fcb0cc7f8d84db649b9312fdff4a2cb2c79"),
    Release(0x101, 1212, 0x6A3276CA, "2d836dcc91b292707260ec253f6413aa3f8820c723302054a05debb3a44806d0",
            "ANTENNA", 22),
)
# The two upstream releases have different help text. Compare the guest LCD.
HELP = {
    0x100: "2c21b436368d507c7270e0791af698b8692994bd5dbb1d3092ee60d1db77973c",
    0x101: "97d0b6ab9b77dbf5f2dde47ddf4cdc6a3bc1e1695ad5b4884179622380c7de13",
}
SHELF_START, SHELF_END = 0x100000, 0x10C000
EMPTY = bytes(board.erased(SHELF_END - SHELF_START))
# Unmodified v1.0.22 marker sector and the two possible inactive allocation
# tails. SHELF_Remove erases the header and data sectors, leaving sector 2.
MARKER = "bc6e43e970d3efde2d88a5b6942ecf5679fb2eb595bcbdfda861d97cf363077a"
RETIRED = (
    "aade326fb29ad5b32df951ffc46f3904650d56bea8743ae607daea59564987e2",
    "b98ea179f7495605b62a33f7c0e4e8159879fbfea76661fa786d10e55c1dd03f",
)


def validate(data):
    release = next((r for r in RELEASES if len(data) == r.size), None)
    if (not release or unpack_from("<4sHHII", data) != (b"MOD1", 1, 210, 0x1E42040, release.size)
            or unpack_from("<B3xH2xH", data, 32) != (release.ident, 3, release.version)):
        raise ValueError("expected a supported CALC or ANTENNA module for Open v1.0.22, layout 3")
    if crc32(data) != release.crc or sha256(data).hexdigest() != release.digest:
        raise ValueError("unknown app build, check the compiler and source versions")
    return release


def records(shelf):
    """Parse the bounded, guest-owned allocations, including inactive tails."""
    if shelf == EMPTY:
        return {}
    if len(shelf) != len(EMPTY) or sha256(shelf[:4096]).hexdigest() != MARKER:
        raise ValueError("unrecognized or damaged app shelf")
    active = {}
    offset = 4096
    while offset < len(shelf):
        sector = shelf[offset:offset + 4096]
        if sector == EMPTY[:4096] or sha256(sector).hexdigest() in RETIRED:
            offset += 4096
            continue
        size = unpack_from("<I", sector, 4)[0]
        release = validate(shelf[offset + 256:offset + 256 + size])
        length = release.sectors * 4096
        unit = shelf[offset:offset + length]
        header = (b"XAP1", size, release.crc, release.ident, 12, release.sectors, 0, release.version,
                  3, 1, 210, release.name.encode().ljust(16, b"\0"), crc32(unit[:40]))
        if (release.name in active or len(unit) != length
                or unpack_from("<4sIIBBBBHHHH16sI", unit) != header
                or unit[44:256] != EMPTY[:212] or unit[256 + size:] != EMPTY[:length - 256 - size]):
            raise ValueError("unexpected app shelf record")
        active[release.name] = release, SHELF_START + offset
        offset += length
    return active


def apps(external):
    if len(external) != board.EXT_FLASH_SIZE or external.count(255, SHELF_END) != len(external) - SHELF_END:
        raise ValueError("unexpected external app storage")
    return records(external[SHELF_START:SHELF_END])


def installed(shelf):
    return records(shelf).get("CALC")


def inventory(external):
    return apps(external).get("CALC")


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


def _inventory(h, releases):
    free = 255 - sum(r.sectors for r in releases)
    lines = _send(h, b"info")
    shelf = b"@shelf run=01E42000 len=004000 free=" + b"%02X" % free + b" of=FF "
    if (not lines or not lines[0].startswith(b"@sys ") or b" layout=03 api=000100D2 " not in lines[0]
            or len([line for line in lines if line.startswith(b"@shelf")]) != 1
            or not any(line.startswith(shelf) for line in lines)
            or sorted(line for line in lines if line.startswith(b"@xapp")) != sorted(r.entry for r in releases)):
        raise RuntimeError("unexpected guest API or app inventory")


def _manage(app, module, external, current, name, target):
    h = board.boot_harness(app, open_mini=True, uart1_rx=True, calc_install=True)
    if external is not None:
        h.ext_flash.data[:] = external
    chip = h.ext_flash
    release = target or current[name][0]
    chip.prepare(current, release.name, target)
    _run(h, 3000)
    _inventory(h, [r for r, _ in current.values()])
    if _send(h, b"ask 0 1 " + (b"" if target else b"DELETE ") + release.name.encode()):
        raise RuntimeError("unexpected prompt response")
    _run(h, 150)
    _press(h, "MENU", after=200)
    if _send(h, b"state") != [b"@up go"]:
        raise RuntimeError("guest did not approve app operation")
    if target:
        _transfer(h, module, target)
        current[target.name] = target, chip.destination
    else:
        if _send(h, b"xrm %02X" % release.ident):
            raise RuntimeError("guest did not remove app")
        del current[release.name]
    _inventory(h, [r for r, _ in current.values()])
    if not chip.finished() or apps(chip.data) != current:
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


def check(app, module, *, launch=False, external=None, remove=False, update=False, name="CALC"):
    """Manage a verified app through the guest, then verify a fresh boot before saving."""
    current = apps(external) if external is not None else {}
    old = current.get(name)
    target = validate(module) if module is not None else None
    if target and target.name != name:
        raise ValueError("select the matching --app for this module")
    if remove:
        if module is not None or update or launch or not old:
            raise ValueError("removal requires an installed app and no module or launch")
    elif update:
        if not old or module is None or target.version <= old[0].version:
            raise ValueError("update requires an installed app and a newer verified module")
    elif module is not None and old:
        raise ValueError("app already installed, use --update or omit the module to reopen")
    elif module is None and not old:
        raise ValueError("app not installed, supply the app module file")
    if remove or module is not None:
        external = _manage(app, module, external, current, name, target)
    cold = board.boot_harness(app, open_mini=True, uart1_rx=True, calc_run=tuple(current) if launch else False)
    cold.ext_flash.data[:] = external
    _run(cold, 3000)
    _inventory(cold, [r for r, _ in current.values()])
    if not launch:
        return cold
    _open(cold, name, current)
    initial = _screen(cold)
    cold.int_flash.check_close()
    if name == "ANTENNA":
        for key in "145500":
            _press(cold, key)
        if _screen(cold) != "f16de6b54ea863481167037416ae24c480d50405b965445bfcd0fc2d43ea15ca":
            raise RuntimeError("unexpected ANTENNA result at 145.500 MHz")
    else:
        _calculate(cold, current[name][0])

    again = board.boot_harness(app, open_mini=True, calc_run=tuple(current))
    again.ext_flash.data[:] = cold.ext_flash.data
    again.int_flash.restore_cache(cold.int_flash)
    _run(again, 3000)
    _open(again, name, current)
    if again.int_flash.writes or _screen(again) != initial:
        raise RuntimeError("app did not reopen unchanged from cache")
    return again


def _calculate(cold, release):
    for key in ("2", "UP", "3", "MENU"):
        _press(cold, key)
    if _screen(cold) != "42418b15564655d8e3ed4868462e89799826e94cb7bc96c6466499d837ff1b35":
        raise RuntimeError("CALC did not display 5 after 2 + 3")

    _press(cold, "SK2", hold=850, after=300)
    if _screen(cold) != HELP[release.version]:
        raise RuntimeError("unexpected CALC key help for the installed version")


def _press(h, key, after=240, hold=150):
    h.keypad.down(key)
    try:
        _run(h, hold)
    finally:
        h.keypad.up()
    _run(h, after)


def _screen(h):
    return sha256(b"".join(h.lcd.rgb())).hexdigest()


def _open(h, name, current):
    # Open lists these two shelf entries in ascending app ID order.
    index = sorted(current).index(name)
    for key in ("MENU", "DOWN", "DOWN", "DOWN", "MENU", *(("DOWN",) * (3 + index)), "MENU"):
        _press(h, key)
    _run(h, 800)
    if name == "CALC" and _screen(h) != "243dd5d818760958766ec5f3c163cad2b234df02c91ae172dd3c645c239a467f":
        raise RuntimeError("expected the CALC screen with a zero")


def _play(h, name, selected="CALC"):
    from . import viewer

    class Panel(viewer.OpenSession):
        def __init__(self):
            self.h = h
            self.skin = viewer.artwork()
            self.name = f"Open {h.variant} · {apps(h.ext_flash.data)[selected][0].label} · {name or 'temporary'}"
            self.reason = ""
            self.initial = h.snapshot()
            self.opening_xip = h.core.peek(calc_slot.XIP, h.int_flash.end - calc_slot.START)

        def reset(self):
            self.close()
            if self._safe():
                # Loading another app changed the mapped code image. Restore
                # just the session's cache window before CPU image validation.
                self.h.core.poke(calc_slot.XIP, self.opening_xip)
                self.h.restore(self.initial)
                self.h.int_flash.check_close()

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
    parser.add_argument("--app", choices=("calc", "antenna"), default="calc")
    parser.add_argument("--radio", help="install on or reopen a named Open radio")
    parser.add_argument("--open-tools", type=Path)
    parser.add_argument("--launch", action="store_true", help="check the app and relaunch from cache after reboot")
    parser.add_argument("--play", action="store_true", help="run the launch check, then open the app panel")
    change = parser.add_mutually_exclusive_group()
    change.add_argument("--remove", action="store_true", help="remove the selected app from a named radio")
    change.add_argument("--update", action="store_true", help="replace CALC with a newer verified version")
    args = parser.parse_intermixed_args()
    name = args.app.upper()
    if (args.remove or args.update) and args.radio is None:
        parser.error("removing or updating an app requires --radio")
    try:
        module = None
        if args.module is not None:
            if not args.module.is_file():
                raise ValueError("select a local app module")
            with args.module.open("rb") as stream:
                module = stream.read(max(r.size for r in RELEASES) + 1)
        elif args.radio is None:
            parser.error("supply a module or --radio")
        app = open_import.read(args.firmware, args.open_tools)
        session = nullcontext()
        if args.radio is not None:
            from .saved import open_radio
            session = open_radio(args.radio, "open", app)
        with session as store:
            if args.play:
                print("Checking app before opening the panel. This may take a minute.", flush=True)
            launch = args.launch or args.play
            cold = check(app, module, launch=launch, external=store.flash[1] if store else None,
                         remove=args.remove, update=args.update, name=name)
            if args.play:
                _play(cold, args.radio, name)
            if store:
                store.commit_board(cold)
        if args.remove:
            print(f"Open {cold.variant} removed {name} from {args.radio}. Cold boot confirmed removal.")
            return
        result = "displayed 2 + 3 = 5 and reopened from cache after reboot" if launch else "listed after cold boot"
        if launch and name == "ANTENNA":
            result = "displayed 145.500 MHz and reopened from cache after reboot"
        print(f"Open {cold.variant} {apps(cold.ext_flash.data)[name][0].label} {result}.", f"Radio {args.radio}." if store else "Temporary check only.")
    except (ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
