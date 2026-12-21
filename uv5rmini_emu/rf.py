"""Scripted signal levels for the simulated RF chip."""
from .mini import PIN_DATA, PIN_CS, PIN_CLK, REG_STATUS, REG_RSSI, REG_STATE, TX_STATES, MAX_WRITES

REG_FREQ_LO, REG_FREQ_HI = 0x38, 0x39
SQUELCH_OPEN = 0x02                  # status bit 1
BUSY_RSSI = 140                      # raw, about -90 dBm
SIGNAL_TOLERANCE = 100               # 10 Hz units: a scripted signal is heard within 1 kHz (channels are 6.25 kHz apart)


class SignalPolicy:
    def freq(self):
        """The tuned frequency, 10 Hz units (registers 0x39:0x38)."""
        return (self.regs.get(REG_FREQ_HI, 0) << 16) | self.regs.get(REG_FREQ_LO, 0)

    def on_signal(self):
        """The scripted signal's frequency the chip is tuned to, within SIGNAL_TOLERANCE, else None. The app adds the
        calibration's frequency trim (0xF216) to what it writes, so a radio's own calibration tunes up to a few
        hundred Hz off the channel; the demo's centred trim tunes exactly."""
        f = self.freq()
        if f in self.signals:
            return f
        near = [s for s in self.signals if abs(s - f) <= SIGNAL_TOLERANCE]
        return min(near, key=lambda s: abs(s - f)) if near else None

    def level(self):
        """The raw RSSI now: the scripted signal on the tuned frequency, else `rssi`."""
        s = self.on_signal()
        return self.rssi if s is None else self.signals[s]

    def value(self, reg):
        if reg == REG_RSSI:
            return (self.regs.get(reg, 0) & ~0x1FF) | (self.level() & 0x1FF)
        if reg == REG_STATUS:
            busy = SQUELCH_OPEN if self.on_signal() is not None and self.level() >= self.busy_rssi else 0
            return (self.status | busy) & 0xFFFF
        return self.regs.get(reg, self.idle.get(reg, 0))
