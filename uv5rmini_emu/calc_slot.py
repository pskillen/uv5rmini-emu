"""Internal NOR for the disposable, verified Open app launches."""
from hashlib import sha256

from pi32v2_emu import Program, buses
from . import board

# Open v1.0.22 module/map.h and the placement selected by MODULES_Ready
# on both supported images. The first allocation maps at XIP 0x01e3a000.
OFFSET = 0x4000
START = 0x3E000
XIP = board.FLASH + START - OFFSET
PAGES = {"CALC": 17, "ANTENNA": 5}


def allocation(name, start):
    # Erase, program body, header and finally the relocation stamp.
    stamp = start + 256 * PAGES[name]
    return (
        *((0x20, p, p + 4096) for p in range(start, stamp, 4096)),
        *((2, p, p + 256) for p in range(start + 256, stamp, 256)),
        (2, start, start + 256), (2, stamp, stamp + 32),
    )


WRITES = allocation("CALC", START)


def plans(names):
    if not names or len(names) != len(set(names)) or not set(names) <= PAGES.keys():
        raise ValueError("unknown app cache layout")
    for first in names:
        writes = allocation(first, START)
        yield writes
        for second in names:
            if second != first:
                yield writes + allocation(second, max(end for _, _, end in writes))


class Slot(buses.SpiNor):
    """Only the app cache may change. Publish completed writes to XIP."""

    def __init__(self, app, core, names=("CALC",)):
        self._plans = tuple(plans(names))
        self._cached = ()
        self.end = max(b for plan in self._plans for _, _, b in plan)
        self._reads = {0x4100: 32, 0x56000: 64}
        for plan in self._plans:
            for op, a, b in plan:
                if op == 2:
                    self._reads[a] = max(b - a, self._reads.get(a, 0))
        self._identity = sha256(app).hexdigest()
        if self._identity not in board.OPEN_BUILDS:
            raise ValueError("expected an exact Open application")
        if core.peek(XIP, self.end - START) != bytes(board.erased(self.end - START)):
            raise ValueError("app slot is occupied")
        super().__init__(board.erased(board.INT_FLASH_SIZE), board.INT_JEDEC,
                         on_write=self._publish, guard_id="open-calc-slot-1")
        self.denied = self._locked = False
        self._complete = None
        self._core = core
        # Use the verified application's own public flash-format routine
        # (patch/patch.h) in an isolated CPU. The live guest and its map
        # checks run independently. Both pinned ELFs have the same symbol.
        self._format = Program(app, base=board.APP, entry=board.APP, ram=[(0x1000, 8192)],
                               stack=(0x2000, 4096), sentinel=0x40000)
        for i in range(0, len(app), 4096):
            address = board.APP - board.FLASH + OFFSET + i
            block = app[i:i + 4096]
            self.data[address:address + len(block)] = self._stored_view(address, block)

        self._protected = self._protected_digest()
        self._initial = sha256(self.data[START:self.end]).digest()

    def _protected_digest(self):
        return sha256(self.data[:START] + self.data[self.end:]).digest()

    def permits(self, extra=()):
        prefix = self._cached + tuple(self.writes) + extra
        return any(plan[:len(prefix)] == prefix for plan in self._plans)

    def check_close(self):
        expected = self._complete if self.writes or self._locked else self._initial
        if (self.denied or (self.writes and self._cached + tuple(self.writes) not in self._plans)
                or self._protected != self._protected_digest()
                or expected != sha256(self.data[START:self.end]).digest()):
            raise ValueError("incomplete or damaged app cache, previous save retained")

    def config(self):
        return super().config(), self._identity, self._plans, self._cached

    def save(self):
        return super().save(), self._complete

    def load(self, state):
        nor, self._complete = state
        super().load(nor)

    def _stored_view(self, address, block):
        cpu = self._format.core
        cpu.poke(0x1000, block)
        self._format.call(0x01E212C8, address, 0x1000, len(block), budget=2_000_000)
        return cpu.peek(0x1000, len(block))

    def _publish(self, op, start, end):
        # Core.poke invalidates decoded instructions. This model has no
        # stale cache interval between CS rising and FLASH_DropCache.
        self._core.poke(XIP + start - START, self._stored_view(start, self.data[start:end]))

        if op is not None and self._cached + tuple(self.writes) in self._plans:
            self._complete = sha256(self.data[START:self.end]).digest()

    def restore_cache(self, previous):
        """Carry this session's completed cache across one cold reboot."""
        if (not isinstance(previous, Slot) or self._locked or self.writes or self.selected or self.denied
                or self._identity != previous._identity or previous.denied or previous.selected
                or previous._plans != self._plans or tuple(previous.writes) not in self._plans
                or previous._complete != sha256(previous.data[START:self.end]).digest()):
            raise ValueError("incomplete app cache")
        previous.check_close()
        self._locked = True
        self._cached = tuple(previous.writes)
        self._complete = previous._complete
        self.data[START:self.end] = previous.data[START:self.end]
        for start in range(START, self.end, 4096):
            self._publish(None, start, start + 4096)

    def xfer(self, b):
        if self.selected:
            c = self.cmd
            if (not c and b not in (2, 3, 5, 6, 0x20)) or len(c) >= 260:
                self.denied = True
            if len(c) >= 4 and c[0] == 3:
                # Check the original 24-bit address before SpiNor wraps it.
                if len(c) - 4 >= self._reads.get(int.from_bytes(c[1:4], "big"), 0):
                    self.denied = True
            if self.denied:
                self.wel = 0
                return 0xff
        return super().xfer(b)

    def cs(self, level):
        c = self.cmd
        if level and self.selected and self.wel and c and c[0] in (2, 0x20):
            start = int.from_bytes(c[1:4], "big")
            size = len(c) - 4
            if c[0] == 0x20 and size == 0:
                size = 4096
            if self.denied or not self.permits(((c[0], start, start + size),)):
                self.denied = True
                self.wel = 0
        super().cs(level)
