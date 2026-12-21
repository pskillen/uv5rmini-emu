"""Generate external flash with synthetic calibration, demo channels and X11 fonts."""
import struct
import tomllib
from pathlib import Path

from . import demo_font
from .board import crc16

SIZE = 0x200000
CODEPLUG = Path(__file__).resolve().parent / "demo_codeplug.toml"

# Settings block (RAM 0x19CC0-0x19CFF, saved in the 0x9000 log): the bytes the TOML may name.
SETTINGS_FIELDS = {
    "squelch": 0x00,
    "savemode": 0x01,
    "backlight": 0x03,
    "dual_watch": 0x04,
    "language": 0x08,
    "scan_mode": 0x0A,
    "display_a": 0x0D,              # CH-MDF, side A: 0 NAME, 1 FREQ, 2 CH
    "display_b": 0x0E,              # CH-MDF, side B
    "channel_mode": 0x1A,          # low nibble side A, high nibble side B; 1 = channel mode
    "keypad_lock": 0x1B,
    "power_on_display": 0x1C,
    "sk1_short": 0x32,
    "key2": 0x33,
    "menu_flags": 0x37,             # bit 0 shows the Reset menu
    "single_watch": 0x38,           # with dual_watch 0: single watch on the watch-mode builds (stock: the DTMF CALL popup centred)
    "theme": 0x1E,                  # Single Watch theme: 0 Amber, 1 Slate, 2 Paper, 3 Signal, 4 Cards, 5 Thread
}
SETTINGS_U16 = {"freq_ranger_low": 0x2C, "freq_ranger_high": 0x2E}

LOG_SECTORS = (0x8000, 0x9000, 0xB000, 0xD000)
CAL = (0xF000, 0x10000)                  # Tier 1 on a radio: never written


def load(path=None):
    """The codeplug dict from a TOML file (default demo_codeplug.toml)."""
    with open(path or CODEPLUG, "rb") as f:
        return tomllib.load(f)


def channels(cp=None):
    """[(RX MHz, TX MHz, name, scan add)] in channel order (CH-001 first)."""
    cp = cp or load()
    return [(c["rx"], c["tx"], c["name"], bool(c.get("scan", False))) for c in cp["channel"]]


def lbcd(mhz):
    """Frequency in 10 Hz units as 4 bytes of little-endian BCD."""
    units = round(float(mhz) * 100000)
    digits = f"{units:08d}"
    return bytes(int(digits[i:i + 2], 16) for i in (6, 4, 2, 0))


def channel(rx, tx, name, scan):
    """A 32-byte channel record: bytes 0x0C-0x13 other than the flags are not
    decoded, and are 0 here; tones 0 (off)."""
    rec = bytearray(32)
    rec[0:4] = lbcd(rx)
    rec[4:8] = lbcd(tx)
    rec[0x0F] = 0x04 if scan else 0
    rec[0x14:0x20] = name.encode("ascii")[:12].ljust(12, b"\0")
    return bytes(rec)


def settings(values):
    s = bytearray(64)
    for name, v in values.items():
        if name in SETTINGS_FIELDS:
            s[SETTINGS_FIELDS[name]] = v
        elif name in SETTINGS_U16:
            off = SETTINGS_U16[name]
            s[off:off + 2] = struct.pack("<H", v)
        else:
            raise KeyError(f"unknown setting {name!r}: demo_spi.SETTINGS_FIELDS lists the known ones")
    return bytes(s)


def put(img, addr, data):
    img[addr:addr + len(data)] = data


def font_8x16(rows):
    """8x16 glyph rows (top first, bit 7 left) in the firmware's layout: 8 columns of page 0 (rows 0-7, bit 0 top)
    then 8 of page 1. The reader shifts each column down one row before drawing, so it is stored one row
    up; display row 0 cannot be lit."""
    out = bytearray(16)
    for x in range(8):
        col = sum(((rows[y] >> (7 - x)) & 1) << y for y in range(16)) >> 1
        out[x], out[8 + x] = col & 0xFF, col >> 8
    return bytes(out)


def font_5x8(rows):
    """5x8 glyph rows in the firmware's layout: 5 column bytes, bit 0 the top row."""
    out = bytearray(8)
    for x in range(5):
        out[x] = sum(((rows[y] >> (7 - x)) & 1) << y for y in range(8))
    return bytes(out)


def calibration(img):
    """Made-up calibration of the documented shape: flat mid values, the trim
    index at its centre. Not any radio's."""
    put(img, 0xF000, bytes([0x40]) * 0xC0)                  # PA bias: 12 rows x 16 points
    put(img, 0xF0C0, bytes([0x20]) * 10)
    put(img, 0xF0D0, bytes([0x20]) * 10)
    put(img, 0xF0E0, bytes([0x20]) * 16)
    put(img, 0xF0F0, bytes([0x20]) * 16)
    put(img, 0xF100, bytes(range(0x30, 0x40)))              # squelch levels
    put(img, 0xF110, bytes(range(0x20, 0x30)))
    cal = bytearray(16)
    cal[1], cal[2], cal[3], cal[4], cal[6] = 0x20, 0x20, 0x08, 0x08, 8   # tone TX levels, AF gains, trim index 8
    put(img, 0xF210, bytes(cal))
    put(img, 0xF230, bytes(21))                             # clone ident: band limits (placeholder)
    put(img, 0xF250, b"DEMO\0\0")                           # model suffix (placeholder)
    put(img, 0xF255, b"0")                                  # region byte


def build(path=None, codeplug=None):
    """The 2 MiB image for a codeplug: a TOML path, a dict of the same shape, or the demo's."""
    cp = codeplug or load(path)
    img = bytearray(b"\xFF" * SIZE)
    for i, ch in enumerate(channels(cp)):
        put(img, i * 0x20, channel(*ch))
    slot = settings(cp.get("settings", {})) + bytes(0x1E)   # 0x60-byte slot: block, padding, CRC over 0x5E
    put(img, 0x9010, slot + struct.pack("<H", crc16(slot)))
    va, vb = cp["vfo"]["a"], cp["vfo"]["b"]
    vfo = channel(va, va, "", False) + channel(vb, vb, "", False)
    put(img, 0x8010, vfo + struct.pack("<H", crc16(vfo)))
    cur = struct.pack("<HHH", cp["current"]["a"] - 1, cp["current"]["b"] - 1, 0) + bytes(8)
    put(img, 0xB020, cur + struct.pack("<H", crc16(cur)))
    put(img, 0xA000, bytes(cp["ani"]))
    calibration(img)
    for c, rows in demo_font.FONT_8X16.items():
        put(img, 0x4B5C0 + 16 * c, font_8x16(rows))
    for c, rows in demo_font.FONT_5X8.items():
        put(img, 0x4BEC0 + 8 * c, font_5x8(rows))
    put(img, 0xC0000, struct.pack(">H", 0x18E3) * (128 * 128))   # boot picture: plain dark grey
    return img
