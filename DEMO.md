## Open the interactive Mini

Run `make viewer` in this checkout or `python3 -m uv5rmini_emu.viewer_mini`
after installation. The desktop window needs a graphical session and a
Python interpreter with GTK 4 and GdkPixbuf introspection, PyGObject and
Cairo integration. On Ubuntu these are provided by `gir1.2-gtk-4.0`,
`gir1.2-gdkpixbuf-2.0`, `python3-gi` and `python3-gi-cairo`. A virtual
environment may lack access to system bindings. No GUI libraries are needed
for the emulator or `python3 -m uv5rmini_emu.viewer_mini --check`.

Hold the Up arrow or the **Up** button. The guest turns its blue square
green on the next scan. The other buttons demonstrate key levels. Tab to a
key and hold Space to operate it without a mouse. Losing window focus
releases all keys. After focus loss or reset, held keyboard shortcuts stay
disarmed until the window sees a key-up. If you let go elsewhere, press and
release the indicated key once to rearm it. Space and Return operate the
focused keypad button first, then fall back to any assigned shortcut.

Pause freezes execution but still accepts key changes.
Step requests one instruction. Reset releases keys and leaves the display
blank and paused until you run the guest again. The demo runs one scan per
tick without a real-time target.

## Run the Mini example

From the checkout, run `make demo-mini`. To save the last frame locally, run
`python3 -I examples/mini.py --png up.png`. No board, image download or display server is required.

The [guest](examples/mini.py) sets the row outputs and samples PC4 once. A low bit picks
a green pixel buffer in RAM, a high bit picks blue. The program drives PB5 and P33 port R,
sends the column and row windows and starts an 8,192-byte SPI1 DMA. The LCD model interprets
those bytes. The host checks every pixel after restoring the same blank snapshot for released,
UP, DOWN and UP again. Expect a 64 by 64 square at (32,32), black elsewhere, and an ordered
low/high select pulse. Both runs reach idle after 149 instructions.

For a program of your own, supply its bytes and mapped address. This small example exercises
timed input while an idle guest sleeps.

```python
from uv5rmini_emu import Mini
from pi32v2_emu.encoding import enc

board = Mini(enc("idle"), base=0x400000, battery=512, history=64)
board.receive(rssi=177, status=2)
start = board.snapshot()
board.set_key("UP", True)
board.run(10)
board.restore(start)
result = board.press("DOWN", 48000)
assert result.now == 48000 and not board.keypad.pressed
```

* `set_key(name, bool)` changes the level without executing instructions. Use it before
  a one-shot scan. `press(name, counts)` advances by up to a positive integer number of model
  clocks, releasing even on early stop. See [KEYS](uv5rmini_emu/mini.py) for case-sensitive names.
  PA6–9 drive rows and PC2–5 sense active-low columns. Four keys connect directly to ground.
  There is no PTT input, debounce or ghosting.
* `gpio.watch(pin, fn)` and `p33.watch(register, fn)` call observers synchronously on changes.
  Pin numbers are 16 times the port index plus bit, starting with A at zero.
  `board.events` retains the last `history` GPIO changes as (clock, pin, level), disabled by
  default. Restore rewinds that buffer and all modeled state, including pending bus bytes.
  Callbacks stay attached and receive no restore edges. External logs remain caller-owned.
* `board.lcd.frame` holds 128 × 128 row-major RGB565 integers. `pixel(x, y)` and
  `region(x, y, width, height)` use top-left coordinates and return a word and a flat tuple
  respectively. `png()` returns bytes. The fixed orientation assumes a 32-column controller
  offset, inclusive windows (2A/2B hex), memory write (2C), high byte first, x increasing first.
  Other display commands are counted only. PB5 selects the panel, P33 register 0x99 bit 1
  selects data when high.
* `set_battery(0..1023)` sets raw ADC channel 6. `receive` supplies raw 9-bit RSSI
  (register 0x67) and 16-bit status (0x0C). The inferred serial model samples PC0 on rising
  PA10 while PC1 is low, MSB first, one address byte (bit 7 for read) then 16 bits.
  `rf.writes` retains recent register writes and `rf.tx_writes` counts two recognized
  state values. There is no physical RF, tuning, signal processing or safety guarantee.

### Bus assumptions

GPIO starts at 0x1E5000 with a 64-byte port stride. Use word accesses at offsets 0, 4, 8,
16 and 20 for output, input, direction (1 for input), pull-up and pull-down. Undriven
inputs default high unless pulled down alone. Selects start high, other outputs low.
SPI0 and SPI1 at 0x1E1C00 and 0x1E1D00 use control, baud, byte buffer, DMA address and
byte count at offsets 0, 4, 8, 12 and 16. Control bits 12/14/15 mean receive, clear done
and done. Transfers complete immediately without IRQ. Mini DMA requires one flat span up to
1 MiB. Unselected reads return 0xff. Simultaneous responses combine by bitwise AND.

PD3 selects the erased 1 MiB SPI0 NOR, PA3 the erased 2 MiB SPI1 NOR. Both have synthetic IDs
and independent storage from the executable image. Inspect `int_flash.writes` and
`ext_flash.writes` for (opcode, start, exclusive end). Enable writes (06 hex) before
page program (02), erase (81/20/52/D8) or chip erase (60/C7). Deselect commits the
operation. Programs clear bits and wrap within 256-byte pages. Reads (03/0B), ID (9F),
status (05), write disable (04) and ID response (AB) are modeled. Protection, busy timing
and power states are omitted. Bound guest execution and transaction sizes for trusted
inputs, as open transactions and write histories can grow.

The demo compares reference peripherals with explicit `native=("tick", "ipmask", "p33", "mmu")`.
Only P33 is actively exercised among those accelerators by the square program. GPIO,
SPI and pin devices use the same Python callbacks in both modes. These inferred models
support deterministic tests without claiming electrical or cycle accuracy.

* `Keypad(gpio, rows=(4, None), cols=(18,), keys={"X": (0, 0), "Y": (1, 0)})`
  connects X via pin 4 and Y directly to ground. Use `down(key)`, `up(key)` or
  `up()` to release all keys. Rows and columns must use distinct pins.
* `RfChip(gpio, idle={7: 3}, read_policy=sample, policy_id="script-v1")` supplies
  defaults for unwritten ordinary registers. The optional `sample(chip, register, value)`
  returns a 16-bit integer. A serial read latches it once after the address byte.
  Use this to script signal strength and status while keeping the pin protocol.
Use `python3 -m uv5rmini_emu.viewer_mini --check` for a finite headless replay.
The looping sample shares its guest with `make demo-mini`. It scans the
Exit/Down/Up/Menu row once per iteration and selects a green tile while UP
is held, blue otherwise. The guest writes a 64×64 square via SPI DMA.
The one-shot demo still ends with IDLE.
