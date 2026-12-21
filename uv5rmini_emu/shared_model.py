"""Mini machine scheduling and peripherals."""
from pi32v2_emu import emu, Machine, Plain as Storage
from pi32v2_emu import ac695n as soc, buses
from . import keypad, rf, mini
from . import MODEL_DIGEST
from pi32v2_emu.ac695n import JlTimer, JlAdc, JlCrc, JlUart


MMU_REGS = 0x100300


class Harness(Machine):
    """Both board profiles use batched idle skipping. Only host hooks live here."""

    def __init__(self):
        super().__init__()
        self.native = frozenset()
        self.breakpoints = {}
        self.on_fault = self.on_idle = None
        self.unclaimed = None
        self.idle_skip = self._firing = False
        self._running = False
        self.profile = "app-v1"
        self._guest_access = None

    def config(self):
        return self.profile, self.idle_skip, sorted(self.native), MODEL_DIGEST

    def trace_mmio(self):
        """Identify guest operations for logging. A translation or register
        write can read the MMU bank internally without another guest read."""
        def forward(addr, size, write, value):
            previous = self._guest_access
            self._guest_access = addr, size, write
            try:
                return self._access(addr, size, write, value)
            finally:
                self._guest_access = previous

        self.core.set_mmio(forward)

    @property
    def skipped(self):
        return self._skipped

    @skipped.setter
    def skipped(self, value):
        self.core.set_skipped(value)
        self._skipped = value

    def next_event(self):
        return super()._next_event()

    def _events(self, devices=None):
        # A tick can move another device's deadline while the last CPU
        # status still says IDLE. Never mask that scheduler recheck.
        self._firing = True
        try:
            return super()._events(devices)
        finally:
            self._firing = False

    def _next_event(self):
        # Bare test rigs can stop at IDLE even with a pending timer.
        # During a running batch event_changed still needs the real deadline.
        if (not self.idle_skip or self.on_idle) and not (self._batching or self._firing) and self.core.status == emu.IDLE:
            return None
        return super()._next_event()

    @property
    def fallback(self):
        return self._fallback

    @property
    def pc(self):
        return self.core.pc

    @pc.setter
    def pc(self, value):
        self.core.pc = value

    @property
    def error(self):
        return self.core.error

    def map_ram(self, base, size, alias=()):
        super().map_ram(base, size)
        for view in alias:
            self.alias(view, base)

    def peek(self, addr, n):
        return self.core.peek(addr, n)

    def poke(self, addr, data):
        self.core.poke(addr, data)

    def read32(self, addr):
        return int.from_bytes(self.peek(addr, 4), "little")

    def regs(self):
        return {name: self.core.get_reg(name) for name in emu.REG}

    def enable_irq(self, vector_base, swi_base):
        self.core.irq_setup(vector_base, swi_base)

    def add_breakpoint(self, addr, callback=None):
        self.core.add_breakpoint(addr)
        self.breakpoints[addr] = callback

    def del_breakpoint(self, addr):
        self.breakpoints.pop(addr, None)
        self.core.del_breakpoint(addr)

    def device_at(self, addr):
        try:
            offset, _, dev = self._find(addr, 1)
        except ValueError:
            return None, None
        return (addr - offset, dev) if dev is not None else (None, None)

    def set_fallback(self, device):
        result = super().set_fallback(device)
        # With all addresses claimed the shared dispatch needs no diagnostic wrapper.
        self.core.set_mmio(super()._access)
        return result

    def _access(self, addr, size, write, value):
        if self._fallback is None and self.device_at(addr)[1] is None:
            self.unclaimed = addr, size, write
            return False
        return super()._access(addr, size, write, value)

    def dma_read(self, addr, size):
        # The board's host diagnostics also inspect the MMU register bank,
        # whose first word can be native. Use its synchronised read path.
        if MMU_REGS <= addr < MMU_REGS + 16 and 0 < size <= MMU_REGS + 16 - addr:
            base, dev = self.device_at(addr)
            if isinstance(dev, soc.JlMmuRegs):
                return bytes(dev.read(addr - base + i, 1) for i in range(size))
        return super().dma_read(addr, size)

    def step(self, n=1):
        """Run exactly n steps, ignoring breakpoints and idle hooks; returns the steps run (fewer on a fault)."""
        done = 0
        while done < n:
            self.core.set_limit(0)
            got = self.core.run(n - done)
            done += got
            if self.core.status in (emu.FAULT, emu.STOPPED) or (got == 0 and self.core.status != emu.OK):
                break
        return done

    def run(self, max_steps, until=None):
        if self._running:
            raise ValueError("nested board run")
        self._running = True
        try:
            done = stalls = 0
            while done < max_steps:
                budget = max_steps - done
                deadline = until
                if until is not None and (not self.idle_skip or self.on_idle):
                    # With a deadline the shared scheduler advances an idle
                    # CPU to that time even with no wake event. Manual IDLE
                    # must reach the caller first. No automatic time is
                    # skipped, so remaining clocks also bound instructions.
                    if self.now >= until:
                        return done, "time"
                    budget = min(budget, until - self.now)
                    deadline = None
                result = self.run_batches(budget, until=deadline)
                done += result.steps
                if result.reason == "budget":
                    continue
                hook = None
                if result.reason == "fault" and self.core.mmio_error is None:
                    hook = self.on_fault
                elif result.reason == "idle":
                    hook = self.on_idle
                elif result.reason == "break":
                    hook = self.breakpoints.get(result.pc)
                # A ROM emulation hook can legitimately consume no guest
                # steps. Never retry indefinitely on a broken hook.
                stalls = 0 if result.steps else stalls + 1
                if stalls > 64:
                    raise RuntimeError("board hooks made no progress")
                if hook is None or not hook(self):
                    return done, "stopped" if result.reason == "stop" else result.reason
            return done, "steps"
        finally:
            self._running = False

    def run_until(self, addr, max_steps):
        temporary = addr not in self.breakpoints
        if temporary:
            self.core.add_breakpoint(addr)
        try:
            return (0, "break") if self.pc == addr else self.run(max_steps)
        finally:
            if temporary:
                self.core.del_breakpoint(addr)

    def snapshot(self):
        return self.export_state()

    def restore(self, snap):
        self.import_state(snap)


def observe(dev, log):
    """The trace records underlying plain-register traffic, before read masks."""
    if log is None:
        return dev
    read, write = dev.read, dev.write

    def record(off, size, is_write, value):
        request = dev.base + off, size, is_write
        if dev.h._guest_access is None or dev.h._guest_access == request:
            log.append((dev.h.now, dev.h.pc, *request, value))

    def reading(off, size):
        value = read(off, size)
        record(off, size, False, Storage.read(dev, off, size))
        return value

    def writing(off, size, value):
        result = write(off, size, value)
        record(off, size, True, value)
        return result

    dev.read, dev.write = reading, writing
    return dev


def Plain(log=None):
    return observe(Storage(), log)


def CoreRegs(log=None):
    device = soc.CoreRegs()
    observe(device.plain, log)
    return device


def Bits(forced, log=None, cleared=None):
    return observe(soc.Bits(forced, cleared=cleared), log)


def JlDebug(log=None):
    return observe(soc.JlDebug(0xE7), log)


def JlMmuRegs(vbase, vsize, log=None):
    # The guest's TLB always runs in the CPU. The optional flat word
    # controls only register read-back, independently of page translation.
    return observe(soc.JlMmuRegs(True), log)


def JlMmu(regs):
    return soc.JlMmu(regs, dma=True)


def JlP33(log=None, efuse=None):
    return soc.JlP33(efuse=efuse)


class JlUartRx(soc.JlUartRx):
    CLOCK = 48_000_000
    _peer = None

    @property
    def peer(self):
        return self._peer

    @peer.setter
    def peer(self, peer):
        self._peer = peer
        self.on_send = None if peer is None else peer.hear

    def char_time(self, baud):
        # Radio peers can echo baud() or supply a different sender clock.
        # Preserve both the original rate for tick() and ten-bit timing.
        if type(baud) is not float:
            return super().char_time(baud)
        if 0 < baud <= 10 * self.clock:
            clocks = 10 * self.clock / baud
            if clocks < 2**64:
                return int(clocks)
        raise ValueError("invalid UART sender rate")

    def save(self):
        # Machine state only admits plain data. Keep fractional rates exact.
        tx, groups, wp, lost = super().save()
        pending = [(t, data, ("float", *rate.as_integer_ratio()) if type(rate) is float else rate)
                   for t, data, rate in groups]
        return tx, pending, wp, lost

    def _rate(self, value):
        if type(value) is tuple:
            if len(value) != 3 or value[0] != "float":
                raise ValueError("invalid UART rate tag")
            _, n, d = value
            if type(n) is not int or type(d) is not int or d <= 0 or not 0 < n <= 10 * self.clock * d:
                raise ValueError("invalid UART rate ratio")
            value = n / d
            if value.as_integer_ratio() != (n, d):
                raise ValueError("inexact UART rate ratio")
        elif type(value) is not int:
            raise ValueError("invalid UART rate encoding")
        self.char_time(value)
        return value

    def load(self, state):
        tx, groups, wp, lost = state
        super().load((tx, [(t, data, self._rate(rate)) for t, data, rate in groups], wp, lost))

    def config(self):
        cls = type(self.peer)
        return super().config(), cls.__module__, cls.__qualname__, "rate-v1"


def JlSpi(slaves, enc=None):
    if enc is None:
        return buses.JlSpi(slaves, bulk=True)
    return buses.JlSpi(slaves, rx_transform=enc.apply, transform_id="perienc-v1")


def SpiNor(data, jedec):
    return buses.SpiNor(data, jedec, streaming=True)


def Lcd():
    return buses.Lcd(first_col=0)


def JlGpio():
    return buses.JlGpio(port_edges=True)


def Keypad(gpio):
    return mini.Keypad(gpio, rows=keypad.ROW_PINS, cols=keypad.COL_PINS, keys=keypad.KEYS)


class RfChip(mini.RfChip):
    """Keep the frequency, trim and busy policy here. The pin protocol is shared."""

    freq = rf.SignalPolicy.freq
    on_signal = rf.SignalPolicy.on_signal
    level = rf.SignalPolicy.level

    def __init__(self, gpio):
        super().__init__(gpio, read_policy=self._sample, policy_id="mini-signal-v1")
        self.rssi = 60
        self.signals = {}
        self.busy_rssi = rf.BUSY_RSSI

    @staticmethod
    def _sample(chip, reg, default):
        if reg in (rf.REG_STATUS, rf.REG_RSSI):
            return rf.SignalPolicy.value(chip, reg)
        return default

    def save(self):
        return super().save(), self.signals.copy(), self.busy_rssi

    def load(self, state):
        bus, signals, self.busy_rssi = state
        super().load(bus)
        self.signals = dict(signals)


def select(gpio, pin, chip, name):
    gpio.watch(pin, chip.cs, role=name)
