"""Opt-in Open layout 4 system patch board. All storage lives in memory."""
from dataclasses import dataclass, replace

from pi32v2_emu import Core, RunResult, buses
from . import board, mini


# Physical addresses, end exclusive (Open module/map.h and app/updater.c).
OFFSET = 0x4000
SYSTEM = (0xA000, 0x56000)
JOURNAL = (0x6D000, 0x6E000)
SPARE = (0x6E000, 0x6F000)
MARKER = 0xC9000
STAGE = (0xCA000, 0x100000)
MARK = b"UV5R-MINI PATCH1"
SECTOR = 4096
PAGE = 256
_MARK_SECTOR = MARK.ljust(SECTOR, b"\xff")
_ERASE = {0x81: PAGE, 0x20: SECTOR, 0x52: 32768, 0xD8: 65536}


@dataclass(frozen=True)
class Operation:
    """One transaction in bus order. Erases report their whole aligned footprint."""
    chip: str
    op: int
    address: int | None
    size: int
    allowed: bool
    requested: int | None
    boot: int
    complete: bool
    cut: bool = False

    @property
    def spans(self):
        """Unique physical bytes addressed, in first-touch order, ends exclusive."""
        if self.address is None or not self.size:
            return ()
        capacity = board.INT_FLASH_SIZE if self.chip == "internal" else board.EXT_FLASH_SIZE
        start = self.address % capacity
        # Page programs wrap within a page. Reads wrap at the end of the
        # chip. Preserve the unwrapped request in address and size for policy.
        window = PAGE if self.op == 2 else capacity
        base = start - start % window
        count = min(self.size, window)
        first = min(count, base + window - start)
        if first == count:
            return ((start, start + count),)
        return ((start, start + first), (base, base + count - first))


def _copy(data, size):
    if not isinstance(data, (bytes, bytearray)) or len(data) != size:
        raise ValueError(f"expected {size} physical NOR bytes")
    return bytearray(data)


def _blank(data):
    return data[MARKER:STAGE[1]] == board.erased(STAGE[1] - MARKER)


class _RecoveryCore(Core):
    """Direct CPU calls must not resume a terminated boot either."""

    def __init__(self, harness):
        super().__init__()
        self.harness = harness
        self.set_mmio(harness._access)

    def _check_boot(self):
        if reason := self.harness.stop_reason():
            raise RuntimeError(reason)

    def run(self, n, trace=False):
        self._check_boot()
        return super().run(n, trace)

    def run_raw_trace(self, n):
        self._check_boot()
        return super().run_raw_trace(n)

    def _machine_step(self, sleeping, rows):
        self._check_boot()
        return super()._machine_step(sleeping, rows)


class _RecoveryHarness(board.models.Harness):
    """Reject a retired machine. Preserve the first MMIO fault until reset."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        # Machine creates a bare Core. Install the guarded one before mapping
        # memory or attaching devices, leaving every other profile untouched.
        self.core.set_mmio(None)
        self.core = _RecoveryCore(self)
        self.int_flash = _Nor(owner, "internal", owner.internal, board.INT_JEDEC)
        self.ext_flash = _Nor(owner, "external", owner.external, board.EXT_JEDEC)

    def stop_reason(self):
        if self is not self.owner.h:
            raise RuntimeError("discarded recovery harness")
        return self.owner.reason

    def run(self, max_steps, until=None):
        if self.stop_reason():
            return 0, "stopped"
        return super().run(max_steps, until)

    def run_until(self, addr, max_steps):
        if self.stop_reason():
            return 0, "stopped"
        return super().run_until(addr, max_steps)

    def run_batches(self, budget, *, until=None, trace=False):
        if self.stop_reason():
            return RunResult("stop", 0, self.now, self.pc, [] if trace else None)
        return super().run_batches(budget, until=until, trace=trace)

    def step(self, n=1):
        return 0 if self.stop_reason() else super().step(n)


class RecoveryBoard:
    """Cold boots share physical NOR contents and a complete SPI NOR trace.

    Supply a pure decode(physical_address, stored_bytes) -> bytes for the
    XIP view. The guest sees the stored bytes on SPI. Drive the current
    harness via .h and reacquire it after each reset().
    """

    def __init__(self, variant, internal, external, *, decode, native=None):
        if variant not in ("NRF", "NRFB") or not callable(decode):
            raise ValueError("expected NRF or NRFB and a storage decoder")
        self.variant = variant
        self.internal = _copy(internal, board.INT_FLASH_SIZE)
        self.external = _copy(external, board.EXT_FLASH_SIZE)
        self._decode = decode
        self._native = board.native_features(native)
        self.trace = []
        self.boot = 0
        self.reset()

    @property
    def reason(self):
        return self._reason

    def _stop(self, reason):
        self._reason = self.reason or reason
        raise RuntimeError(self.reason)

    def _publish(self, start, end):
        # A partial program may change the interpretation of a whole page.
        # Rebuild from the physical result (NOR bitwise AND), never the packet.
        start &= -PAGE
        end = (end + PAGE - 1) & -PAGE
        try:
            data = self._decode(start, bytes(self.internal[start:end]))
            if type(data) is not bytes or len(data) != end - start:
                raise ValueError("storage decoder must return equal-length bytes")
            self.h.core.poke(board.FLASH + start - OFFSET, data)
        except Exception:
            self._reason = self.reason or "XIP refresh failed"
            raise

    def reset(self):
        """Drop volatile state (including cut hook) and enter the core at APP."""
        if self.external[MARKER:STAGE[0]] != _MARK_SECTOR and not _blank(self.external):
            raise ValueError("invalid marker or unowned nonblank staging area")
        if self.boot:
            for chip in (self.h.int_flash, self.h.ext_flash):
                if chip.selected and chip.cmd:
                    chip.record(complete=False)
        self.boot += 1
        self._reason = ""
        self.cut_after = None
        h = self.h = _RecoveryHarness(self)
        board._boot_harness(b"", raw=True, uart1_rx=True, native=self._native, recovery=h)
        h.variant = self.variant
        h.profile = "open-recovery-4-" + self.variant
        for address in range(OFFSET, len(self.internal), SECTOR):
            self._publish(address, address + SECTOR)
        # The loader leaves PA13 high. Start all active-low selects released.
        for pin in (13, board.CS_EXT_FLASH, board.CS_LCD, mini.PIN_CS):
            port = (pin >> 4) * 64
            h.gpio.write(port, 4, h.gpio.read(port, 4) | (1 << (pin & 15)))

        def check_tx(level):
            if h.rf.tx_writes and h is self.h:
                self._stop("modeled TX")

        h.gpio.watch(mini.PIN_CLK, check_tx, role="recovery-tx")


class _Nor(buses.SpiNor):
    """Buffer up to CS rising. Validate raw addresses before SpiNor can wrap."""

    def __init__(self, owner, name, data, jedec):
        super().__init__(data, jedec)
        self.owner, self.name, self.boot = owner, name, owner.boot
        self.denied = False

    def save(self):
        raise ValueError("recovery boards use cold reset, not snapshots")

    def load(self, state):
        raise ValueError("recovery boards use cold reset, not snapshots")

    def xfer(self, b):
        if self.selected and len(self.cmd) >= len(self.data) + 5:
            self.record(complete=False)
            self.cmd, self.wel, self.denied = [], 0, True
            self.owner._stop("oversized NOR command")
        if self.selected and (self.cmd[0] if self.cmd else b) == 0x35:
            # No protection bits set in synthetic status register 2.
            self.cmd.append(b)
            return 0 if len(self.cmd) > 1 else 0xff
        return super().xfer(b)

    def _range(self):
        c = self.cmd
        op = c[0]
        if op in (0x60, 0xC7):
            return None, 0, len(self.data)
        if op not in _ERASE and op not in (2, 3, 0x0B):
            return None, None, len(c) - 1
        requested = int.from_bytes(c[1:4], "big") if len(c) >= 4 else None
        if op in _ERASE:
            size = _ERASE[op]
            return requested, None if requested is None else requested & -size, size
        return requested, requested, max(0, len(c) - (5 if op == 0x0B else 4))

    def _allow(self, start, size):
        c = self.cmd
        op = c[0]
        if self.owner.reason:
            return False
        if op in (4, 6):
            return len(c) == 1
        if op in (5, 0x35, 0x9F):
            return True
        if start is None or not size or start + size > len(self.data):
            return False
        if op in (3, 0x0B):
            return True
        if not self.wel or op not in (2, 0x20):
            return False
        if op == 2 and start % PAGE + size > PAGE:
            return False
        if op == 0x20 and (len(c) != 4 or start != int.from_bytes(c[1:4], "big")):
            return False
        if self.name == "internal":
            return any(lo <= start and start + size <= hi for lo, hi in (SYSTEM, JOURNAL, SPARE))
        if start == MARKER:
            # Only claim an entirely blank area, exactly once.
            return _blank(self.data) and (op == 0x20 or bytes(c[4:]) == MARK)
        return (STAGE[0] <= start and start + size <= STAGE[1]
                and self.data[MARKER:STAGE[0]] == _MARK_SECTOR)

    def record(self, *, complete):
        requested, address, size = self._range()
        allowed = complete and self._allow(address, size)
        event = Operation(self.name, self.cmd[0], address, size, allowed, requested, self.boot, complete)
        self.owner.trace.append(event)
        return event

    def _end(self):
        if self.boot != self.owner.boot:
            raise RuntimeError("discarded recovery harness")
        if not self.cmd:
            return
        event = self.record(complete=True)
        if not event.allowed:
            self.cmd, self.wel, self.denied = [], 0, True
            self.owner._stop(f"denied {self.name} NOR command {event.op:#x}")
        super()._end()
        if event.op in (2, 0x20):
            if self.name == "internal":
                self.owner._publish(event.address, event.address + event.size)
            if self.owner.cut_after is not None and self.owner.cut_after(event):
                self.owner.trace[-1] = replace(event, cut=True)
                self.owner._stop("power cut")
