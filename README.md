# UV-5R Mini emulator

A local software model and interactive front panel for the Baofeng UV-5R Mini,
built on [pi32v2-emu](https://github.com/pskillen/pi32v2-emu).
No radio or firmware is included. This independent project has no affiliation
with the manufacturer.

Project code is licensed under GPL-3.0-only. See [LICENSE](LICENSE).

## Try the demo without a radio

Use Linux with Python 3.11–3.14, GCC and Make. Start in a fresh checkout.
The preparation step verifies the exact generic source files before placing
them in an ignored directory. No package registry or compiled emulator is needed.

```sh
git clone https://github.com/pskillen/pi32v2-emu.git ../mini-core
git -C ../mini-core checkout --detach e46b2e11414d0a7b0fa2b7b086daf31157933419
python3 -I prepare.py ../mini-core
make check
make viewer
```

Hold Up to turn the blue square green. This [synthetic demo](DEMO.md)
executes a short program that samples the keypad and draws via SPI.
For desktop use on Ubuntu install gir1.2-gtk-4.0, gir1.2-gdkpixbuf-2.0,
python3-gi and python3-gi-cairo. Tests and headless checks work without them.

## Open the desktop launcher

After preparation, run `make desktop` or `python3 -m uv5rmini_emu.desktop`
in the same Python environment. **Try demo** needs no firmware. Hold Up
to turn the square green, then close the panel to return.

1. Choose Open, stock or MM9PDY. Click **Choose firmware** or drop a local
   file on the button. Open and MM9PDY updates need Node.js and the
   [verified reader](#import-an-open-update-file) linked from the launcher. For an
   original MM9PDY base update, select the matching patch JSON too.
2. Leave the radio name blank for a temporary session, type a new name
   or pick an existing one. **Check files** verifies the profile, shows
   the variant and lists installed Open apps for a named radio. Reopen
   with the same firmware and profile each time.
3. Choose **Open radio**. Close the panel to save a named radio and return.
   **Restore previous** opens the prior generation. A clean close keeps it.
   Experimental mode requires explicit trust and only checks raw input
   format and size. It always uses temporary storage.
4. For a named Open radio, expand **Open apps and local catalogue**.
   Choose CALC or ANTENNA. **Install** and **Update** need a matching
   [compiled app](#run-calc-and-antenna-on-an-open-radio). **Launch** and
   **Remove** use the installed copy. The optional catalogue reads local
   manifests and labels tested versions. It does not build or fetch files.

The launcher starts a separate local process for each operation. The
spinner stays active during guest boots, app checks and panel sessions.
Close the radio panel before closing the launcher. The emulator never
connects to a physical radio or changes your input files.

## Keep a named radio on Linux

Add `--radio` and a name to any verified stock, Open or MM9PDY panel
command. For example, open two independent Open radios with the same
application:

```sh
python3 -m uv5rmini_emu.viewer --open firmware.bin --radio Home
python3 -m uv5rmini_emu.viewer --open firmware.bin --radio Office
```

Press A to switch sides on Home. Wait for the guest to finish saving,
then close the window. Run the first command again to cold boot Home with
its own settings. Office keeps its own storage. Always supply the same
profile and application when reopening a name. A verified update and
its identical raw application can be used interchangeably.

- **Reset** on the panel discards changes since opening the window, restores
  the opening state and pauses. It does not erase the last disk save.
- **Close and reopen** to save completed flash writes and reboot. Only
  the guest's writable virtual flash survives. CPU, memory, pressed keys
  and unfinished edits do not resume.
- **Factory reset** starts with fresh demo storage. **Restore previous**
  starts with the last backup, including after a damaged current save.
  Both actions apply to an existing radio and save on clean close.

```sh
python3 -m uv5rmini_emu.viewer --open firmware.bin --radio Home --factory-reset
python3 -m uv5rmini_emu.viewer --open firmware.bin --radio Home --restore-previous
```

Use 1–64 ASCII letters, digits, dashes or underscores, starting with a
letter or digit. A radio can only be open once. State lives under
`$XDG_STATE_HOME/uv5rmini-emu/radios` (normally
`~/.local/state/uv5rmini-emu/radios`). Use a private local directory.
One atomic file replacement saves both the current and previous changed
generations. Each has its own schema, identity, byte count and checksum.
Restoring a backup makes the displaced healthy save the next backup.
If the current record is damaged, recovery keeps the good backup.
Checksums detect damage but do not authenticate files from other people.
The emulator never stores your firmware file there. Simulated settings
can contain personal information. A radio with apps installed also
contains local copies of the apps in its simulated external flash.

Without `--radio`, closing the panel discards all changes. Automated
`--check` and experimental sessions always use disposable storage.

## Run a local stock image

If you already have an authorized raw stock application file, use

```sh
python3 -m uv5rmini_emu.viewer /path/to/app.bin --check
python3 -m uv5rmini_emu.viewer /path/to/app.bin
```

The first command checks the menu and reset without a desktop.
The second opens the rendered radio. Click the face or use the labelled
buttons and keyboard shortcuts. M opens Menu, Escape exits, V selects V/M,
A selects A/B, F is the lower side key (SK1), S the blue centre key (SK2).
Digits, star, number sign and the up/down arrows complete the 20 controls.
Pause and step inspect execution. Reset restores the initial display and pauses.
The knob and both PTT paddles are inert.

The default stock viewer accepts only exact NRFB v0.04 and NRF v0.27 raw app.bin images.
The [stock profile](uv5rmini_emu/radio.py) checks SHA-256 before running.
Update containers (.ufw), full dumps, patches, v0.05, MM9PDY, Open-UV5R-Mini
and separate app modules are unsupported here. No acquisition or conversion
is performed. A matching filename or visible version alone is insufficient.

This emulator runs trusted local code. It is not a security sandbox.
Flash, channels, calibration and fonts are simulated. There is no hardware,
cable or RF connection. The viewer stops on modeled transmit activity,
protected external writes or internal writes outside the VM region.
The boot ROM and loader are approximated. A stock-only breakpoint models a
successful loader handoff about five seconds after reset. It increments
`Radio.check_skips` without editing the image. Timing, signals, fonts,
display orientation and loader behaviour are approximations.

## Try the two tested Open builds

If you already have a trusted raw application from
[Open UV-5R Mini v1.0.22](https://github.com/MegaTheLEGEND/Open-UV5R-Mini/tree/v1.0.22),
open it with the separate Open profile.

```sh
python3 -m uv5rmini_emu.viewer --open /path/to/firmware.bin
python3 -m uv5rmini_emu.viewer --open /path/to/firmware.bin --check
```

Wait for the two frequency rows. Press M for Menu, Down to move from
Channel to Scan, then Escape to return. The headless check compares those
four LCD frames and reproduces the first frame after a cold reset.
The panel limits each turn to two simulated milliseconds to leave time for
redrawing. Allow several seconds for startup and hold a key briefly if needed.

The viewer identifies these exact raw builds by SHA-256.

| Build | File | SHA-256 |
| --- | --- | --- |
| NRF | firmware.bin | `2ca44e8d8f53519b6468ec04751276d0705b5885e47bdba4ce2913047ac08e01` |
| NRFB | firmware-nrfb.bin | `f861871b29961d99997d6090b131adaf315ca7f7d4d45255d539f5121e79232c` |

Both came from upstream commit `89a21f5` with build ID
`v1.0.22-c5e5edf`, the default feature set including FM and Bluetooth,
pi32v2-llvm 23.1.6-2 for Linux and the SDK libraries from `fdc018d`.
See the [upstream build instructions](https://github.com/MegaTheLEGEND/Open-UV5R-Mini/blob/v1.0.22/docs/BUILDING.md).
The upstream project and third-party libraries retain their own terms.
No firmware, SDK or compiler is included. Other versions, feature sets
and browser builds may produce different files. An identity mismatch stops
before execution. The experimental mode below has no Open-specific setup.

This profile starts the raw application directly and models its two
additional timers. A new radio has read-only internal flash. Its external flash starts blank
and permits page programming only for VFO and settings logs,
radio name and mode records. Erase, other writes and modeled transmit
activity stop the session. Use a named radio to keep changes on close.
Missing calibration can cause a warning or empty battery indicator.
Boot and basic navigation were tested. App installation, firmware updates,
RF, Bluetooth and audio operation are outside this check.

### Browse Open apps

Use a local [UV-5R-Mini-Apps checkout](https://github.com/MegaTheLEGEND/UV-5R-Mini-Apps)
at either revision in the table below. The catalogue checks the complete
set of manifests and shows the title, version and compatibility with
Open v1.0.22. It reads only local metadata and never runs build scripts.

```sh
python3 -m uv5rmini_emu.catalogue /path/to/UV-5R-Mini-Apps
```

Only entries with a verified build hash can be installed. Supply the local
binary separately. Its exact contents are checked again at installation.
Other rows are unverified, including ANTENNA 1.2.

### Run CALC and ANTENNA on an Open radio

This developer tool exercises the Open updater over a simulated cable.
It presses MENU on the virtual keypad, checks the guest's
inventory, then cold boots with the same virtual flash and checks again.
It takes no action on a physical radio. Add `--radio Home` to keep the
app or omit it for a temporary check. Use `--play` to open CALC directly.

Use your own trusted local builds. The tool accepts the exact Open
firmware above and the following three builds. For each version put the matching
UV-5R-Mini-Apps checkout beside the [Open v1.0.22 checkout](https://github.com/MegaTheLEGEND/Open-UV5R-Mini/tree/v1.0.22).

| App source | Size | Module SHA-256 |
| --- | ---: | --- |
| [ANTENNA 1.1](https://github.com/MegaTheLEGEND/UV-5R-Mini-Apps/tree/912cbe36f40be09b1903bbbac4547855cfdd4ad5/antenna) | 1,212 | `2d836dcc91b292707260ec253f6413aa3f8820c723302054a05debb3a44806d0` |
| [CALC 1.0](https://github.com/MegaTheLEGEND/UV-5R-Mini-Apps/tree/912cbe36f40be09b1903bbbac4547855cfdd4ad5/calc) | 4,192 | `64e73728b0bd25065261f754910f5a477011db7e9ed1e24dff68bb912bd47406` |
| [CALC 1.1](https://github.com/MegaTheLEGEND/UV-5R-Mini-Apps/tree/3305de9a0d5ea50d5c16d84e3bc2379c32700c77/calc) | 4,172 | `8e10520e73590de8e86cefdc3e878fcb0cc7f8d84db649b9312fdff4a2cb2c79` |

With the upstream [site toolchain](https://github.com/MegaTheLEGEND/Open-UV5R-Mini/blob/v1.0.22/web/tools/mksite.py)
prepared under build/site/toolchain, run this in that Open checkout
(tested with Node.js 24). It creates calc.bin only if the file is absent.

```sh
node --input-type=module <<'JS'
import { buildExtra } from './tests/userbuild.mjs'
import { writeFileSync } from 'node:fs'
const calc = await buildExtra('calc')
writeFileSync('calc.bin', calc.data, {flag: 'wx'})
JS
sha256sum calc.bin
```

Check the hash against the table. If building both, move the first
output to a versioned name before building the second.
Different app, compiler or system sources may produce a different file.
From the emulator checkout run

```sh
# First install on Home. Existing Open settings are preserved.
python3 -m uv5rmini_emu.calc /path/to/firmware.bin /path/to/calc.bin --radio Home

# On later launches, supply only the same firmware and radio name.
python3 -m uv5rmini_emu.calc /path/to/firmware.bin --radio Home --play
```

Allow about a minute for installation and two virtual restarts. The
calculator opens at zero. Try **2**, **Up** (plus), **3**, **Menu**
(equals). The display should read **5**. Panel Reset returns to the
opening calculator screen. Use `--launch` instead of `--play` for a
headless check of that calculation and a second launch from cache.
Omit both flags to stop after the inventory check.

You can also open the regular panel with
`python3 -m uv5rmini_emu.viewer --open /path/to/firmware.bin --radio Home`
and choose **Menu → Apps → CALC**. A different radio name starts
independently. Factory reset removes both apps and settings together.
Restore previous recovers the last changed generation.

For ANTENNA 1.1, use the same local build instructions with
`buildExtra('antenna')` and `antenna.bin`. Both apps can share one radio.
These commands install ANTENNA, reopen it and finally remove just that app.

```sh
python3 -m uv5rmini_emu.calc firmware.bin antenna.bin --radio Home --app antenna
python3 -m uv5rmini_emu.calc firmware.bin --radio Home --app antenna --play
python3 -m uv5rmini_emu.calc firmware.bin --radio Home --app antenna --remove
```

The ANTENNA launch check enters **145500** and checks the guest display
at 145.500 MHz before rebooting. The panel reopens at the saved VFO
frequency. Use **Exit** to return to the app list.

### Update or remove CALC

To upgrade Home from 1.0 to 1.1, supply the newer file. The guest writes
the replacement before retiring the original. Hold SK2 in CALC to see the
revised key help. The launch check verifies this screen as well as the sum.

```sh
python3 -m uv5rmini_emu.calc firmware.bin calc-1.1.bin --radio Home --update --launch
```

To remove CALC while preserving the radio settings, run

```sh
python3 -m uv5rmini_emu.calc firmware.bin --radio Home --remove
```

The guest verifies its inventory after a cold boot before saving.
A failed operation leaves the previous save in place. Removal can leave
inactive app fragments in virtual flash and a complete copy in the backup.
Use the original install command to reinstall either version.

Earlier Open saves keep their settings and either installed CALC version.
The next changed save upgrades the format and keeps the displaced
state as the backup. Older emulator versions cannot open the upgraded
file. The emulator checks every shelf allocation and accepts at most
one CALC and one ANTENNA. Each session lets the guest rebuild its
temporary execution cache in up to three free internal sectors.

Only the guest updater creates external allocations. The emulator runs the verified Open
application's own storage routine in a separate CPU to model how the
stored bytes correspond to executable memory. Completed writes update
that memory immediately. It does not simulate cache delay. The launch
check reuses the first allocation on reboot and checks for extra writes. Other apps and firmware
updates remain unsupported.
The upstream app, compiler and SDK remain under their respective terms
and are not included here.

### Import an Open update file

If you have both files, use **firmware.bin** directly. It needs no extra
tools. The [upstream builder](https://megathelegend.github.io/Open-UV5R-Mini/flash.html)
offers **Download firmware.bin**. Check the hashes above before expecting
a browser build to match.

If you only have an Open `.ufw`, the viewer can read three specific
exports of the builds above. The variant in this table is the stock base
used to package the update. The two NRFB files run the same application.

| Base | File size | SHA-256 of complete update |
| --- | ---: | --- |
| NRF v0.27 | 520704 | `8920993bb3cbe32088deaeeae21ae7f41e3fb3fec3efca8bcc3c61e564976a91` |
| NRFB v0.04 | 520192 | `3511c66efefce948c59a66a110acc0ccee14ebe18ddae8823dc0922407314636` |
| NRFB v0.05 | 520704 | `1d366340ec09f209e49306ecb4be0bf09b85c9dfab4c2be89ef1e77a3aa11ab5` |

1. Install Node.js (tested with version 24).
2. Save [the exact ufw.js reader](https://raw.githubusercontent.com/MegaTheLEGEND/Open-UV5R-Mini/2543288c7a38339007d0e5b437038674621550f3/web/lib/ufw.js)
   from [Open UV-5R Mini](https://github.com/MegaTheLEGEND/Open-UV5R-Mini).
   This optional local tool has its own [licence](https://github.com/MegaTheLEGEND/Open-UV5R-Mini/blob/2543288c7a38339007d0e5b437038674621550f3/LICENSE.md).
3. Supply the saved file or that project's matching checkout.

```sh
python3 -m uv5rmini_emu.viewer --open /path/to/update.ufw --open-tools /path/to/ufw.js
```

Add `--check` for the same LCD navigation test. You can set
`UV5RMINI_OPEN_TOOLS` to the reader path instead of repeating the option.
The viewer verifies the whole update and reader before running Node locally.
It checks the reader's validation result and the application hash before
boot. It never connects to a radio, downloads a tool or writes out firmware.
Stock updates, modified files and other builds are rejected.

## Run MM9PDY Mini 1.1.2

Use an exact [local import](#check-a-local-mm9pdy-mini-112-import) from
the table below. The panel accepts an original stock and patch pair, a
completed update, or the raw application. For example, with NRF v0.27:

```sh
python3 -m uv5rmini_emu.viewer --mm9pdy stock.ufw --patch uv5rmini-fw-1.1.2-nrf-v0.27-hw1.7.patch.json --open-tools ufw.js
python3 -m uv5rmini_emu.viewer --mm9pdy completed.ufw --open-tools ufw.js
python3 -m uv5rmini_emu.viewer --mm9pdy app.bin
```

Allow several seconds for startup. From the home screen press M, Up
three times, then M. Check the two small lines under Hardware in Radio
Info for **MM9PDY mod** and the release name. Press Escape twice, then
Up to change from channel 1 to channel 2. Reset restores the initial
post-boot screen and pauses. Add `--check` to test those steps and the
complete Radio Info display without GTK.

These three builds use the simulated storage and ROM helpers for their
respective Mini bases. Each reaches the base's late loader check and
would otherwise stop responding on this synthetic board. Only after
verifying the release and its matching application, the emulator models
one successful loader handoff at that check. It removes the breakpoint
before the panel opens and leaves the application bytes intact. No
hardware, update loader or actual transmission is involved. The tests
cover basic navigation on demo channels.

## Check a local MM9PDY Mini 1.1.2 import

The separate import command verifies the application in memory, then
exits without booting firmware, saving a patched file or accessing a radio.

Use an original stock `.ufw` you are authorized to use and the matching
unchanged [MM9PDY release patch](https://github.com/pskillen/mm9pdy-firmware/tree/4ed09548074734cd2eba4a71f6f28a229b92db14/releases/baofeng-uv5rmini).
Download the raw JSON file for your base. The [release terms](https://github.com/pskillen/mm9pdy-firmware/blob/4ed09548074734cd2eba4a71f6f28a229b92db14/LICENSE.md)
apply. For updates, install Node.js and save the [Open UV-5R Mini reader](#import-an-open-update-file)
as described above.

| Original stock | Patch filename |
| --- | --- |
| NRF v0.27 | `uv5rmini-fw-1.1.2-nrf-v0.27-hw1.7.patch.json` |
| NRFB v0.04 | `uv5rmini-fw-1.1.2-nrfb-v0.04-hw1.7.patch.json` |
| NRFB v0.05 | `uv5rmini-fw-1.1.2-nrfb-v0.05-hw1.7.patch.json` |

```sh
python3 -m uv5rmini_emu.mm9pdy stock.ufw --patch uv5rmini-fw-1.1.2-nrf-v0.27-hw1.7.patch.json --open-tools ufw.js
```

With an existing exact 1.1.2 update, omit the patch and pass the completed
`.ufw` instead. For the exact raw MM9PDY application, omit both options.

```sh
python3 -m uv5rmini_emu.mm9pdy completed.ufw --open-tools ufw.js
python3 -m uv5rmini_emu.mm9pdy app.bin
```

The importer checks byte counts and SHA-256 at each stage against the
[three release records](uv5rmini_emu/mm9pdy.py). A stock input without
a patch reports which patch it needs. The Python API `mm9pdy.read`
accepts paths and returns the base name and verified application bytes
for a virtual radio. The importer leaves no firmware files behind.

## Experiment with a trusted raw application

For developers with their own PI32v2 Mini code, opt in explicitly. The
normal viewer still requires one of the two exact stock applications.

```sh
python3 -m uv5rmini_emu.viewer --experimental /path/to/app.bin --check
python3 -m uv5rmini_emu.viewer --experimental /path/to/app.bin
```

Supply flat application bytes (2 to 1,048,320 bytes) linked at 0x01e00100.
The loader rejects common container names and ELF/ZIP headers. It cannot
recognize every renamed or invalid file. Use only code you trust. This
mode provides no isolation from the host.

Execution begins directly at that address with reset registers, clear RAM,
erased virtual storage and no loader arguments, stock handoff, ROM helpers,
text hooks or counted-loop shortcuts. NOR program and erase are blocked.
Modeled transmit activity stops the session. Reset discards all state and
pauses at entry. No storage is saved.

The headless check runs at most 4,096 instructions and 4,096 clock counts.
Reaching that limit reports the program counter and says nothing about
whether the program boots. The panel keeps running in bounded slices until
paused or stopped. A fault shows the stop location, even with a blank LCD.
Code that needs a loader, writable flash or unmodeled peripherals may fail
or wait indefinitely. No additional firmware versions are verified here.

## Check SPI1 transfer timing in Python

SPI1 normally finishes each byte or DMA request immediately. For a timing
test, pause a trusted guest on a `Mini`, a `board.boot_harness` machine or
a recovery board's `b.h`. Enable timing once, for example at the start of
the display routine. The existing registers and byte count carry over.

```python
from uv5rmini_emu.spi_clock import enable_spi1

spi = enable_spi1(h, ticks_hz=48_000_000, source_hz=48_000_000)
result = h.run_batches(2_000_000)
print(result.reason, spi.completed, spi.timed_bytes, spi.wire_ticks, spi.error)
```

Both clocks are explicit assumptions. The first converts guest counts to
time. The second feeds the SPI divider. Each transfer takes
`ceil(8 × bytes × (BAUD + 1) × ticks_hz / source_hz)` guest counts.
With those clocks and BAUD set to 3, the model shifts 12 million bits per
second. Eleven command and parameter bytes plus 32,768 pixel bytes occupy
1,048,928 counts, about 21.85 ms. Drawing, gaps between transfers and
other bus traffic can add time. The model does not measure CPU speed,
panel refresh, tearing, DMA contention or actual hardware clock rates.

A BUF write or a nonzero CNT write clears CON bit 15 and starts a transfer.
The scheduler delivers the entire transfer at its deadline and sets bit
15 then. Write bit 14 to clear it. Zero count completes immediately.
The existing 1 MiB DMA limit applies. Use `run` or `run_batches` so device
events run. If a batch ends exactly at a deadline, the next scheduler
iteration or SPI1 register access services the event.

Poll for completion with a timeout before changing either chip select,
changing LCD D/C while selected, rewriting transfer registers or reusing
the DMA buffer. The model checks the DMA mapping and contents at both
ends of the transfer. A temporary change undone between checks can escape
detection. Selecting both slaves at submission or breaking these checks
sets a persistent `spi.error` string. The offending transfer is discarded,
DONE stays clear and further SPI1 writes are ignored. Completed transfers
and existing flash policies still apply. SPI0 stays synchronous.

To test a timeout, pass `stall_at=12` to hold the twelfth transfer since
enable indefinitely. A stall leaves `spi.busy` true, `spi.deadline` unset and
`spi.error` empty. In normal operation the deadline is an absolute guest
count. `started` and `completed` count requests since enable. `timed_bytes`,
`dma_bytes` and `wire_ticks` count all completed bytes, the DMA subset and
total completed wire time since enable. `bytes` includes earlier traffic.
Snapshots on supported boards preserve pending transfers and require
matching clock settings. Recovery reset drops pending work and timing.
Enable again on the fresh `b.h` if required.

The [synthetic guest tests](tests/test_spi_clock.py) show both a working
LCD transfer and what happens when the guest releases chip select early.

## Test Open layout 4 patch recovery in Python

The [recovery board](uv5rmini_emu/recovery.py) runs trusted test programs
in memory. It has no viewer, file importer, serial port or saved radio.
The [synthetic tests](tests/test_recovery.py) include a guest that programs
flash over SPI0. To stop after erasing the first system sector in your own
fixture, use a predicate on the physical address.

```python
from uv5rmini_emu.recovery import RecoveryBoard

b = RecoveryBoard("NRF", internal, external, decode=decode)
b.cut_after = lambda e: e.chip == "internal" and e.op == 0x20 and e.address == 0xA000
steps, why = b.h.run(1_000_000)
if b.reason == "power cut":
    b.reset()
```

Supply 1 MiB internal and 2 MiB external physical images as bytes or
bytearrays. The board copies them. Use `NRF` or `NRFB` to label a matching
fixture. The guest checks its own system header. Supply a pure
`decode(physical_address, stored_bytes)` returning equal-length bytes.
It must give consistent results on aligned 4 KiB sectors and 256-byte
pages. Physical 0x4000 appears at 0x01E00000. The board republishes
changed pages and sectors to that window as soon as chip select rises.

Every boot starts at 0x01E00100 with PA13 high for internal flash.
The loader profile keeps PD3. Drive keys via `b.h.keypad` and read
`b.h.lcd.frame`. Queue timed input with `b.h.uarts[1].receive(data, baud)`
and install an `on_send(data, baud)` callback on that UART to collect
output. Call `b.reset()` explicitly for a cold boot. It keeps
`b.internal`, `b.external` and `b.trace`. Reacquire the harness from
`b.h` and reattach callbacks, including any cut predicate.

Writes require write enable and either a single-page program or an aligned
4 KiB erase. The permitted physical ranges have exclusive ends.

| Chip | Use | Range |
| --- | --- | --- |
| Internal | System | 0xA000–0x56000 |
| Internal | Journal and spare | 0x6D000–0x6F000 |
| External | Ownership marker | 0xC9000–0xCA000 |
| External | Patch stage | 0xCA000–0x100000 |

The marker sector and stage must start entirely erased or have the exact
16-byte Open marker followed by an erased marker-sector tail. A guest can
claim blank space by writing that marker. Stage writes require ownership.

Unknown commands, forbidden changes, modeled RF transmission, failed XIP
refresh and injected cuts end the boot. A guest MMIO fault remains visible
in `b.h.core.mmio_error` and `b.reason` gives the stop reason. Further
`run`, `run_until`, `step` and `run_batches` calls execute zero instructions.
Direct CPU execution raises `RuntimeError`. Only a fresh `b.reset()` permits
execution again. Running a discarded harness also raises `RuntimeError`.

Inspect `b.trace` for the ordered commands across boots, including write
enables and rejected attempts. Each event records the chip, opcode, raw
requested address, permission, completion and injected cuts. For erases,
`address` and `size` describe the aligned block. For programs they preserve
the start and payload length. Use `event.spans` for the physical ranges
addressed, in first-touch order with exclusive ends and no duplicate bytes.
For example, a rejected two-byte program at 0x55FFF would target 0x55FFF
and 0x55F00 on the same page. Neither byte changes.

A reset discards an unfinished SPI packet. Cuts occur after a whole erase
or program. The model omits torn writes, physical timings and cache delays.
These tests establish no hardware recovery guarantee.

## Develop and install

The former `pi32v2_emu.Mini` import is now `from uv5rmini_emu import Mini`.
The board and demo modules are `uv5rmini_emu.mini` and
`uv5rmini_emu.viewer_mini`. Run `make demo-mini` here for the one-shot example.

The [dependency pin](uv5rmini_emu/dependency.json) records the generic commit,
tree, archive digest and source hashes. You can also pass the reviewed
generic source archive to prepare.py. Archive bytes depend on Python and zlib.
Use the checkout path for cross-version preparation. Keep both source trees
and the build cache trusted and stationary. For an isolated installation,
from a fresh virtual environment with pip, setuptools >=65 and wheel provisioned,
run the following in the prepared checkout.

```sh
python -m pip install --no-index --no-deps --no-build-isolation ../mini-core .
make check-dist
```

The installed commands work outside the checkout. The desktop still needs
access to the GTK bindings. The source preview in dist/ contains only the
companion and its tests. `make check-dist` rebuilds it, checks the reviewed
inventory and exercises both the unpacked sources and an isolated package
installation with the verified generic dependency. See [notices](NOTICE.md).

## Ubuntu 24.04 desktop package

For a tested preview on an Intel or AMD 64-bit Ubuntu 24.04 desktop,
open a successful [Mini workflow run](https://github.com/pskillen/uv5rmini-emu/actions/workflows/test.yml)
and download **uv5rmini-emu-ubuntu-24.04-amd64** under Artifacts.
GitHub requires sign-in for these temporary downloads. Use a trusted
run from this repository. Unzip into a new folder, then open the
`.deb` with your system's package installer. To verify and install
from that folder in a terminal, run

```sh
sha256sum -c SHA256SUMS
sudo apt install ./uv5rmini-emu_*_amd64.deb
```

Open **UV-5R Mini Emulator** from Applications. **Try demo** works
offline without extra files. Installing missing desktop dependencies
can require internet access. No compiler or checkout is needed at
runtime. Install Node.js separately for supported update files.
Use `uv5rmini-emu --check` for an offline synthetic test.

The package includes both matching source archives, notices and a
`build.json` record under `/usr/share/doc/uv5rmini-emu/`. Uninstalling
keeps your saved radios in your own state directory. Keep backups
before changing versions.

### Build and test the package

From a fresh checkout with Docker, Bash and Python 3.11 or later,
prepare the pinned generic checkout above and run

```sh
python3 -I ../mini-core/preview.py
bash packaging/check.sh ../mini-core/dist/pi32v2-emu.tar.gz dist/ubuntu
```

Choose a new output directory each time. Provisioning the two Ubuntu
images needs internet access. The build then runs offline twice and
compares all files. A disposable compiler-free container installs,
upgrades, opens the demo and removes the package without network access.
No host installation is performed. For an archive rebuild, unpack
`uv5rmini-emu.tar.gz` and run `python3 -I packaging/build.py OUTPUT
PATH_TO_GENERIC_ARCHIVE MINI_COMMIT EPOCH` inside the builder image.
Use the full Mini commit and epoch in `build.json`. Byte reproducibility
assumes the same build tools and system libraries.
