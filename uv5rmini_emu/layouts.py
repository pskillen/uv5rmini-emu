"""Erased synthetic Mini layouts with locally administered placeholder addresses."""
import hashlib
import struct
from . import board

XIP_BASE = 0x4000
ARG_SPI_BELOW = 4
ARG_CHIPKEY = 12


class Layout:
    """name; image (the 1 MiB SoC image); chipkey (None for the synthetic layout); app (the image's app.bin, None for
    the synthetic); window (bytes the XIP window shows from flash 0x4000, None for the synthetic); vm and plaintext
    ((lo, hi) flash ranges: the VM entry, and every range stored plaintext)."""

    def __init__(self, name, image=None, chipkey=None, app=None, window=None, vm=None, plaintext=()):
        self.name, self.image, self.chipkey, self.app, self.window = name, image, chipkey, app, window
        self.vm, self.plaintext = vm, list(plaintext)
        self.digest = hashlib.sha256(image).hexdigest() if image is not None else name

    def __repr__(self):
        return f"Layout({self.name!r}, vm={self.vm[0]:#x}-{self.vm[1]:#x})"


SYNTHETIC_MAC = bytes.fromhex("020000000001")
SYNTHETIC_BTIF = bytes([board.crc16(SYNTHETIC_MAC) & 0xFF, 0x66, 0x60, 0x00]) + SYNTHETIC_MAC


def vm_item(item, data):
    """One VM record: the 4-byte header {crc8, id[7:0], id[11:8] | len[3:0] << 4, len[11:4]} (crc8: the low byte of
    the data's CRC-16/XMODEM) and the data."""
    n = len(data)
    return bytes([board.crc16(data) & 0xFF, item & 0xFF, item >> 8 | (n & 0xF) << 4, n >> 4]) + bytes(data)


SYNTHETIC_V027_VM = ((104, bytes.fromhex("020000000002")), (92, bytes.fromhex("40fc40fc40fc0000")), (93, bytes(29)))


def _synthetic(vm_items=()):
    ents = {e[0]: e for e in board.APP_DIR_ENTRIES}
    rng = {n: (ents[n][1], ents[n][1] + ents[n][2]) for n in ("VM", "BTIF")}
    image = bytearray(b"\xFF" * board.INT_FLASH_SIZE)
    image[rng["BTIF"][0]:rng["BTIF"][0] + len(SYNTHETIC_BTIF)] = SYNTHETIC_BTIF
    if vm_items:
        vm = b"\x55\xAA\xAA\x55" + b"".join(vm_item(i, d) for i, d in vm_items)
        image[rng["VM"][0]:rng["VM"][0] + len(vm)] = vm
    return Layout("synthetic-v027" if vm_items else "synthetic", image=bytes(image), vm=rng["VM"],
                  plaintext=list(rng.values()))


def sync(h, lay, start=0, end=1 << 32):
    """Show the internal NOR's bytes in the XIP window over the layout's plaintext ranges within [start, end)."""
    flash = h.int_flash.data
    for lo, hi in lay.plaintext:
        a, b = max(lo, start, XIP_BASE), min(hi, end, len(flash), XIP_BASE + board.FLASH_SIZE)
        if a < b:
            h.core.poke(board.FLASH + a - XIP_BASE, bytes(flash[a:b]))


def attach(h, lay, app=None):
    pin = board.CS_INT_FLASH
    h.gpio.regs[pin >> 4][h.gpio.OUT >> 2] |= 1 << (pin & 15)
    if lay.window is not None:
        h.core.poke(board.FLASH, lay.window[:board.FLASH_SIZE])
    h.core.poke(board.FAKE_ARGS + ARG_SPI_BELOW, struct.pack("<I", XIP_BASE))
    h.core.poke(board.FAKE_ARGS + ARG_CHIPKEY, struct.pack("<H", (lay.chipkey or 0) & 0xFFFF))
    if app is not None:
        h.core.poke(board.APP, bytes(app))
    sync(h, lay)
    h.int_flash.guard_id = "layout-mirror-v1"
    h.profile = ("radio-v1", lay.digest)
    h.int_flash.on_write = lambda op, a, b: sync(h, lay, a, b)


def synthetic(v027=False):
    return _synthetic(SYNTHETIC_V027_VM if v027 else ())
