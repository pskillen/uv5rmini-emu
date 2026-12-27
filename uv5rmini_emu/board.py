"""Mini memory map, reset state, high-level ROM helpers and device wiring."""
import os
import struct
from hashlib import sha256

from pi32v2_emu import buses, emu
from pi32v2_emu.encoding import enc
from . import shared_model as models
from .spi_clock import MiniSpi1

RAM, RAM_SIZE = 0x0, 0x30000
IRAM = 0x2000000                 # instruction-bus view of RAM (inferred alias; the RAM code runs from here)
FLASH, FLASH_SIZE = 0x1E00000, 0x100000
APP = 0x1E00100                  # app.bin's load and entry address
FAKE_ARGS = 0x2FE00              # stand-in for the loader's argument block (r0 at entry), zeroed, as the minimal boot
ROM_LO, ROM_HI = 0x2110000, 0x2120000
TIMER0, TIMER1 = 0x1E0400, 0x1E0500
CORE = 0x10F000                  # tick timer, interrupt controller, stack limits
CORE_STATUS = 0x101000           # bit 5 polled after csync before the SFC is reprogrammed
MMU_REGS = models.MMU_REGS              # JL_MMU; +4 is the TLB's RAM address
VIRT, VIRT_SIZE = 0x200000, 0x48000   # the MMU window: one 128 B page per 2-byte TLB entry, 0x2C000-0x2D1FF
JL_DEBUG = 0x101040              # write-protect and PC windows, behind a toggling write key
P33 = 0x1E3E00                   # PMU, a serial link to its own register file
P33_PORTR_OUT, LCD_DC_BIT = 0x99, 0x02  # P33 port R bit 1 selects LCD data
ADC = 0x1E3100                   # SARADC
CRC = 0x1E3500                   # CRC-16/XMODEM block
BT_BB = 0x1CFC00  # Bluetooth busy bits are modeled as cleared

GPIO = 0x1E5000                  # ports A-D, 0x40 apart
PIN_POWER_OFF = 0x1B  # PB11 power switch sense

IDLE_INPUTS = {PIN_POWER_OFF: 0}
SPI0, SPI1 = 0x1E1C00, 0x1E1D00  # internal flash; external NOR and LCD
CS_INT_FLASH = 0x33  # PD3
CS_EXT_FLASH, CS_LCD = 0x03, 0x15   # PA3, PB5
INT_FLASH_SIZE, INT_JEDEC = 0x100000, 0x856014     # Puya 1 MiB
EXT_FLASH_SIZE, EXT_JEDEC = 0x200000, 0xC46015     # GT25Q16, 2 MiB; the ID is inferred
VECTORS = 0x2BF00                # 64 interrupt vectors in RAM
SWI_BASE = 60                    # swi n is irq 60 + n (SOFT0 = 60, the context switch)
IRQ_TIMER1 = 5
IRQ_ADC = 23
ADC_BATTERY = 6  # Battery divider

BATTERY_NORMAL = 0x2C0           # level 0xB0: between the top two default thresholds, a charged battery's icon
UART0, IRQ_UART0 = 0x1E2000, 18  # Three UARTs, IRQs 18–20

# Models the core can serve in C instead of a Python callback. Each is
# exact: the Python model it replaces stays as the reference mode (EMU_NATIVE=0), step for step the same.
FEATURES = ("plain", "ipmask", "p33", "ff", "mmu", "tick")
# Same counted loop as the public core's acceleration example, using r0.
DELAY_LOOP = enc("nop") + enc("add.ri.neg7", r=0, n=127) + enc("bnez", r=0, n=253)
NATIVE_PLAIN = ((0x1E0000, 0x400), (0x1E1900, 0x100), (0x1E2F00, 0x100))   # SYSTEM+CLOCK, ANA, audio: no model
IPMASK = CORE + 0x1A8


def native_features(native=None):
    """The native set boot_harness uses: None reads EMU_NATIVE (unset or 1: all of FEATURES, 0: none, or a comma
    list of feature names, for bisecting); True, False or an iterable of names are taken as given."""
    if native is None:
        native = os.environ.get("EMU_NATIVE", "1")
    if isinstance(native, str):
        native = native.strip()
        native = True if native in ("", "1") else False if native == "0" else \
            [f.strip() for f in native.split(",") if f.strip()]
    if native is True:
        return frozenset(FEATURES)
    if native is False:
        return frozenset()
    got = frozenset(native)
    if got - set(FEATURES):
        raise ValueError(f"unknown native features {sorted(got - set(FEATURES))}; known: {', '.join(FEATURES)}")
    return got


def map_board(core):
    core.map(RAM, RAM_SIZE, writable=True)
    core.alias(IRAM, RAM)
    core.map(FLASH, FLASH_SIZE, writable=False)


APP_DIR = FLASH                  # the app directory (flash 0x4000) as XIP shows it, just below app.bin
ARG_APP_DIR = 0x8  # Loader argument pointing to the app directory


# The app directory's entries: name, offset, size, attr, idx. Header CRCs are
# computed; data CRCs are left 0. Layout facts only, no image bytes.
APP_DIR_ENTRIES = [
    ("app_area_head", APP, 0x77E1C, 0x83, 0),
    ("app.bin", 0x100, 0x77D1C, 0x82, 0),
    ("VM", 0x95000, 0x68000, 0x12, 0),
    ("PRCT", 0x1000, 0x94000, 0x92, 0),
    ("BTIF", 0xFE000, 0x1000, 0x92, 1),
]


def jlfs_entry(name, off, size, attr, idx, dcrc=0):
    """One 32-byte JieLi file-system entry."""
    body = struct.pack("<HIIBBH16s", dcrc, off, size, attr, 0, idx, name.encode())
    return struct.pack("<H", crc16(body)) + body


def app_dir():
    """A synthetic app directory: the documented entries, built here (never read from an image)."""
    return b"".join(jlfs_entry(*e) for e in APP_DIR_ENTRIES)


def reset_boot(core, app, loader_args=False):
    """Registers, RAM and flash as app_entry sees them: r0 -> a fake loader argument block, zeroed (as the minimal boot)
    except its first word. With loader_args, the app directory sits at 0x1E00000, the argument block points at it
    (the app finds the VM area there; without it the VM's flash device is never opened) and the rest of the XIP
    window reads as erased flash (0xFF), so the app's walk of the resource files after app.bin finds none instead
    of looping on zeroed headers whose CRC matches."""
    core.reset()
    core.poke(RAM, bytes(RAM_SIZE))
    core.poke(FLASH, b"\xFF" * FLASH_SIZE if loader_args else bytes(FLASH_SIZE))
    core.poke(APP, app)
    core.poke(FAKE_ARGS, struct.pack("<I", FAKE_ARGS + 0x40))
    if loader_args:
        core.poke(APP_DIR, app_dir())
        core.poke(FAKE_ARGS + ARG_APP_DIR, struct.pack("<I", APP_DIR))
    core.set_reg("r0", FAKE_ARGS)
    core.pc = APP


def boot_core(app):
    """A new Core with the board mapped and app.bin ready to run from app_entry."""
    core = emu.Core()
    map_board(core)
    reset_boot(core, app)
    return core


def crc16(data):
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def cstr(mem, addr):
    out = bytearray()
    while (b := mem.peek(addr + len(out), 1)) != b"\0":
        out += b
    return bytes(out)


def rom_call(core, pc, mem=None):
    """Mask-ROM helper by high-level emulation; returns False if unknown. mem
    (peek, poke) defaults to the core's flat memory; the harness passes one that also reaches devices (the MMU heap)."""
    mem = mem or core
    r0, r1, r2 = core.get_reg("r0"), core.get_reg("r1"), core.get_reg("r2")
    ret = r0
    if pc in (0x021127A8, 0x021127AC):                 # memcpy, memmove
        if r2:
            mem.poke(r0, mem.peek(r1, r2))
    elif pc == 0x021127B4:                             # memset
        if r2:
            mem.poke(r0, bytes([r1 & 0xFF]) * r2)
    elif pc == 0x021127B0:                             # memcmp
        x, y = mem.peek(r0, r2), mem.peek(r1, r2)
        ret = next(((a - b) & 0xFFFFFFFF for a, b in zip(x, y) if a != b), 0)
    elif pc == 0x021127C0:                             # strlen
        ret = len(cstr(mem, r0))
    elif pc == 0x021127B8:                             # strcmp
        x, y = cstr(mem, r0) + b"\0", cstr(mem, r1) + b"\0"
        ret = next(((a - b) & 0xFFFFFFFF for a, b in zip(x, y) if a != b), 0)
    elif pc == 0x021127BC:                             # strcpy
        mem.poke(r0, cstr(mem, r1) + b"\0")
    elif pc == 0x021127A4:                             # memmem(hay, haylen, needle, needlelen)
        r3 = core.get_reg("r3")
        k = mem.peek(r0, r1).find(mem.peek(r2, r3)) if r1 and r3 <= r1 else -1
        ret = r0 + k if k >= 0 else 0
    elif pc == 0x021127E0:                             # chip_crc16
        ret = crc16(mem.peek(r0, r1)) if r1 else 0
    elif pc in (0x021127D4, 0x021127D8):               # sfc_suspend / sfc_resume
        pass
    else:
        return False
    core.set_reg("r0", ret)
    core.pc = core.get_reg("rets")
    return True


class HarnessMem:
    """peek/poke over a harness: flat memory directly, anything else through its device."""

    def __init__(self, h):
        self.peek, self.poke = h.dma_read, h.dma_write


def rom_fault(h):
    """Harness on_fault hook: a fetch from the mask ROM runs the helper in Python (it takes no step)."""
    pc = h.core.pc
    return ROM_LO <= pc < ROM_HI and rom_call(h.core, pc, HarnessMem(h))


def erased(n):
    return bytearray(b"\xFF" * n)


def delay_loops(app):
    """The delay loop's heads in app.bin (DELAY_LOOP at an even offset), at most emu.MAX_COUNTED_LOOPS."""
    out, k = [], app.find(DELAY_LOOP)
    while k >= 0 and len(out) < emu.MAX_COUNTED_LOOPS:
        if not k & 1:
            out.append(APP + k)
        k = app.find(DELAY_LOOP, k + 1)
    return out


# Open UV-5R Mini v1.0.22, local default builds with FM and Bluetooth.
# Exact raw application identities, independent of filenames and version strings.
OPEN_BUILDS = {
    "2ca44e8d8f53519b6468ec04751276d0705b5885e47bdba4ce2913047ac08e01": "NRF",
    "f861871b29961d99997d6090b131adaf315ca7f7d4d45255d539f5121e79232c": "NRFB",
}


class OpenSettings(buses.SpiNor):
    """Ephemeral, non-streaming NOR. Check a complete page before committing it."""
    denied = False
    # VFO and settings bitmaps and records (store/settings.h), radio name
    # (store/name.c) and mode record (app/app.c) in upstream v1.0.22.
    ranges = ((0x8000, 0x8008), (0x8010, 0x8010 + 60*66),
              (0x9000, 0x9006), (0x9010, 0x9010 + 41*96),
              (0xA800, 0xA820), (0xA900, 0xA920))

    def __init__(self):
        super().__init__(erased(EXT_FLASH_SIZE), EXT_JEDEC)

    def xfer(self, b):
        if len(self.cmd) >= len(self.data) + 5:
            raise ValueError("oversized NOR transaction")
        return super().xfer(b)

    def permitted(self, start, size):
        return (size > 0 and start % 256 + size <= 256
                and any(lo <= start and start + size <= hi for lo, hi in self.ranges))

    def _allow(self, op, start, size):
        return op == 2 and self.permitted(start, size)

    def cs(self, level):
        c = self.cmd
        if level and self.selected and self.wel and c and c[0] in (2, 0x81, 0x20, 0x52, 0xD8, 0x60, 0xC7):
            start = int.from_bytes(c[1:4], "big")
            size = len(c) - 4
            if not self._allow(c[0], start, size):
                self.denied = True
                self.wel = 0
        super().cs(level)


class CalcShelf(OpenSettings):
    """Accept only the ordered commands for this one guest operation."""

    def __init__(self):
        super().__init__()
        self._expected = []

    def prepare(self, current, name, target):
        from . import calc

        old = current.get(name)
        if (self.writes or self.denied or (not old and not target)
                or (target and (target not in calc.RELEASES or target.name != name))):
            raise ValueError("invalid app transaction")
        occupied = set()
        for key, (release, address) in current.items():
            end = address + release.sectors * 4096
            if (release not in calc.RELEASES or key != release.name or address < 0x101000
                    or address % 4096 or end > calc.SHELF_END):
                raise ValueError("invalid previous allocation")
            occupied.update(range(address, end, 4096))
        self._expected = []
        self.destination = None
        if target:
            size = target.size
            # The guest uses first fit before retiring the old copy.
            count = target.sectors
            for base in range(0x101000, calc.SHELF_END - count * 4096 + 1, 4096):
                sectors = range(base, base + count * 4096, 4096)
                if occupied.isdisjoint(sectors):
                    break
            else:
                raise ValueError("no room in the verified app area")
            self.destination = base
            if self.data[0x100000] == 255:
                self._expected.append((2, 0x100000, 16))
            for address in sectors:
                self._expected.append((0x20, address, 0))
            for offset in range(0, size, 256):
                self._expected.append((2, base + 256 + offset, min(256, size - offset)))
            self._expected.append((2, base, 44))
        if old:
            release, address = old
            # Open erases the two trailing data sectors, then the header.
            for i in (release.sectors - 2, release.sectors - 1, 0):
                self._expected.append((0x20, address + 4096 * i, 0))

    def config(self):
        return super().config(), tuple(self._expected)

    def _count(self):
        return sum(start >= 0x100000 for _, start, _ in self.writes)

    def finished(self):
        return not self.denied and self._count() == len(self._expected)

    def _allow(self, op, start, size):
        if start < 0x100000:
            return super()._allow(op, start, size)
        index = self._count()
        return not self.denied and index < len(self._expected) and self._expected[index] == (op, start, size)


class ReadOnlyNor(buses.SpiNor):
    """Disarm write-enable before a program or erase can change storage."""
    denied = False

    def xfer(self, b):
        if self.selected and not self.cmd and self.wel and b in (0x02, 0x81, 0x20, 0x52, 0xD8, 0x60, 0xC7):
            self.denied = True
            self.wel = 0
        if len(self.cmd) >= len(self.data) + 5:
            raise ValueError("oversized NOR transaction")
        return super().xfer(b)


def boot_harness(app, log=None, steps_per_count=1, int_flash=None, ext_flash=None, uart1_rx=False, native=None, *,
                 raw=False, open_mini=False, calc_install=False, calc_run=False):
    """A Harness at app_entry with the board's models (module docstring); plain read-back registers record their
    accesses in log, when it is a list. native picks the models served in the core (native_features; a log needs
    the Python callbacks, so it forces none); the set is h.native. The models are reachable as h.gpio, h.adc, h.spi0, h.spi1, h.int_flash,
    h.ext_flash and h.lcd. Interrupts are on and idle skips to the next timer event. With uart1_rx, UART1 (the
    K-plug's UART in "UPDATE..." mode) is a models.JlUartRx, which also receives; the stock board's is transmit
    only. With raw=True start at APP with reset registers and no loader, ROM hooks or loop shortcuts.
    open_mini verifies an exact Open build and adds its timers and temporary settings to that direct entry.
    calc_install and calc_run select separate temporary boards for shelf installation and cache loading."""
    return _boot_harness(app, log, steps_per_count, int_flash, ext_flash, uart1_rx, native,
                         raw=raw, open_mini=open_mini, calc_install=calc_install, calc_run=calc_run)


def _boot_harness(app, log=None, steps_per_count=1, int_flash=None, ext_flash=None, uart1_rx=False, native=None, *,
                  raw=False, open_mini=False, calc_install=False, calc_run=False, recovery=None):
    if calc_run and (not open_mini or calc_install or int_flash is not None or ext_flash is not None):
        raise ValueError("CALC launch requires a fresh Open board")
    if calc_install and not (open_mini and uart1_rx):
        raise ValueError("CALC installation requires the Open profile and cable receiver")
    if open_mini:
        app = bytes(app)
        variant = OPEN_BUILDS.get(sha256(app).hexdigest())
        if not variant:
            raise ValueError("expected a tested Open UV-5R Mini v1.0.22 raw build")
        raw = True
    h = models.Harness() if recovery is None else recovery
    h.native = frozenset() if log is not None else native_features(native)
    h.map_ram(RAM, RAM_SIZE, alias=(IRAM,))
    h.map_rom(FLASH, bytes(FLASH_SIZE))
    if raw:
        h.profile = "raw-v1"
        h.native = h.native - {"ff"}
        h.core.reset()
        h.core.poke(FLASH, erased(FLASH_SIZE))
        h.core.poke(APP, app)
        h.core.pc = APP
    else:
        reset_boot(h.core, app, loader_args=True)
    h.add_device(TIMER0, 0x10, models.JlTimer(steps_per_count))
    h.add_device(TIMER1, 0x10, models.JlTimer(steps_per_count, irq=IRQ_TIMER1))
    if open_mini:
        h.variant = variant
        h.profile = "open-1.0.22-" + variant
    if open_mini or recovery is not None:
        # Free-running clock and rest wakeup (driver/system.c).
        h.timer2 = h.add_device(TIMER0 + 0x200, 0x10, models.JlTimer(steps_per_count))
        h.timer3 = h.add_device(TIMER0 + 0x300, 0x10, models.JlTimer(steps_per_count, irq=7))
    h.core_regs = h.add_device(CORE, 0x200, models.CoreRegs(log))
    h.add_device(CORE_STATUS, 0x40, models.Bits({0: 0x20}, log))
    h.add_device(JL_DEBUG, 0x40, models.JlDebug(log))
    h.add_device(BT_BB, 0x400, models.Bits({}, log, cleared={0xB6: 0xFF, 0xB7: 0xFF}))
    mmu = h.mmu_regs = h.add_device(MMU_REGS, 0x10, models.JlMmuRegs(VIRT, VIRT_SIZE, log))
    h.add_device(VIRT, VIRT_SIZE, models.JlMmu(mmu))
    h.add_device(CRC, 0x10, models.JlCrc())
    h.adc = h.add_device(ADC, 0x10, models.JlAdc({ADC_BATTERY: BATTERY_NORMAL}, irq=IRQ_ADC))
    h.uarts = [h.add_device(UART0 + 0x100 * i, 0x30, (models.JlUartRx if uart1_rx and i == 1 else models.JlUart)(
        IRQ_UART0 + i)) for i in range(3)]
    h.gpio = h.add_device(GPIO, 0x100, models.JlGpio())
    h.gpio.inputs.update(IDLE_INPUTS)
    h.rf = models.RfChip(h.gpio)
    h.keypad = models.Keypad(h.gpio)
    if recovery is None:
        nor = ReadOnlyNor if raw else models.SpiNor
        if calc_run:
            from .calc_slot import Slot
            h.int_flash = Slot(app, h.core, ("CALC",) if calc_run is True else calc_run)
        else:
            h.int_flash = nor(bytearray(int_flash) if int_flash is not None else erased(INT_FLASH_SIZE), INT_JEDEC)
        if open_mini:
            h.ext_flash = CalcShelf() if calc_install else OpenSettings()
        else:
            h.ext_flash = nor(bytearray(ext_flash) if ext_flash is not None else erased(EXT_FLASH_SIZE), EXT_JEDEC)
    h.lcd = models.Lcd()
    h.lcd.dc(0)                  # follows P33 port R, which starts at 0
    h.p33 = h.add_device(P33, 0x100, models.JlP33(log))
    h.p33.watch(P33_PORTR_OUT, lambda v: h.spi1.dc(v & LCD_DC_BIT))
    h.spi0 = h.add_device(SPI0, 0x20, models.JlSpi([h.int_flash]))
    h.spi1 = h.add_device(SPI1, 0x20, MiniSpi1(h.ext_flash, h.lcd, bulk=True))
    # Open driver/flash.c uses PA13. Keep the stock and loader wiring on PD3.
    models.select(h.gpio, 13 if calc_run or recovery is not None else CS_INT_FLASH, h.int_flash, "internal")
    h.gpio.watch(CS_EXT_FLASH, lambda level: h.spi1.select(h.ext_flash, level), role="external")
    h.gpio.watch(CS_LCD, lambda level: h.spi1.select(h.lcd, level), role="lcd")
    h.set_fallback(models.Plain(log))
    if log is not None:
        h.trace_mmio()
    if "plain" in h.native:              # the fallback's busiest blocks, as flat memory: same read-back
        for base, size in NATIVE_PLAIN:
            h.map_plain(base, size)
    if "ipmask" in h.native:
        h.core.native_ipmask(IPMASK)
    if "p33" in h.native:
        h.p33.go_native()
    if "mmu" in h.native:
        h.mmu_regs.map_word()
    if "tick" in h.native:
        h.core_regs.go_native()
    if "ff" in h.native:
        for head in delay_loops(app):
            h.core.add_counted_loop(head)
    h.enable_irq(VECTORS, SWI_BASE)
    h.core.code_alias(RAM, RAM_SIZE, IRAM)
    h.idle_skip = True
    if not raw:
        h.on_fault = rom_fault
    return h


def loader_devices(h, flash, *, efuse, reset, guard, transform, latch_count_on_rdc=True):
    """Wire the loader peripherals on a prepared RAM machine.

    The caller supplies all data and policy, attaches a UART peer, configures
    the boot registers and identifies the complete profile for snapshots.
    Set latch_count_on_rdc=False for the earlier UART model that retained
    its last DMA count on an empty RDC. This affects only the loader UART.
    """
    uart = models.JlUartRx(IRQ_UART0 + 1, latch_count_on_rdc=latch_count_on_rdc)
    h.add_device(CORE, 0x200, models.CoreRegs())
    h.add_device(CORE_STATUS, 0x40, models.Bits({0: 0x20}))
    h.add_device(JL_DEBUG, 0x40, models.JlDebug())
    for i in range(4):
        h.add_device(TIMER0 + 0x100*i, 0x10, models.JlTimer(irq=IRQ_TIMER1 if i == 1 else None))
    p33 = h.add_device(P33, 0x100, models.JlP33(efuse=efuse))
    p33.watch(0xA0, reset)
    gpio = h.add_device(GPIO, 0x100, models.JlGpio())
    nor = models.SpiNor(flash, INT_JEDEC)
    nor.on_write = guard
    nor.guard_id = "loader-v1"
    h.add_device(0x1E4100, 0x10, transform)
    spi = h.add_device(SPI0, 0x20, models.JlSpi([nor], enc=transform))
    models.select(gpio, CS_INT_FLASH, nor, "loader")
    h.add_device(CRC, 0x10, models.JlCrc())
    h.add_device(UART0 + 0x100, 0x30, uart)
    h.set_fallback(models.Plain())
    h.enable_irq(VECTORS, SWI_BASE)
    h.idle_skip = True
    h.on_fault = rom_fault
    return p33, gpio, nor, spi, uart
