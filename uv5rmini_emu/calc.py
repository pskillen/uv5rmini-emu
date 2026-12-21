"""Check one local CALC installation on a disposable Open UV-5R Mini."""
import argparse
from base64 import b64encode
from hashlib import sha256
from pathlib import Path
from struct import unpack_from
from zlib import crc32

from . import board, calc_slot, keypad, open_import

SIZE = 4192
CRC = 0xB88C36D2
DIGEST = "64e73728b0bd25065261f754910f5a477011db7e9ed1e24dff68bb912bd47406"
ENTRY = b"@xapp 1E 0100 1060 B88C36D2 04 CALC"


def validate(data):
    if (len(data) != SIZE or unpack_from("<4sHHII", data) != (b"MOD1", 1, 210, 0x1E42040, SIZE)
            or unpack_from("<B3xH2xH", data, 32) != (30, 3, 0x100)):
        raise ValueError("expected the CALC 1.0 module for Open v1.0.22, layout 3")
    if crc32(data) != CRC or sha256(data).hexdigest() != DIGEST:
        raise ValueError("unknown CALC build, check the compiler and source versions")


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


def _inventory(h, installed):
    lines = _send(h, b"info")
    shelf = b"@shelf run=01E42000 len=004000 free=" + (b"FB" if installed else b"FF") + b" of=FF "
    if (not lines or not lines[0].startswith(b"@sys ") or b" layout=03 api=000100D2 " not in lines[0]
            or not any(line.startswith(shelf) for line in lines)
            or [line for line in lines if line.startswith(b"@xapp ")] != ([ENTRY] if installed else [])):
        raise RuntimeError("unexpected guest API or app inventory")


def check(app, module, *, launch=False):
    """Send the module through guest UART DMA. Reboot from the resulting NOR."""
    validate(module)
    h = board.boot_harness(app, open_mini=True, uart1_rx=True, calc_install=True)
    _run(h, 3000)
    _inventory(h, False)
    if _send(h, b"ask 0 1 CALC"):
        raise RuntimeError("unexpected install prompt response")
    _run(h, 150)
    _press(h, "MENU", after=200)
    if _send(h, b"state") != [b"@up go"]:
        raise RuntimeError("guest did not approve CALC")
    if _send(h, f"xmod {SIZE:x} {CRC:x}".encode()):
        raise RuntimeError("guest did not begin transfer")
    for offset in range(0, SIZE, 96):
        chunk = module[offset:offset + 96]
        encoded = b64encode(chunk).rstrip(b"=")
        if _send(h, b"d %x %s=%04x" % (offset, encoded, crc32(chunk) & 65535)):
            raise RuntimeError(f"guest did not accept data at {offset}")
    if _send(h, b"end"):
        raise RuntimeError("guest did not finish installation")
    _inventory(h, True)
    if h.ext_flash.data[0x101100:0x101100 + SIZE] != module:
        raise RuntimeError("installed CALC does not match input")

    cold = board.boot_harness(app, open_mini=True, uart1_rx=True, calc_run=launch)
    cold.ext_flash.data[:] = h.ext_flash.data
    _run(cold, 3000)
    _inventory(cold, True)
    if not launch:
        return cold
    _open(cold)
    if tuple(cold.int_flash.writes) != calc_slot.WRITES:
        raise RuntimeError("incomplete CALC run slot")
    for key in ("2", "UP", "3", "MENU"):
        _press(cold, key)
    if _screen(cold) != "42418b15564655d8e3ed4868462e89799826e94cb7bc96c6466499d837ff1b35":
        raise RuntimeError("CALC did not display 5 after 2 + 3")

    again = board.boot_harness(app, open_mini=True, calc_run=True)
    again.ext_flash.data[:] = cold.ext_flash.data
    again.int_flash.restore_cache(cold.int_flash)
    _run(again, 3000)
    _open(again)
    if again.int_flash.writes:
        raise RuntimeError("CALC was rewritten on reboot")
    return again


def _press(h, key, after=240):
    h.keypad.down(key)
    try:
        _run(h, 150)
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


def _play(h):
    from . import viewer

    class Panel(viewer.OpenSession):
        def __init__(self):
            self.h = h
            self.skin = viewer.artwork()
            self.name = f"Open {h.variant} · CALC 1.0 · temporary"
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


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("module", type=Path)
    parser.add_argument("--open-tools", type=Path)
    parser.add_argument("--launch", action="store_true", help="calculate 2 + 3 and relaunch from cache after reboot")
    parser.add_argument("--play", action="store_true", help="run the launch check, then open the calculator panel")
    args = parser.parse_args()
    try:
        if not args.module.is_file():
            raise ValueError("select a local CALC module")
        with args.module.open("rb") as stream:
            module = stream.read(SIZE + 1)
        if args.play:
            print("Installing and checking CALC before opening the panel. This may take a minute.", flush=True)
        cold = check(open_import.read(args.firmware, args.open_tools), module, launch=args.launch or args.play)
        if args.launch or args.play:
            print(f"Open {cold.variant} CALC 1.0 displayed 2 + 3 = 5 and reopened from cache after reboot. "
                  "Temporary check only.")
            if args.play:
                _play(cold)
        else:
            print(f"Open {cold.variant} listed CALC 1.0 after install and cold boot. Temporary check only, app not run.")
    except (ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
