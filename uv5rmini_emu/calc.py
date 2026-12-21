"""Check one local CALC installation on a disposable Open UV-5R Mini."""
import argparse
from base64 import b64encode
from hashlib import sha256
from pathlib import Path
from struct import unpack_from
from zlib import crc32

from . import board, keypad, open_import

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
        if h.rf.tx_writes or h.int_flash.denied or h.int_flash.writes or h.ext_flash.denied:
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


def check(app, module):
    """Send the module through guest UART DMA. Reboot from the resulting NOR."""
    validate(module)
    h = board.boot_harness(app, open_mini=True, uart1_rx=True, calc_install=True)
    _run(h, 3000)
    _inventory(h, False)
    if _send(h, b"ask 0 1 CALC"):
        raise RuntimeError("unexpected install prompt response")
    _run(h, 150)
    h.keypad.down("MENU")
    try:
        _run(h, 150)
    finally:
        h.keypad.up()
    _run(h, 200)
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

    cold = board.boot_harness(app, open_mini=True, uart1_rx=True)
    cold.ext_flash.data[:] = h.ext_flash.data
    _run(cold, 3000)
    _inventory(cold, True)
    return cold


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("firmware", type=Path)
    parser.add_argument("module", type=Path)
    parser.add_argument("--open-tools", type=Path)
    args = parser.parse_args()
    try:
        if not args.module.is_file():
            raise ValueError("select a local CALC module")
        with args.module.open("rb") as stream:
            module = stream.read(SIZE + 1)
        cold = check(open_import.read(args.firmware, args.open_tools), module)
    except (ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))
    print(f"Open {cold.variant} listed CALC 1.0 after install and cold boot. Temporary check only, app not run.")


if __name__ == "__main__":
    main()
