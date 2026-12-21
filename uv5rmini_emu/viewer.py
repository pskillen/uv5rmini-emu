"""Rendered Mini panel for the generic GTK viewer."""
import argparse
from hashlib import sha256
from pathlib import Path

from pi32v2_emu import viewer, viewer_gtk
from . import board, calc, calc_slot, radio, keypad, mm9pdy, open_import, verify_dependency

verify_dependency((viewer.Controller.tick, "viewer"), (viewer_gtk.show, "viewer_gtk"))

ART = Path(__file__).with_name("mini.jpg")
ART_SHA256 = "c748623a64d63b2d9671ffcfe0d6cdb30e713b7aea56ef43bb3177d8cbb29adc"
ROWS = (("V/M", "SK2", "A/B"), ("MENU", "UP", "DOWN", "EXIT"),
        tuple("123*"), tuple("4560"), tuple("789#"), ("SK1",))
SHORTCUTS = {"V/M": "v", "SK2": "s", "A/B": "a", "MENU": "m", "UP": "Up",
             "DOWN": "Down", "EXIT": "Escape", "*": "asterisk", "#": "numbersign", "SK1": "f"}
LABELS = {"SK1": "SK1 · Side", "SK2": "SK2", "UP": "Up", "DOWN": "Down", "MENU": "Menu", "EXIT": "Exit"}


def stock(path):
    with path.open("rb") as stream:
        data = stream.read(radio.board.FLASH_SIZE + 1)
    radio.identify(data)
    return data


def rectangle(x, y, right, bottom):
    return viewer.Rect(x/1024, y/1536, right/1024, bottom/1536)


def panel(image):
    if (image.width, image.height) != (1024, 1536):
        raise ValueError("unexpected panel size")
    # Small lower side button only. The two large PTT paddles have no region.
    buttons = [("SK1", rectangle(103, 822, 145, 919)), ("V/M", rectangle(215, 779, 369, 888)),
               ("SK2", rectangle(389, 772, 645, 892)), ("A/B", rectangle(663, 779, 813, 888))]
    columns = ((212, 355), (374, 509), (526, 662), (680, 819))
    for row, y in zip(ROWS[1:5], (1011, 1116, 1222, 1330), strict=True):
        for key, (left, right) in zip(row, columns, strict=True):
            buttons.append((key, rectangle(left, y, right, y+93)))
    return viewer.Skin(image, rectangle(283, 259, 745, 721), tuple(buttons))


def artwork():
    data = ART.read_bytes()
    if sha256(data).hexdigest() != ART_SHA256:
        raise ValueError("unexpected Mini panel image")
    try:
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
    except (ImportError, ValueError) as exc:
        raise SystemExit("Mini viewer needs GTK 4, PyGObject, GdkPixbuf and Python Cairo bindings") from exc
    loader = GdkPixbuf.PixbufLoader.new_with_type("jpeg")
    loader.write(data)
    loader.close()
    image = loader.get_pixbuf()
    return panel(viewer.Frame(image.get_width(), image.get_height(), bytes(image.get_pixels())))


class Panel:
    stopped = False
    rate = 1000 * keypad.MS
    quantum = 16 * keypad.MS
    keys = tuple(tuple(viewer.Key(k, LABELS.get(k, k), SHORTCUTS.get(k, k)) for k in row) for row in ROWS)

    def set_key(self, key, down):
        if key not in keypad.KEYS or type(down) is not bool:
            raise ValueError("expected a Mini matrix key and a boolean level")
        if down and not self._safe():
            return
        self.h.keypad.set(key, down)

    def frame(self):
        lcd = self.h.lcd
        return viewer.Frame(lcd.W, lcd.H, b"".join(lcd.rgb()))


class MiniRadio(Panel):
    @property
    def h(self):
        return self.device.h

    def __init__(self, device, skin):
        self.device = device
        self.name = f"UV-5R Mini · {device.build.name}"
        self.skin = skin
        self.failure = None
        self._safe()
        self.initial = device.snapshot()

    def _safe(self):
        if self.failure:
            raise radio.UnsafeAction(self.failure)
        try:
            self.device.check_safe()
            return True
        except radio.UnsafeAction as exc:
            self.failure = str(exc)
            self.device.h.keypad.up()
            raise

    def advance(self, max_steps, max_counts):
        if not all(type(n) is int and 0 < n <= self.quantum for n in (max_steps, max_counts)):
            raise ValueError("invalid viewer quantum")
        self._safe()
        h = self.device.h
        start = h.now
        try:
            steps, reason = h.run(max_steps, until=start + max_counts)
        finally:
            self._safe()
        if reason not in ("steps", "time") or (not steps and h.now == start):
            self.stopped = True
        return viewer.Advance(steps, h.now - start, "budget" if reason == "steps" else reason)

    def reset(self):
        self.close()
        self.device.restore(self.initial)
        self._safe()

    def close(self):
        self.device.h.keypad.up()
        self._safe()


MAX_RAW = board.FLASH + board.FLASH_SIZE - board.APP


def raw(path):
    if path.suffix.lower() in {".ufw", ".elf", ".zip", ".json"}:
        raise ValueError("expected a raw application, not an update, executable container or patch")
    with path.open("rb") as stream:
        data = stream.read(MAX_RAW + 1)
    if data.startswith((b"\x7fELF", b"PK\x03\x04")):
        raise ValueError("expected a raw application, found ELF or ZIP")
    if not 2 <= len(data) <= MAX_RAW:
        raise ValueError(f"expected 2 to {MAX_RAW} raw application bytes")
    return data


class RawSession(Panel):
    """A cold board without a stock Radio, layout, text hooks or loader state."""
    name = "UV-5R Mini · Experimental raw"
    quantum = 4096

    def __init__(self, data, skin):
        self.data = bytes(data)
        self.skin = skin
        self._boot()

    def _boot(self):
        self.h = board.boot_harness(self.data, raw=True)
        self.reason = ""

    def _safe(self):
        if self.reason:
            return False
        h = self.h
        if h.rf.tx_writes:
            self.stop("modeled TX")
        elif h.int_flash.denied or self._unexpected_internal(h.int_flash):
            self.stop("internal NOR write")
        elif h.ext_flash.denied or self._unexpected_writes(h.ext_flash):
            self.stop("external NOR write")
        return not self.reason

    def _unexpected_internal(self, chip):
        return bool(chip.writes)

    def _unexpected_writes(self, chip):
        return bool(chip.writes)

    def stop(self, reason):
        self.stopped = True
        self.h.keypad.up()
        self.reason = f"{reason} at 0x{self.h.pc:08x}"

    def advance(self, max_steps, max_counts):
        if not all(type(n) is int and 0 < n <= self.quantum for n in (max_steps, max_counts)):
            raise ValueError("invalid viewer quantum")
        if not self._safe():
            return viewer.Advance(0, 0, self.reason)
        h = self.h
        start = h.now
        before = h.core.steps
        try:
            steps, reason = h.run(max_steps, until=start + max_counts)
        except (RuntimeError, ValueError) as exc:
            if self._safe():
                self.stop("model error")
                self.reason += "\n" + str(exc)[:96]
            return viewer.Advance(h.core.steps - before, h.now - start, self.reason)
        if self._safe() and reason not in ("steps", "time"):
            self.stop(reason)
            if reason == "fault":
                self.reason += "\n" + (str(h.core.mmio_error or h.error)[:96])
        return viewer.Advance(steps, h.now - start, self.reason or "budget")

    def reset(self):
        self.close()
        self._boot()

    def close(self):
        self.h.keypad.up()


class OpenSession(RawSession):
    # Long Open callbacks can keep the GTK timer continuously ready and
    # starve lower-priority redraws. Bound work even when the clock lags.
    quantum = 2 * keypad.MS

    def __init__(self, data, skin, *, flash=None):
        self._flash = flash
        super().__init__(data, skin)

    def _boot(self):
        has_app = self._flash is not None and tuple(calc.apps(self._flash[1]))
        self.h = board.boot_harness(self.data, open_mini=True, calc_run=has_app)
        if self._flash is not None:
            if not has_app:
                self.h.int_flash.data[:] = self._flash[0]
            self.h.ext_flash.data[:] = self._flash[1]
        self.name = "Open UV-5R Mini 1.0.22 · " + self.h.variant
        self.reason = ""

    def _unexpected_internal(self, chip):
        if isinstance(chip, calc_slot.Slot):
            return not chip.permits()
        return super()._unexpected_internal(chip)

    def _unexpected_writes(self, chip):
        return any(op != 2 or not chip.permitted(start, end - start)
                   for op, start, end in chip.writes)


def check_open(session):
    def run_ms(ms):
        remaining = ms * keypad.MS
        while remaining:
            part = min(session.quantum, remaining)
            result = session.advance(part, part)
            if session.reason or not result.counts:
                raise RuntimeError(session.reason or "Open guest made no progress")
            remaining -= result.counts
        return session.frame()

    # Compare rendered pixels. An unrelated status refresh must not count as a key response.
    idle = run_ms(3000)
    if sha256(idle.pixels).hexdigest() != "4a3c6e174386400e92fbbbbd0ad3e1e758e08473bccda633ced9608c72b97d8e":
        raise RuntimeError("unexpected Open home screen")
    for key, expected in (
        ("MENU", "e8e04cc284af5b9d664accf1dff5f92182a36ab2e9e8ee894a51a535c850f399"),
        ("DOWN", "d5a5cb41ace472d915c673ce11c83c8ed391703ab9f9c86d94d3d19ad8aeb527"),
        ("EXIT", "4477454b939028bd7fff2202ae156006fa1ad3964811a8e886c6a0d7c9822052"),
    ):
        session.set_key(key, True)
        run_ms(150)
        session.set_key(key, False)
        current = run_ms(300)
        if sha256(current.pixels).hexdigest() != expected:
            raise RuntimeError(f"unexpected Open LCD after {key}")
    session.reset()
    if run_ms(3000) != idle:
        raise RuntimeError("Open cold reset did not reproduce the initial LCD")
    print(session.name, "menu, selection, exit and cold reset passed")


def run_raw(data, check, *, open_mini=False):
    kind = OpenSession if open_mini else RawSession
    session = kind(data, None)
    try:
        if not check:
            session.skin = artwork()
            viewer_gtk.show(session)
            return
        if open_mini:
            return check_open(session)
        result = session.advance(session.quantum, session.quantum)
        if session.reason:
            raise RuntimeError(session.reason)
        print(f"{session.name}: limit reached after {result.steps} steps, "
              f"{result.counts} counts, PC 0x{session.h.pc:08x}")
    finally:
        session.close()


def run(device, check=False):
    session = MiniRadio(device, None if check else artwork())
    try:
        if check:
            control = viewer.Controller(session)
            start = control.frame()
            control.resume(0)
            control.down(1, "MENU")
            for i in range(1, 46):
                control.tick(i/100)
                if i == 15:
                    control.up(1)
            if control.reason or control.frame() == start or control.counts != 450*keypad.MS:
                raise RuntimeError("menu navigation failed")
            control.reset()
            if control.frame() != start:
                raise RuntimeError("display reset failed")
            print(session.name, "menu and reset passed")
        else:
            viewer_gtk.show(session)
    finally:
        session.close()


# Complete Radio Info frames include the mod's two small build lines, which
# aren't captured by the stock text layer. Compare the guest's LCD pixels.
_MOD_INFO = {
    "nrf-v0.27": "9b6ce18fb80fabca09f5bde1fcdc213b602e0c1dfc6ea5330af78d32311e3553",
    "nrfb-v0.04": "fe60c75d85c8200ba2c87e148aff1365ab832ff4e06e316234fba5037f79967e",
    "nrfb-v0.05": "0267e45241df1b0cef5c1dad419b372e6086d1da212e9bc7841b640c60280c6b",
}


def run_mod(guest, check=False):
    device = mm9pdy.boot(guest)
    session = MiniRadio(device, None if check else artwork())
    session.name = f"UV-5R Mini · MM9PDY 1.1.2 · {device.build.name}"
    try:
        if not check:
            viewer_gtk.show(session)
            return
        initial = session.frame()
        for key in ("MENU", "UP", "UP", "UP", "MENU"):
            device.press(key)
            device.check_safe()
        if device.screen().digest() != _MOD_INFO[device.build.name]:
            raise RuntimeError("unexpected MM9PDY Radio Info screen")
        for key in ("EXIT", "EXIT", "UP"):
            device.press(key)
            device.check_safe()
        if not device.screen().has("CH-002") or session.frame() == initial:
            raise RuntimeError("MM9PDY channel change failed")
        session.reset()
        if session.frame() != initial or session.h.keypad.pressed:
            raise RuntimeError("MM9PDY reset failed")
        print(session.name, "Radio Info, channel and reset passed (one synthetic loader handoff)")
    finally:
        session.close()


def run_saved(args):
    """Cold boot from the last committed NOR and save only a clean panel close."""
    guest = None
    if args.mm9pdy:
        guest = mm9pdy.read(args.app, args.patch, args.open_tools)
        mode, data = "mm9pdy", guest.app
    elif args.open:
        mode, data = "open", open_import.read(args.app, args.open_tools)
    else:
        mode, data = "stock", stock(args.app)

    play_saved(args.radio, mode, data, guest, factory=args.factory_reset, restore=args.restore_previous)


def play_saved(name, mode, data, guest=None, *, factory=False, restore=False):
    from .saved import open_radio

    with open_radio(name, mode, data, factory=factory, restore=restore) as store:
        if mode == "open":
            session = OpenSession(data, artwork(), flash=store.flash)
        elif mode == "mm9pdy":
            session = MiniRadio(mm9pdy._boot(guest, store.flash), artwork())
            session.name = f"UV-5R Mini · MM9PDY 1.1.2 · {guest.base}"
        else:
            session = MiniRadio(radio._boot(data, store.flash), artwork())
        session.name = name + " · " + session.name
        try:
            viewer_gtk.show(session)
        finally:
            session.close()
        if not session._safe() or session.stopped:
            raise RuntimeError("radio stopped, previous save retained")
        store.commit_board(session.h)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("app", type=Path, help="trusted local Mini application or verified update")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--open", action="store_true", help="run a tested Open UV-5R Mini v1.0.22 raw build or update")
    mode.add_argument("--mm9pdy", action="store_true", help="run an exact MM9PDY Mini 1.1.2 build")
    parser.add_argument("--patch", type=Path, help="matching MM9PDY release patch for an original stock update")
    mode.add_argument("--experimental", action="store_true", help="run trusted raw code without stock boot support")
    parser.add_argument("--open-tools", type=Path, help="local Open checkout or ufw.js for update files")
    parser.add_argument("--radio", help="open or create a named local virtual radio")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--factory-reset", action="store_true", help="start a saved radio with fresh storage")
    action.add_argument("--restore-previous", action="store_true", help="open the previous saved generation")
    parser.add_argument("--check", action="store_true", help="headless navigation test or one experimental time slice")
    args = parser.parse_args()
    try:
        if args.open_tools and not (args.open or args.mm9pdy):
            parser.error("--open-tools requires --open or --mm9pdy")
        if args.patch and not args.mm9pdy:
            parser.error("--patch requires --mm9pdy")
        if (args.factory_reset or args.restore_previous) and not args.radio:
            parser.error("reset and restore require --radio")
        if args.radio is not None:
            if args.check or args.experimental:
                parser.error("--radio requires an interactive, verified firmware profile")
            run_saved(args)
        elif args.mm9pdy:
            run_mod(mm9pdy.read(args.app, args.patch, args.open_tools), args.check)
        elif args.open:
            run_raw(open_import.read(args.app, args.open_tools), args.check, open_mini=True)
        elif args.experimental:
            run_raw(raw(args.app), args.check)
        else:
            run(radio.boot(stock(args.app)), args.check)
    except (OSError, ValueError, RuntimeError, radio.UnsafeAction, radio.RadioFault) as exc:
        raise SystemExit(f"Mini viewer: {exc}") from exc


if __name__ == "__main__":
    main()
