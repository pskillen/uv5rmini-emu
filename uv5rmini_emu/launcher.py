"""One desktop operation per child process, with the same policy as the CLI."""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from . import board, calc, mm9pdy, open_import, radio, saved, viewer, viewer_mini


@dataclass(frozen=True)
class Request:
    action: str
    mode: str = "open"
    firmware: str = ""
    reader: str = ""
    patch: str = ""
    name: str = ""
    trusted: bool = False
    app: str = "CALC"
    module: str = ""


def _file(path, label):
    if not path or not Path(path).is_file():
        raise ValueError(f"Choose a local {label} file.")
    return Path(path)


def _identify(req):
    path = _file(req.firmware, "firmware")
    tools = Path(req.reader) if req.reader else None
    if req.mode == "stock":
        data = viewer.stock(path)
        return data, None, "Stock " + radio.identify(data).name
    if req.mode == "open":
        data = open_import.read(path, tools)
        return data, None, "Open 1.0.22 · " + board.OPEN_BUILDS[sha256(data).hexdigest()]
    if req.mode == "mm9pdy":
        patch = _file(req.patch, "patch") if req.patch else None
        guest = mm9pdy.read(path, patch, tools)
        return guest.app, guest, "MM9PDY 1.1.2 · " + guest.base
    if req.mode == "experimental" and req.trusted and not req.name:
        return viewer.raw(path), None, "Experimental raw · size and format only, compatibility unknown"
    raise ValueError("Experimental mode requires a trusted raw file and temporary storage.")


def _inventory(external):
    labels = [r.label for r, _ in calc.apps(external).values()]
    return "Installed apps · " + (", ".join(labels) or "none")


def execute(req, progress):
    if req.action == "demo":
        viewer.viewer_gtk.show(viewer_mini.MiniSession())
        return "Demo closed. Choose a local file to run radio firmware."
    data, guest, label = _identify(req)
    if req.action == "check":
        if req.name:
            with saved.open_radio(req.name, req.mode, data) as store:
                label += " · " + req.name
                if req.mode == "open":
                    label += "\n" + _inventory(store.flash[1])
        return label
    if req.action in ("play", "restore"):
        progress(label + " · Starting the panel. Close its window to return.")
        if req.name:
            viewer.play_saved(req.name, req.mode, data, guest, restore=req.action == "restore")
            return label + " · Saved " + req.name
        if req.action == "restore":
            raise ValueError("Select a saved radio to restore.")
        if guest:
            viewer.run_mod(guest)
        elif req.mode == "stock":
            viewer.run(radio.boot(data), False)
        else:
            viewer.run_raw(data, False, open_mini=req.mode == "open")
        return label + " · Temporary session closed."
    if (req.mode != "open" or not req.name or req.app not in {r.name for r in calc.RELEASES}
            or req.action not in ("install", "update", "remove", "launch")):
        raise ValueError("Choose Open firmware and a radio name to manage apps.")
    module = None
    if req.action in ("install", "update"):
        with _file(req.module, "compiled app").open("rb") as stream:
            module = stream.read(max(r.size for r in calc.RELEASES) + 1)
    with saved.open_radio(req.name, "open", data) as store:
        progress(label + " · Checking " + req.app + " on the radio. This can take a minute.")
        h = calc.check(data, module, external=store.flash[1], name=req.app, launch=req.action == "launch",
                       remove=req.action == "remove", update=req.action == "update")
        if req.action == "launch":
            progress("Opening " + req.app + ". Close the panel to return.")
            calc._play(h, req.name, req.app)
        store.commit_board(h)
        return req.name + " saved. " + _inventory(h.ext_flash.data)


def worker():
    def send(text, kind="progress"):
        print(json.dumps([kind, text]), flush=True)
    try:
        send(execute(Request(**json.load(sys.stdin)), send), "done")
    except (OSError, ValueError, RuntimeError, radio.UnsafeAction, radio.RadioFault, SystemExit) as exc:
        message = str(exc).replace("--open-tools /path/to/ufw.js", "the local ufw.js reader")
        message = message.replace("--patch", "patch").replace("--app", "app").replace("--update", "Update")
        message = message.replace("--restore-previous", "Restore previous")
        if "damaged radio state" in message or "firmware mismatch" in message:
            message += ". Make sure the name, profile and original firmware match."
        send(message, "error")
        raise SystemExit(1) from None


# GTK panels own a blocking event loop. Keep them and slow guest boots off
# the launcher thread. Only this checkout or installed package is imported.
_BOOT = ("import sys;sys.path.insert(0,sys.argv[1]);"
         "from uv5rmini_emu.launcher import worker;worker()")


def invoke(req, progress, *, packaged=False):
    root = Path(__file__).resolve().parents[1]
    command = [sys.executable, "-I", "-B"]
    if packaged:
        command.extend([str(root / "start.py"), "--worker"])
    else:
        command.extend(["-c", _BOOT, str(root)])
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
        child.stdin.write(json.dumps(asdict(req)))
        child.stdin.close()
        result = error = None
        for line in child.stdout:
            kind, message = json.loads(line)
            if kind == "progress":
                progress(message)
            elif kind == "done":
                result = message
            elif kind == "error":
                error = message
        if child.wait() or not result:
            raise RuntimeError(error or "The radio stopped unexpectedly.")
        return result
