"""Mini key timing and scan codes."""
from .mini import ROW_PINS, COL_PINS, KEYS

SCAN = ((0, 3, 4, 2), (8, 7, 6, 5), (20, 19, 18, 17), (16, 15, 14, 13), (12, 11, 10, 9))

MS = 48_000                            # harness time units per millisecond: one unit is one count of the tick
                                       # timer's clock, 48 MHz (the app's clock word, RAM 0xD054 = 48,000,000)


def run_ms(h, ms, chunk=2_000_000):
    """Run the harness until exactly `ms` milliseconds of radio time have passed (time skipped while idle
    counts; an idle skip does not run past the end)."""
    end = h.now + int(ms * MS)
    while h.now < end:
        n, why = h.run(chunk, until=end)
        if why not in ("steps", "time", "idle"):
            raise RuntimeError(f"run stopped: {why} at {h.pc:#x} {h.error}")
        if n == 0 and why == "idle":
            raise RuntimeError("idle with no event to skip to")


def press(h, key, hold_ms=150, after_ms=300):
    """Press `key` for hold_ms (a short press: the app's debounce takes three 10 ms samples, a long press 1 s),
    release it, and let the UI run for after_ms."""
    h.keypad.down(key)
    run_ms(h, hold_ms)
    h.keypad.up(key)
    run_ms(h, after_ms)
