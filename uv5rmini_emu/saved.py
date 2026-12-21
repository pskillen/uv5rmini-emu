"""Local virtual radios. Only mutable NOR bytes survive a cold boot."""
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import os
from pathlib import Path
import re
import secrets
import stat

from . import board, calc, calc_slot, demo_spi, layouts, mm9pdy, radio

# Change the schema whenever the persisted ranges or their meanings change.
SCHEMA = b"MINI-NOR-1\0"
SINGLE = b"MINI-NOR-2\0"
REPLACEMENT = b"MINI-NOR-3\0"
OPEN_SCHEMA = b"MINI-NOR-4\0"
DIR = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY


NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


def names():
    """List candidate names only. Actual opens still check identity and lock."""
    try:
        fd = _directory(None)
    except FileNotFoundError:
        return []
    try:
        with os.scandir(fd) as entries:
            result = []
            for item in entries:
                if NAME.fullmatch(item.name) and item.is_dir(follow_symlinks=False):
                    child = os.open(item.name, DIR, dir_fd=fd)
                    try:
                        if stat.S_ISREG(os.stat("current", dir_fd=child, follow_symlinks=False).st_mode):
                            result.append(item.name)
                    except FileNotFoundError:
                        pass
                    finally:
                        os.close(child)
            return sorted(result)
    finally:
        os.close(fd)


def _directory(name):
    root = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state")
    if not root.is_absolute() or ".." in root.parts:
        raise ValueError("expected an absolute state directory without parent traversal")
    fd = os.open("/", DIR)
    try:
        parts = (*root.parts[1:], "uv5rmini-emu", "radios")
        if name is not None:
            parts += (name,)
        for part in parts:
            if name is not None:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                    os.fsync(fd)
                except FileExistsError:
                    pass
            child = os.open(part, DIR, dir_fd=fd)
            os.close(fd)
            fd = child
        meta = os.fstat(fd)
        if meta.st_uid != os.getuid() or meta.st_mode & 0o077:
            raise ValueError("radio directory must be private to the current user")
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read(fd, name, size):
    try:
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return None
    with os.fdopen(handle, "rb") as stream:
        meta = os.fstat(handle)
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_uid != os.getuid():
            raise ValueError("unsafe radio state file")
        return stream.read(size + 1)


def _replace(fd, name, data):
    temp = ".saving-" + secrets.token_hex(12)
    handle = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(handle)
        os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(temp, dir_fd=fd)
        except FileNotFoundError:
            pass


class _Store:
    def __init__(self, name, mode, app):
        digest = sha256(app).hexdigest()
        self._open = mode == "open"
        if mode == "open" and digest in board.OPEN_BUILDS:
            self._factory = (bytes(board.erased(board.INT_FLASH_SIZE)), bytes(board.erased(board.EXT_FLASH_SIZE)))
            self._ranges = [(1, lo, hi) for lo, hi in board.OpenSettings.ranges]
            self._ranges.append((1, calc.SHELF_START, calc.SHELF_END))
        else:
            if mode == "stock":
                base = radio.identify(app).name
            elif mode == "mm9pdy":
                base = next((r.base for r in mm9pdy.RELEASES if r.app_hash == digest), None)
                if base is None:
                    raise ValueError("unrecognized MM9PDY application")
            else:
                raise ValueError("saved radios require a verified firmware profile")
            layout = layouts.synthetic(base == "nrf-v0.27")
            self._factory = (layout.image, bytes(demo_spi.build()))
            self._ranges = [(0, *layout.vm), (1, 0, radio.EXT_PROTECTED)]
        self._identity = sha256(f"{name}/{mode}/{digest}".encode()).digest()
        self._header = (OPEN_SCHEMA if self._open else SCHEMA) + self._identity
        self._size = len(self._header) + sum(hi - lo for _, lo, hi in self._ranges) + 32
        self._schemas = {self._size: OPEN_SCHEMA if self._open else SCHEMA}
        if self._open:
            self._schemas[self._size - 0x3000] = REPLACEMENT
            self._schemas[self._size - 0x7000] = SINGLE
            self._schemas[self._size - len(calc.EMPTY)] = SCHEMA
        self._fd = None

    def _validate(self, record, size):
        if len(record) != size or sha256(record[:-32]).digest() != record[-32:]:
            return None
        header = self._schemas[size] + self._identity
        if not record.startswith(header):
            raise ValueError("radio schema, name or firmware mismatch")
        if size != self._size:
            data = self._header + record[len(header):-32] + calc.EMPTY[:self._size - size]
            record = data + sha256(data).digest()
        if self._open:
            try:
                image = record[-32 - len(calc.EMPTY):-32]
                entries = calc.records(image)
                active = entries.get("CALC")
                if size != self._size and ("ANTENNA" in entries or (active and active[1] not in (0x101000, 0x105000))):
                    return None
                if self._schemas[size] == SINGLE and image != calc.EMPTY and (
                        not active or active[0].version != 0x100):
                    return None
            except ValueError:
                return None
        return record

    def load(self, fd, factory, restore):
        self._fd = fd
        # Fixed slots, backup first so a truncated current can still be recovered.
        pair = _read(fd, "current", 2 * self._size)
        self._current = self._previous = None
        if pair is None:
            if factory or restore:
                raise ValueError("no saved radio, check the name")
            self.flash = self._factory
            return
        # Recognize intact pairs by length. For damaged/truncated pairs the
        # backup is first and carries its own schema, identity and checksum.
        size = next((n for n in self._schemas if 2 * n == len(pair)), None)
        if size is None or (restore and pair[:len(SCHEMA)] in self._schemas.values()):
            size = next((n for n, tag in self._schemas.items() if pair.startswith(tag)), self._size)
        self._current = self._validate(pair[size:], size)
        if restore:
            backup = pair[:size]
            if backup == bytes(size):
                raise ValueError("no previous save for this radio")
            self._previous = self._validate(backup, size)
            if self._previous is None:
                raise ValueError("damaged previous save")
            saved = self._previous
        elif self._current is None:
            raise ValueError("damaged radio state, try --restore-previous")
        else:
            saved = self._current
        if factory:
            self.flash = self._factory
            return
        flash = list(map(bytearray, self._factory))
        pos = len(self._header)
        for chip, lo, hi in self._ranges:
            flash[chip][lo:hi] = saved[pos:pos + hi - lo]
            pos += hi-lo
        self.flash = tuple(map(bytes, flash))

    def commit_board(self, h):
        internal = h.int_flash.data
        if isinstance(h.int_flash, calc_slot.Slot):
            if not self._open or not calc.apps(h.ext_flash.data):
                raise ValueError("unexpected app cache")
            h.int_flash.check_close()
            # Rebuild the executable cache through the guest on the next launch.
            internal = self._factory[0]
        self.commit(internal, h.ext_flash.data)

    def commit(self, internal, external):
        if self._fd is None:
            raise ValueError("radio is closed")
        if self._open:
            calc.records(external[calc.SHELF_START:calc.SHELF_END])
        flash = [bytearray(internal), bytearray(external)]
        data = bytearray(self._header)
        for chip, lo, hi in self._ranges:
            data.extend(flash[chip][lo:hi])
            flash[chip][lo:hi] = self._factory[chip][lo:hi]
        if tuple(flash) != self._factory or len(data) + 32 != self._size:
            raise ValueError("protected flash changed, radio was not saved")
        data.extend(sha256(data).digest())
        if data == self._current:
            return
        # Rotate a healthy current even on restore. During recovery the only
        # good record is the backup. Publish both slots in one atomic rename.
        previous = self._current or self._previous or bytes(self._size)
        _replace(self._fd, "current", previous + data)
        self._current = bytes(data)


@contextmanager
def open_radio(name, mode, app, *, factory=False, restore=False):
    """Hold one exclusive Linux directory lock for the full session."""
    if not NAME.fullmatch(name):
        raise ValueError("radio names use 1–64 letters, digits, underscores or dashes, starting with a letter or digit")
    if factory and restore:
        raise ValueError("choose factory reset or restore")
    store = _Store(name, mode, app)
    fd = _directory(name)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("radio already in use") from exc
        store.load(fd, factory, restore)
        yield store
    finally:
        store._fd = None
        os.close(fd)
