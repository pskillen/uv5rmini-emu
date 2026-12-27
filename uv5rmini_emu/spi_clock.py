"""Optional end-of-transfer timing on the Mini's shared SPI1 bus."""
from pi32v2_emu.buses import JlSpi


def enable_spi1(h, *, ticks_hz, source_hz, stall_at=None):
    """Enable once on a stopped board. Frequencies are modelling assumptions.

    stall_at freezes one transfer (one-based index since enable) for testing
    guest timeouts. Reset the board to discard a stall or protocol error.
    """
    spi = h.spi1
    if not isinstance(spi, MiniSpi1) or spi.clock is not None or h._active:
        raise ValueError("expected a stopped Mini with synchronous SPI1")
    for value in (ticks_hz, source_hz, 1 if stall_at is None else stall_at):
        if type(value) is not int or not 1 <= value < 2**64:
            raise ValueError("expected positive 64-bit clock rates and stall index")
    spi.clock = ticks_hz, source_hz, stall_at
    return spi


class MiniSpi1(JlSpi):
    """Keep the existing SPI register and slave models. Delay only delivery."""

    def __init__(self, flash, lcd, *, bulk=False):
        super().__init__([flash, lcd], bulk=bulk)
        self.flash, self.lcd = flash, lcd
        self.clock = self.deadline = self._pending = None
        self.started = self.completed = 0
        self.wire_ticks = self.timed_bytes = self.dma_bytes = 0
        self.error = ""

    @property
    def busy(self):
        return self._pending is not None

    def next_event(self):
        return self.deadline

    def _fail(self, reason):
        self.error = self.error or reason
        self._pending = self.deadline = None
        self.con &= ~self.DONE

    def _pins(self):
        return self.flash.selected, self.lcd.selected, self.lcd.data if self.lcd.selected else None

    def select(self, chip, level):
        # Resolve a due transfer against the *old* pin levels, including
        # when a host drives the pin exactly at the scheduler boundary.
        if self.busy:
            self.tick()
            if self.busy:
                self._fail("chip select changed during SPI1 transfer")
        chip.cs(level)

    def dc(self, level):
        if self.busy and self.lcd.selected and bool(level) != self.lcd.data:
            self.tick()
            if self.busy:
                self._fail("LCD D/C changed during SPI1 transfer")
        self.lcd.dc(level)

    def read(self, off, size):
        if self.busy:
            self.tick()
        return super().read(off, size)

    def write(self, off, size, value):
        if self.clock is None:
            return super().write(off, size, value)
        self.tick()
        if self.error:
            return
        reg = off & ~3
        value &= 0xFFFFFFFF
        if self.busy:
            if reg == 0 and value & ~(self.DONE | self.CLR) == self.con:
                return super().write(off, size, value)
            self._fail("conflicting write during SPI1 transfer")
            return
        if reg not in (8, 16) or (reg == 16 and value == 0):
            return super().write(off, size, value)

        if self.flash.selected and self.lcd.selected:
            self._fail("multiple SPI1 slaves selected")
            return
        count = value if reg == 16 else 1
        if count > 1 << 20:
            raise ValueError("SPI DMA exceeds 1 MiB")
        ticks_hz, source_hz, stall_at = self.clock
        duration = (8 * count * (self.baud + 1) * ticks_hz + source_hz - 1) // source_hz
        end = self.h.now + duration
        if end >= 2**64:
            raise ValueError("SPI1 deadline exceeds guest time range")
        spans = data = None
        if reg == 16:
            spans = self.h._dma(self.adr, count, bool(self.con & self.RX))
            data = self.h.dma_read(self.adr, count)
            self.cnt = count
        self.started += 1
        self.con &= ~self.DONE
        self._pending = reg, value, self._pins(), duration, spans, data
        if self.started != stall_at:
            self.deadline = end
            self.h.event_changed()

    def tick(self):
        if self.deadline is None or self.h.now < self.deadline:
            return
        reg, value, pins, duration, spans, data = self._pending
        if self._pins() != pins:
            self._fail("SPI1 pins changed before completion")
            return
        if reg == 16:
            try:
                stable = (spans == self.h._dma(self.adr, value, bool(self.con & self.RX))
                          and data == self.h.dma_read(self.adr, value))
            except ValueError:
                stable = False
            if not stable:
                self._fail("SPI1 DMA buffer changed before completion")
                return
        self._pending = self.deadline = None
        super().write(reg, 4, value)
        self.completed += 1
        self.wire_ticks += duration
        self.timed_bytes += value if reg == 16 else 1
        if reg == 16:
            self.dma_bytes += value

    def config(self):
        return super().config(), self.clock

    def save(self):
        return (super().save(), self.deadline, self._pending, self.started, self.completed,
                self.wire_ticks, self.timed_bytes, self.dma_bytes, self.error)

    def load(self, state):
        (base, self.deadline, self._pending, self.started, self.completed,
         self.wire_ticks, self.timed_bytes, self.dma_bytes, self.error) = state
        super().load(base)
