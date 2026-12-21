"""Stock Mini profile. Only boot() admits user-supplied firmware."""
import contextlib
import hashlib
from pathlib import Path
import struct

from . import board, demo_spi, keypad, layouts, shared_model as models

SNAP_VERSION = 4                       # bump when the snapshot layout changes
BOOT_STEPS = 90_000_000                # the UI task first runs at about 84.4 M steps on erased VM
BOOT_SETTLE_MS = 300
TAP_HOLD_MS = 150                      # the scan debounces over three 10 ms runs
TAP_SETTLE_MS = 300
LONG_PRESS_MS = 1200                   # a long press is 100 runs of the 10 ms UI task

# Stock RAM
UI_STATE = 0x1A39D                     # 0 idle, 1 menu, 3 scan, ...
TX_FLAG = 0x1A39C
MENU_DEPTH, MENU_INDEX, MENU_ROW = 0x19C65, 0x19C66, 0x19C6B
EDITOR_KIND = 0x1A39F                  # 0 list, 1 option list, 4 ANI digits, 5 text, 6 frequency, 8 range, 10 info
SCAN_STATE, SCAN_TIMER = 0x19A9C, 0x198A4    # SCAN_TIMER is v0.04's (Build.scan_timer)
ACTIVE_SIDE = 0x1AFB6
CHANNEL_A, CHANNEL_B = 0x1AFBC, 0x1AFC0    # remembered channel per side (0-based)
SHOWN_CHANNEL = 0x1AFD8                # the channel shown or scanned on the active side

FB, FB_STRIDE = 0x10104, 0x100         # framebuffer: fb[x * 2 + y * 0x100], RGB565
SELECT_BG = 0xF2C1                     # the menu's selection bar

# Text functions (v0.04's addresses; each build's are in BUILDS): entry -> (font, how to read colours). Arguments:
# r0 = y, r1 = x, r2 = string.
TEXT16 = 0x1E3EE56                     # (y, x, str, bg, [sp] fg, [sp+4] gap)
TEXT16_ESC = 0x1E41B42                 # (y, x, str, fg, [sp] bg); escape 08 toggles inverse
TEXT5X8 = 0x1E3F3C4                    # (y, x, str, n, [sp] fg), 6-px pitch
TEXT_FNS = {TEXT16: "16", TEXT16_ESC: "16", TEXT5X8: "5x8"}

CHECK_HANG, CHECK_PASS = 0x1E596E6, 0x1E596E8

# External flash at or above this is protected (calibration 0xF000-0xFFFF, then fonts and the boot picture);
# internal flash writes must stay inside the VM area: the synthetic layout's here, a dump layout's
# from its own directory (Radio.layout.vm).
EXT_PROTECTED = 0xF000
INT_VM = (0x95000, 0xFD000)

SYSCFG_READ, SYSCFG_WRITE = 0x1E20086, 0x1E20152   # (item, buf, len): the SDK's settings store, the same address
                                                   # in both builds
VOLUME_ITEM, VOLUME = 86, 0x1A404                  # VM item 86, the saved volume (1 byte), and its RAM copy, from
                                                   # which the app re-saves the item (same RAM in both builds)


class Build:
    """Address metadata for trusted integrations. Only identify() admits stock images. The version sits at
    `version_at` (an app.bin offset) in exactly one build; patches leave it in place."""

    def __init__(self, name, version_at, version, text16, text16_esc, text5x8, check_hang, scan_timer):
        self.name, self.version_at, self.version = name, version_at, version
        self.text16, self.text16_esc, self.text5x8 = text16, text16_esc, text5x8
        self.text_fns = {text16: "16", text16_esc: "16", text5x8: "5x8"}
        self.check_hang, self.check_pass = check_hang, check_hang + 2
        self.scan_timer = scan_timer

    def __repr__(self):
        return f"Build({self.name!r})"


BUILDS = (
    Build("nrfb-v0.04", 0x65694, b"V0.04", TEXT16, TEXT16_ESC, TEXT5X8, CHECK_HANG, 0x198A4),
    Build("nrf-v0.27", 0x65444, b"V0.27", 0x1E3EE58, 0x1E41B74, 0x1E3F3C6, 0x1E59496, 0x198A0),
    Build("nrfb-v0.05", 0x656C4, b"V0.05", TEXT16, TEXT16_ESC, TEXT5X8, 0x1E59714, 0x198A4),
)



class RadioFault(AssertionError):
    """The guest stopped (a fault the models cannot take, a run that does not advance). A test failure."""


class UnsafeAction(AssertionError):
    """The firmware transmitted or wrote protected flash. A test failure."""


def decode(raw):
    """A 16-px string as (text, width in pixels): ASCII 8 px, GB2312 pairs 16 px (decoded), escapes 02/06/07 n
    (icons, circled numbers) 16 px and left out of the text, 08 (inverse) nothing."""
    out, w, i = [], 0, 0
    while i < len(raw):
        b = raw[i]
        if b in (0x02, 0x06, 0x07) and i + 1 < len(raw):
            w += 16
            i += 2
        elif b == 0x08:
            i += 1
        elif b >= 0xA1 and i + 1 < len(raw):
            try:
                out.append(raw[i:i + 2].decode("gb2312"))
            except UnicodeDecodeError:
                out.append("?")
            w += 16
            i += 2
        else:
            out.append(chr(b) if 0x20 <= b < 0x7F else "?")
            w += 8
            i += 1
    return "".join(out), w


class Text:
    """One text call on the screen: position, size, the string as drawn (raw) and as text (escapes left out,
    surrounding spaces stripped), colours and font ("16" or "5x8")."""

    __slots__ = ("x", "y", "w", "h", "raw", "text", "fg", "bg", "font", "sig")

    def __init__(self, x, y, w, h, raw, text, fg, bg, font):
        self.x, self.y, self.w, self.h = x, y, w, h
        self.raw, self.text, self.fg, self.bg, self.font = raw, text, fg, bg, font
        self.sig = None

    @property
    def box(self):
        return self.x, self.y, self.x + self.w - 1, self.y + self.h - 1

    def overlaps(self, o):
        return self.x < o.x + o.w and o.x < self.x + self.w and self.y < o.y + o.h and o.y < self.y + self.h

    def inside(self, box):
        x0, y0, x1, y1 = box
        return x0 <= self.x and y0 <= self.y and self.x + self.w - 1 <= x1 and self.y + self.h - 1 <= y1

    def __repr__(self):
        return f"Text({self.x}, {self.y}, {self.text!r}, fg={self.fg:#06x}, bg={self.bg:#06x})"

    def state(self):
        return tuple(getattr(self, k) for k in self.__slots__)

    @classmethod
    def from_state(cls, st):
        t = cls(*st[:9])
        t.sig = st[9]
        return t


class Screen:
    """What the panel shows: 128 x 128 RGB565 pixels (frame[y * 128 + x]) and the text on it."""

    W = H = 128

    def __init__(self, frame, items):
        self.frame = list(frame)
        self.items = sorted(items, key=lambda t: (t.y, t.x))

    # pixels
    def px(self, x, y):
        return self.frame[y * self.W + x]

    def diff(self, other):
        """[(x, y)] where the two screens' pixels differ."""
        return [(i % self.W, i // self.W) for i, (a, b) in enumerate(zip(self.frame, other.frame)) if a != b]

    def region_differs(self, box, other):
        """box = (x0, y0, x1, y1), inclusive."""
        x0, y0, x1, y1 = box
        return any(self.frame[y * self.W + x0:y * self.W + x1 + 1] != other.frame[y * self.W + x0:y * self.W + x1 + 1]
                   for y in range(y0, y1 + 1))

    def png(self, scale=3):
        lcd = models.Lcd()
        lcd.frame = self.frame
        return lcd.png(scale)

    def save(self, path, scale=3):
        Path(path).write_bytes(self.png(scale))

    def digest(self):
        """SHA-256 of the pixels."""
        return hashlib.sha256(struct.pack(f"<{len(self.frame)}H", *self.frame)).hexdigest()

    # text
    def lines(self):
        """[(y, text)]: the text calls on each row, left to right, joined by single spaces."""
        rows = {}
        for t in self.items:
            if t.text:
                rows.setdefault(t.y, []).append(t.text)
        return [(y, " ".join(parts)) for y, parts in sorted(rows.items())]

    def text(self):
        return "\n".join(s for _, s in self.lines())

    def has(self, s):
        return any(s in t.text for t in self.items)

    def find(self, s):
        """The first text call (top to bottom) whose text contains s, or None."""
        return next((t for t in self.items if s in t.text), None)

    def texts(self, box=None):
        """The texts (strings) of the calls inside box, top to bottom."""
        return [t.text for t in self.items if box is None or t.inside(box)]

    def selected(self):
        """The texts drawn on the menu's selection bar."""
        return [t.text for t in self.items if t.bg == SELECT_BG]


class TextLayer:
    """Records the app's text calls (TEXT_FNS) and keeps those still on the screen."""

    def __init__(self, h, build=None):
        self.h = h
        self.build = build or BUILDS[0]
        self.fns = self.build.text_fns
        self.items = []
        self.pending = {}            # return address -> [Text], waiting for the call to finish drawing
        for addr in self.fns:
            h.add_breakpoint(addr, self._enter)

    def _word(self, addr):
        return int.from_bytes(self.h.dma_read(addr, 4), "little")

    def _string(self, addr, n=48):
        raw = self.h.dma_read(addr, n)
        return raw.split(b"\0")[0]

    def _enter(self, h):
        c = h.core
        fn = c.pc
        y, x, s, r3 = (c.get_reg(f"r{i}") for i in range(4))
        sp0 = self._word(c.get_reg("sp")) & 0xFFFF
        try:
            raw = self._string(s)
        except ValueError:
            return True
        if fn == self.build.text5x8:
            raw = raw[:r3] if 0 < r3 < len(raw) else raw
            text, w, hgt, fg, bg = raw.decode("ascii", "replace"), 6 * len(raw), 8, sp0, None
        else:
            text, w = decode(raw)
            hgt = 16
            fg, bg = (sp0, r3 & 0xFFFF) if fn == self.build.text16 else (r3 & 0xFFFF, sp0)
        t = Text(x, y, w, hgt, bytes(raw), text.strip(), fg, bg if bg is not None else 0, self.fns[fn])
        self.items = [o for o in self.items if not o.overlaps(t)]
        self.items.append(t)
        ret = c.get_reg("rets") & ~1
        if ret not in self.pending:
            self.pending[ret] = []
            if ret not in h.breakpoints:
                h.add_breakpoint(ret, self._leave)
        self.pending[ret].append(t)
        return True

    def _leave(self, h):
        ret = h.core.pc
        for t in self.pending.pop(ret, []):
            t.sig = self._pixels(t)
        if ret not in self.fns:
            h.del_breakpoint(ret)
        return True

    def _pixels(self, t):
        x0, y0 = max(0, t.x), max(0, t.y)
        x1, y1 = min(128, t.x + t.w), min(128, t.y + t.h)
        if x1 <= x0 or y1 <= y0:
            return b""
        return b"".join(self.h.core.peek(FB + y * FB_STRIDE + 2 * x0, 2 * (x1 - x0)) for y in range(y0, y1))

    def visible(self):
        """The calls whose pixels are still as drawn (calls still drawing count as visible)."""
        keep = [t for t in self.items if t.sig is None or self._pixels(t) == t.sig]
        self.items = keep
        return list(keep)

    def save(self):
        return [t.state() for t in self.items if t.sig is not None]

    def load(self, state):
        for ret in list(self.pending):
            if ret not in self.fns:
                self.h.del_breakpoint(ret)
        self.pending = {}
        self.items = [Text.from_state(s) for s in state]


class Calls(list):
    """What watch_call() returns: (r0, r1, r2, r3) per call; the time of each in .at."""

    def __init__(self):
        super().__init__()
        self.at = []


class Radio:
    """A booted emulated UV-5R Mini. Make one with boot(). `build` is the app's Build, `layout` the SoC layout
    (layouts.Layout) it runs on, `app` the app.bin bytes."""

    def __init__(self, h, build=None, layout=None, app=None):
        self.h = h
        self.build = build or BUILDS[0]
        self.layout = layout or layouts.synthetic()
        self.app = app
        self.text = TextLayer(h, self.build)
        self.check_skips = 0
        if self._accept_handoff():
            h.add_breakpoint(self.build.check_hang, self._skip_check)

    def _accept_handoff(self):
        # This synthetic loader contract only applies to identified stock apps.
        if self.app is None:
            return False
        try:
            build = identify(self.app)
        except ValueError:
            return False
        expected = "synthetic-v027" if build.name == "nrf-v0.27" else "synthetic"
        return self.build is build and self.layout.name == expected

    def _skip_check(self, h):
        """The one-off check 5 s after reset fails on the synthetic loader hand-over and would spin forever at
        the build's check_hang; continue as its passing branch does."""
        self.check_skips += 1
        h.core.pc = self.build.check_pass
        return True

    # --- running ---
    def run(self, steps):
        """Run `steps` core instructions (use run_ms for radio time)."""
        n, why = self.h.run(steps)
        if why not in ("steps", "idle"):
            raise RadioFault(f"run stopped: {why} at {self.h.pc:#x} {self.h.error}")

    def run_ms(self, ms):
        """Let `ms` milliseconds of radio time pass (time skipped while idle counts)."""
        try:
            keypad.run_ms(self.h, ms)
        except RuntimeError as e:
            raise RadioFault(str(e)) from None

    def now_ms(self):
        return self.h.now / keypad.MS

    # --- keys ---
    def hold(self, key, ms):
        """Hold `key` (a name from keypad.KEYS) down for `ms` of radio time, then release it."""
        self.h.keypad.down(key)
        try:
            self.run_ms(ms)
        finally:
            self.h.keypad.up(key)

    def press(self, *keys, hold_ms=None, settle_ms=None):
        """Tap each key in turn: down for hold_ms (default 150), up, then settle_ms (default 300) for the UI."""
        for k in keys:
            self.hold(k, hold_ms or TAP_HOLD_MS)
            self.run_ms(TAP_SETTLE_MS if settle_ms is None else settle_ms)

    def long_press(self, key, ms=None, settle_ms=None):
        """Hold `key` past the long-press threshold (1 s), release, and let the UI settle."""
        self.hold(key, ms or LONG_PRESS_MS)
        self.run_ms(TAP_SETTLE_MS if settle_ms is None else settle_ms)

    def type(self, digits):
        """Tap digit keys: type("123")."""
        self.press(*str(digits))

    # --- screen ---
    def screen(self):
        return Screen(self.h.lcd.frame, self.text.visible())

    def screenshot(self, path, scale=3):
        self.screen().save(path, scale)

    @staticmethod
    def screen_diff(a, b):
        return a.diff(b)

    @staticmethod
    def region_differs(box, a, b):
        return a.region_differs(box, b)

    def screen_mode(self):
        """The UI state byte 0x1A39D: 0 idle, 1 menu, 2 FM radio, 3 scan, 4 sweep, 7 DTMF dial."""
        return self.ram_u8(UI_STATE)

    def menu(self):
        """The menu engine's state: depth, the selected index at each level down to it, the editor kind."""
        d = self.ram_u8(MENU_DEPTH)
        return {"depth": d, "index": list(self.ram_bytes(MENU_INDEX, d + 1)), "editor": self.ram_u8(EDITOR_KIND)}

    # --- memory ---
    def ram_bytes(self, addr, n):
        return self.h.dma_read(addr, n)

    def ram_u8(self, addr):
        return self.ram_bytes(addr, 1)[0]

    def ram_u16(self, addr):
        return struct.unpack("<H", self.ram_bytes(addr, 2))[0]

    def ram_u32(self, addr):
        return struct.unpack("<I", self.ram_bytes(addr, 4))[0]

    def poke(self, addr, data):
        self.h.dma_write(addr, bytes(data))

    def channel(self, side=0):
        """The remembered channel of side A (0) or B (1), 1-based as on screen."""
        return self.ram_u16(CHANNEL_B if side else CHANNEL_A) + 1

    # --- RF ---
    def signal(self, mhz, rssi=200):
        """Put a carrier of raw level `rssi` on a frequency (MHz, as a string or number): the RF stub reads it on
        register 0x67 while tuned there, and from rf.BUSY_RSSI up the squelch opens (register 0x0C bit 1)."""
        self.h.rf.signals[round(float(mhz) * 100000)] = rssi

    def clear_signals(self):
        self.h.rf.signals.clear()

    # --- flash and safety ---
    def flash_writes(self):
        """[(op, start, end)] of every external-flash program and erase since boot (snapshot included)."""
        return list(self.h.ext_flash.writes)

    def soc_writes(self):
        """[(op, start, end)] of every internal (SoC) flash program and erase since boot (snapshot included)."""
        return list(self.h.int_flash.writes)

    # --- the app's settings store ---
    def syscfg(self, item, data, write=False, max_ms=3000):
        """Make the app call its own syscfg_read(item, buf, len(data)) (or syscfg_write with `data`) once, from
        app_core's context, and return (r0, the buffer after the call). A stand-in for a user action that changes a
        VM item: the controls that do (the volume knob, the FM keys) are not in the key model. At the next entry of
        one of the build's text functions (only the UI, which runs in app_core, draws text) the registers are saved,
        `data` goes just below the stack pointer and the call is made with that entry as its return address; when
        it returns there, every register is put back and the text call runs as it would have. UP then DOWN make the
        UI redraw (on the idle screen: side A one channel up and back)."""
        h, c = self.h, self.h.core
        sites = list(self.build.text_fns)
        names = [f"r{i}" for i in range(16)] + ["sp", "rets", "psr"]
        st = {"phase": 0}
        prev = {a: h.breakpoints.get(a) for a in sites}

        def cb(hh):
            at = c.pc
            if st["phase"] == 0:
                st["at"], st["saved"] = at, {n: c.get_reg(n) for n in names}
                sp = st["buf"] = (st["saved"]["sp"] - 0x40) & ~3
                hh.dma_write(sp, bytes(data))
                for n, v in (("sp", sp), ("r0", item), ("r1", sp), ("r2", len(data)), ("rets", at)):
                    c.set_reg(n, v)
                c.pc = SYSCFG_WRITE if write else SYSCFG_READ
                st["phase"] = 1
                return True
            if st["phase"] == 1 and at == st["at"] and c.get_reg("sp") == st["buf"]:
                st["ret"], st["out"] = c.get_reg("r0"), bytes(hh.dma_read(st["buf"], len(data)))
                for n, v in st["saved"].items():
                    c.set_reg(n, v)
                c.pc = at
                st["phase"] = 2
                h.breakpoints.update(prev)
                return True
            p = prev.get(at)
            return p(hh) if p else True
        for a in sites:
            h.breakpoints[a] = cb
        try:
            self.press("UP")
            waited = 0
            while st["phase"] != 2 and waited < max_ms:
                self.run_ms(50)
                waited += 50
            self.press("DOWN")
        finally:
            h.breakpoints.update(prev)
        if st["phase"] != 2:
            raise RadioFault(f"syscfg({item}) did not return within {max_ms} ms")
        return st["ret"], st["out"]

    # --- power ---
    def power_off(self, max_ms=2000):
        """Switch off through the app's own path: PB11 (board.PIN_POWER_OFF) reads high until the app saves its
        state and resets the chip (a P33 reset). Returns the ms it took; RadioFault if it never resets."""
        self.h.gpio.inputs[board.PIN_POWER_OFF] = 1
        resets, waited = self.h.p33.resets, 0
        while self.h.p33.resets == resets:
            if waited >= max_ms:
                raise RadioFault(f"no reset {max_ms} ms after the power switch")
            self.run_ms(50)
            waited += 50
        return waited

    def reboot(self):
        """A new Radio cold-booted on the flashes this one has now (internal and external, copied), with the same
        app, layout and native set: a power cycle. Not cached. Usually after power_off()."""
        h = board.boot_harness(self.app, int_flash=bytes(self.h.int_flash.data),
                               ext_flash=bytes(self.h.ext_flash.data), native=self.h.native)
        layouts.attach(h, self.layout, self.app)
        r = type(self)(h, self.build, self.layout, self.app)
        r.run(BOOT_STEPS)
        r.run_ms(BOOT_SETTLE_MS)
        return r

    def check_safe(self):
        """Raise UnsafeAction if anything transmitted or wrote protected flash (module docstring)."""
        bad = []
        if self.h.rf.tx_writes:
            bad.append(f"{self.h.rf.tx_writes} transmit state(s) written to the RF chip")
        if self.ram_u8(TX_FLAG):
            bad.append("TX flag 0x1A39C set")
        ext = [w for w in self.h.ext_flash.writes if w[2] > EXT_PROTECTED]
        if ext:
            bad.append(f"external flash writes at 0xF000 or above: {[(hex(a), hex(b)) for _, a, b in ext[:5]]}")
        lo, hi = self.layout.vm
        intw = [w for w in self.h.int_flash.writes if w[1] < lo or w[2] > hi]
        if intw:
            bad.append(f"internal flash writes outside the VM area: {[(hex(a), hex(b)) for _, a, b in intw[:5]]}")
        if bad:
            raise UnsafeAction("; ".join(bad))

    # --- hooks ---
    def watch_call(self, addr):
        """Record every call of the function at `addr` (up to 31 breakpoints in all). Returns a Calls list."""
        calls = Calls()

        def cb(h):
            calls.append(tuple(h.core.get_reg(f"r{i}") for i in range(4)))
            calls.at.append(h.now)
            return True
        self.h.add_breakpoint(addr, cb)
        return calls

    # --- snapshots ---
    @contextlib.contextmanager
    def _snapshot_image(self):
        """The standalone CPU binds state to read-only bytes. VM is a mutable NOR
        mirror within XIP, so use the layout's initial VM for the compatibility
        check, then put the live mirror back even on an incompatible restore."""
        if self.layout.image is None:
            yield
            return
        lo, hi = self.layout.vm
        addr = board.FLASH + lo - layouts.XIP_BASE
        live = self.h.core.peek(addr, hi - lo)
        self.h.core.poke(addr, self.layout.image[lo:hi])
        try:
            yield
        finally:
            self.h.core.poke(addr, live)

    def snapshot(self):
        """The whole radio: core, memory, devices, flash, text layer."""
        with self._snapshot_image():
            return SNAP_VERSION, self.h.snapshot(), self.text.save()

    def restore(self, snap):
        ver, hs, ts = snap
        if ver != SNAP_VERSION:
            raise ValueError("snapshot from another harness version")
        with self._snapshot_image():
            self.h.restore(hs)
        layouts.sync(self.h, self.layout)          # the XIP window is not in the snapshot; VM follows the NOR
        self.text.load(ts)



STOCK = {
    "33a567a996f66fd68aad8619cb992079d1a9b7dc9c80a2c95eed33e76d7a6b36": "nrfb-v0.04",
    "8bc3824add4b507ea4f467356d24e2e60bbe1f021b740d1838ef5e5980339c4b": "nrf-v0.27",
}


def identify(app):
    """Recognize the exact bytes to run, independently of path and extension."""
    name = STOCK.get(hashlib.sha256(app).hexdigest())
    if not name:
        raise ValueError("expected a stock Mini v0.04 or v0.27 app.bin")
    return next(build for build in BUILDS if build.name == name)


def boot(app):
    """Cold boot a recognized stock image against synthetic in-memory storage."""
    return _boot(app, None)


def _boot(app, flash):
    data = bytes(app)
    build = identify(data)
    layout = layouts.synthetic(build.name == "nrf-v0.27")
    internal, external = flash if flash is not None else (layout.image, demo_spi.build())
    h = board.boot_harness(data, int_flash=internal, ext_flash=external)
    layouts.attach(h, layout, data)
    device = Radio(h, build, layout, data)
    device.run(BOOT_STEPS)
    device.check_safe()
    device.run_ms(BOOT_SETTLE_MS)
    device.check_safe()
    return device
