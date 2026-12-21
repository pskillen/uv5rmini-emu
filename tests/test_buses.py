"""Composed buses with caller-selected timing, wiring and local policies."""
import unittest

from pi32v2_emu import AC695N, Machine
from pi32v2_emu.ac695n import VIRT
from pi32v2_emu.buses import JlGpio, JlSpi, Lcd, SpiNor
from pi32v2_emu.encoding import enc
from uv5rmini_emu.mini import Keypad, RfChip, REG_RSSI, REG_STATUS


def command(slave, *data):
    slave.cs(0)
    reply = bytes(slave.xfer(b) for b in data)
    slave.cs(1)
    return reply


def memory():
    return bytearray([255]) * 65536


def panel(lcd, cmd, data):
    lcd.dc(0)
    lcd.xfer(cmd)
    lcd.dc(1)
    for byte in data:
        lcd.xfer(byte)


class Pins(unittest.TestCase):
    def test_edge_order_and_sampling(self):
        for local in (False, True):
            gpio = JlGpio(port_edges=local)
            keys = Keypad(gpio, rows=(4, None), cols=(18, 19), keys={"X": (0, 0), "Y": (1, 1)})
            gpio.write(72, 4, 12)
            events = []
            for pin in (4, 1, 1, 18, 19):
                gpio.watch(pin, lambda level, p=pin: events.append((p, level)))
            gpio.write(1, 1, 0x10012)
            self.assertEqual(gpio.read(0, 2), 18)
            high = [(1, 1), (1, 1), (4, 1)] if local else [(4, 1), (1, 1), (1, 1)]
            self.assertEqual(events, high)
            events.clear()
            keys.down("X")
            keys.down("Y")
            self.assertEqual(gpio.read(69, 1), 4)
            for v in (2, 2, 18):
                gpio.write(0, 2, v)
                self.assertEqual(gpio.read(68, 4), 4 if v == 18 else 0)
            keys.up("X")
            self.assertEqual(keys.pressed, {"Y"})
            keys.up()
            self.assertEqual(gpio.read(68, 4), 12)
            self.assertEqual(events, [(4, 0), (4, 1)] if local else
                             [(19, 0), (4, 0), (18, 0), (4, 1), (18, 1), (19, 1)])

    def test_bad_config(self):
        g = JlGpio()
        for args in (dict(cols=(6,)), dict(rows=(64,)), dict(keys={"A": (0, -1)})):
            self.assertRaises(ValueError, Keypad, g, **args)
        self.assertFalse(g.parts or g.sources)
        self.assertRaises(ValueError, RfChip, g, read_policy=print, policy_id="")

    def test_scripted_input(self):
        signal = []
        calls = []

        def policy(chip, reg, default):
            calls.append(reg)
            if signal and reg == REG_STATUS:
                return default | 8
            if signal and reg == REG_RSSI:
                return (default & ~511) | signal[0]
            return default

        rf = RfChip(JlGpio(), idle={22: 9}, read_policy=policy, policy_id="script-1")
        rf.rssi, rf.status, rf.regs[REG_RSSI] = 7, 4, 0xE000
        for expected in ((4, 0xE007), (12, 0xE100)):
            self.assertEqual((rf.value(REG_STATUS), rf.value(REG_RSSI)), expected)
            signal.append(256)
        self.assertEqual(rf.value(22), 9)
        rf.regs[22] = 1
        self.assertEqual(rf.value(22), 1)
        self.assertEqual(calls, [REG_STATUS, REG_RSSI] * 2 + [22, 22])
        signal[0] = 65536
        self.assertRaises(ValueError, rf.value, REG_RSSI)


def compose(events, *, port_edges=True, bulk=True, streaming=True, first_col=0, column=18,
            transform="reverse", policy="sample", guard="writes", role="select"):
    m = Machine()
    m.map_ram(0, 64)
    g = m.add_device(256, 256, JlGpio(port_edges=port_edges))
    m.keys = Keypad(g, rows=(None,), cols=(column,), keys={"K": (0, 0)})

    def sample(chip, reg, default):
        events.append(("read", reg))
        return default | 0x500

    def reverse(data):
        events.append(("rx", data))
        return data[::-1]

    m.rf = RfChip(g, read_policy=sample, policy_id=policy)
    m.flash = SpiNor(memory(), 0x123456, streaming=streaming, guard_id=guard,
                     on_write=lambda *args: events.append(args))
    m.lcd = Lcd(first_col=first_col)
    m.bus = m.add_device(512, 32, JlSpi([m.flash, m.lcd], bulk=bulk, rx_transform=reverse, transform_id=transform))
    g.write(0, 4, 8)
    g.watch(3, m.flash.cs, role=role)
    g.watch(3, lambda level: events.append(("cs", level)))
    m.gpio = g
    return m


def shift(g, bits):
    value = 0
    for bit in bits:
        g.write(128, 4, int(bit))
        g.write(0, 4, 8)
        g.write(0, 4, 1032)
        value = 2 * value + g.level(32)
    return value


class Replay(unittest.TestCase):
    def test_partial(self):
        src = compose([])
        src.keys.down("K")
        src.rf.rssi = 0x23
        src.gpio.write(128, 4, 2)
        shift(src.gpio, "11100111")
        src.gpio.write(136, 4, 1)
        high = shift(src.gpio, "0000")
        src.lcd.cs(0)
        panel(src.lcd, 42, (0, 32, 0, 32))
        panel(src.lcd, 44, (0x81,))
        src.lcd.cs(1)
        command(src.flash, 6)
        src.gpio.write(0, 4, 0)
        for b in (2, 0, 0, 0, 88):
            src.bus.write(8, 4, b)
        state = src.export_state()
        events = []
        dst = compose(events)
        for m in (src, dst, dst):
            events.clear()
            m.import_state(state)
            self.assertEqual(events, [])
            self.assertEqual(m.keys.pressed, {"K"})
            self.assertEqual(m.flash.data[0], 88)
            m.bus.write(8, 4, 89)
            m.gpio.write(0, 4, 8)
            self.assertEqual(high << 12 | shift(m.gpio, "0" * 12), 0x523)
            self.assertEqual((m.rf.reads, m.rf.tx_writes), (1, 0))
            m.gpio.write(128, 4, 2)
            m.gpio.write(136, 4, 0)
            shift(m.gpio, "10001100")
            m.gpio.write(0, 4, 0)
            for b in (3, 0, 0, 0):
                m.bus.write(8, 4, b)
            m.bus.write(0, 4, m.bus.RX)
            m.bus.write(16, 4, 2)
            self.assertEqual(m.dma_read(0, 2), b"YX")
            m.lcd.cs(0)
            m.lcd.xfer_many(b"\x24")
            self.assertEqual(m.lcd.pixel(0, 0), 0x8124)
            if m is src:
                expected = m.export_state()
            else:
                self.assertEqual(events, [(2, 0, 2), ("cs", 1), ("read", 12), ("cs", 0), ("rx", b"XY")])
                self.assertEqual(m.export_state(), expected)

    def test_mismatch(self):
        state = compose([]).export_state()
        for name, value in dict(port_edges=False, streaming=False, first_col=1, column=19,
                                bulk=False, transform="other", policy="other", guard="other", role=None).items():
            with self.subTest(name=name):
                target = compose([], **{name: value})
                before = target.export_state()
                self.assertRaises(ValueError, target.import_state, state)
                self.assertEqual(target.export_state(), before)


STORE = enc("st.w", b=0, d=1, n=0)


def wiring(drive_first, passive=None, local=True):
    m = Machine()
    m.map_rom(0, STORE)
    g = m.add_device(256, 256, JlGpio(port_edges=local))
    g.write(128, 4, 2)

    def drive(_):
        g.write(128, 4, 1)

    if passive is not None:
        g.watch(10, passive.append)
    if drive_first:
        g.watch(10, drive, role="drive-data")
    rf = RfChip(g)
    if not drive_first:
        g.watch(10, drive, role="drive-data")
    g.write(128, 4, 0)
    m.core.set_reg(0, 256)
    m.core.set_reg(1, 1024)
    return m, rf


class CallbackOrder(unittest.TestCase):
    def test_rf_interleaving(self):
        for local in (True, False):
            source, rf = wiring(True, local=local)
            state = source.export_state()
            other, wrong = wiring(False, local=local)
            other.core.set_reg(1, 99)
            before = other.export_state()
            self.assertRaises(ValueError, other.import_state, state)
            self.assertEqual(other.export_state(), before)
            self.assertFalse(wrong.bits)
            events = []
            dst, chip = wiring(True, events, local)
            dst.import_state(state)
            self.assertEqual(events, [])
            for m, part in ((source, rf), (dst, chip)):
                self.assertEqual(m.run_batches(1).steps, 1)
                self.assertEqual(part.bits, [1])
            self.assertEqual(events, [1])
            self.assertEqual(source.export_state(), dst.export_state())

    def test_passive_pin_order(self):
        # An earlier passive registration can move the clock ahead of CS
        # in global mode. In port mode it cannot affect dispatch order.
        for local in (False, True):
            source, _ = wiring(False, local=local)
            target, _ = wiring(False, [], local)
            state = source.export_state()
            if local:
                target.import_state(state)
            else:
                self.assertRaises(ValueError, target.import_state, state)

    def test_required_roles(self):
        g = JlGpio()
        RfChip(g)
        RfChip(g)
        self.assertEqual(len(set(g.roles)), 4)
        g.watch(3, print, role="select")
        before = g.config()
        for invalid in ("", 2, "select"):
            self.assertRaises(ValueError, g.watch, 3, print, role=invalid)
        self.assertEqual(g.config(), before)
