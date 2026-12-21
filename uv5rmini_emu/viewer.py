"""Rendered Mini panel for the generic GTK viewer."""
import argparse
from hashlib import sha256
from pathlib import Path

from pi32v2_emu import viewer, viewer_gtk
from . import radio, keypad, verify_dependency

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


class MiniRadio:
    rate = 1000 * keypad.MS
    quantum = 16 * keypad.MS
    keys = tuple(tuple(viewer.Key(k, LABELS.get(k, k), SHORTCUTS.get(k, k)) for k in row) for row in ROWS)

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
        except radio.UnsafeAction as exc:
            self.failure = str(exc)
            self.device.h.keypad.up()
            raise

    def set_key(self, key, down):
        if key not in keypad.KEYS or type(down) is not bool:
            raise ValueError("expected a Mini matrix key and a boolean level")
        if down:
            self._safe()
        self.device.h.keypad.set(key, down)

    def frame(self):
        lcd = self.device.h.lcd
        return viewer.Frame(lcd.W, lcd.H, b"".join(lcd.rgb()))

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
        return viewer.Advance(steps, h.now - start, "budget" if reason == "steps" else reason)

    def reset(self):
        self.close()
        self.device.restore(self.initial)
        self._safe()

    def close(self):
        self.device.h.keypad.up()
        self._safe()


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path, help="trusted stock v0.04 or v0.27 app.bin")
    parser.add_argument("--check", action="store_true", help="test navigation and reset without GTK")
    args = parser.parse_args()
    try:
        run(radio.boot(stock(args.app)), args.check)
    except (OSError, ValueError, RuntimeError, radio.UnsafeAction, radio.RadioFault) as exc:
        raise SystemExit(f"Mini viewer: {exc}") from exc


if __name__ == "__main__":
    main()
