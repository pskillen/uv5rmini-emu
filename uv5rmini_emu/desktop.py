"""Linux GTK launcher for the UV-5R Mini emulator."""
from pathlib import Path
from threading import Thread

from . import calc, catalogue, launcher, saved

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk
except (ImportError, ValueError) as error:
    raise SystemExit("Install GTK 4, PyGObject and Python Cairo to open the desktop launcher.") from error


MODES = {
    "open": ("Open UV-5R Mini 1.0.22", "Use a tested NRF or NRFB firmware.bin or .ufw update."),
    "stock": ("Stock Mini", "Use a raw app.bin from NRFB v0.04 or NRF v0.27. Stock updates cannot run directly."),
    "mm9pdy": ("MM9PDY 1.1.2", "Use a completed update or raw app, or pair a stock .ufw with its matching patch."),
    "experimental": ("Experimental raw", "Developer builds may stop or show a blank screen. Temporary storage only."),
}
READER = "https://raw.githubusercontent.com/MegaTheLEGEND/Open-UV5R-Mini/2543288c7a38339007d0e5b437038674621550f3/web/lib/ufw.js"
PATCH = "https://github.com/pskillen/mm9pdy-firmware/tree/4ed09548074734cd2eba4a71f6f28a229b92db14/releases/baofeng-uv5rmini"


def box(*items, vertical=False, gap=8):
    row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, spacing=gap)
    for item in items:
        row.append(item)
    return row


def label(text, style=None):
    item = Gtk.Label(label=text, xalign=0, wrap=True, hexpand=True)
    if style:
        item.add_css_class(style)
    return item


def button(title, callback):
    item = Gtk.Button(label=title)
    item.connect("clicked", lambda *_: callback())
    return item


def link(title, uri):
    return Gtk.LinkButton(label=title, uri=uri)


class Picker:
    def __init__(self, parent, title, folder=False):
        self.parent, self.title, self.folder = parent, title, folder
        self.path = ""
        self.entry = button(title, self.browse)
        self.entry.set_hexpand(True)
        self.clear = button("Clear", lambda: self.set_path(""))
        self.clear.set_sensitive(False)
        self.row = box(self.entry, self.clear)
        drop = Gtk.DropTarget.new(Gio.File, Gdk.DragAction.COPY)
        drop.connect("drop", lambda _, file, x, y: self.accept(file))
        self.row.add_controller(drop)

    def set_path(self, path):
        self.path = path
        if self is self.parent.firmware:
            self.parent.trust.set_active(False)
        if self is self.parent.folder:
            self.parent.rows.set_visible(False)
        self.parent.status.set_text("Selection changed. Check the files before opening.")
        name = Path(path).name if path else ""
        self.entry.set_label(self.title + ("  ·  " + name[:35] if name else ""))
        self.entry.set_tooltip_text(path or "Choose or drop a local file here")
        self.clear.set_sensitive(bool(path))

    def accept(self, file):
        path = file.get_path() if file else None
        if not path or not (Path(path).is_dir() if self.folder else Path(path).is_file()):
            self.parent.status.set_text("Choose a local folder." if self.folder else "Choose a regular local file.")
            return False
        self.set_path(path)
        return True

    def browse(self):
        action = Gtk.FileChooserAction.SELECT_FOLDER if self.folder else Gtk.FileChooserAction.OPEN
        self.dialog = Gtk.FileChooserDialog(title=self.title, transient_for=self.parent.window,
                                            action=action, modal=True)
        self.dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Select", Gtk.ResponseType.ACCEPT)
        self.dialog.set_default_response(Gtk.ResponseType.ACCEPT)

        def response(dialog, code):
            if code == Gtk.ResponseType.ACCEPT:
                self.accept(dialog.get_file())
            dialog.destroy()
            self.dialog = None

        self.dialog.connect("response", response)
        self.dialog.present()


class Desktop:
    def __init__(self, app, *, packaged=False):
        self.packaged = packaged
        self.window = Gtk.ApplicationWindow(application=app, title="UV-5R Mini emulator")
        self.window.set_default_size(650, 680)
        self.busy = False
        self.window.connect("close-request", lambda *_: self.busy)
        self.status = label("Ready. No radio connection is needed.")
        self.status.set_selectable(True)
        self.spinner = Gtk.Spinner()
        self.demo = button("Try demo", lambda: self.start("demo"))
        header = box(label("UV-5R Mini", "title-1"), self.demo)
        self.mode = Gtk.ComboBoxText()
        for key, (title, _) in MODES.items():
            self.mode.append(key, title)
        self.hint = label("", "dim-label")
        self.firmware = Picker(self, "Choose firmware")
        self.reader = Picker(self, "Choose ufw.js")
        self.patch = Picker(self, "Choose patch JSON")
        self.trust = Gtk.CheckButton(label="I trust this raw program and understand it is unverified")
        self.tools = box(self.reader.row, box(label("Only .ufw updates need Node.js and the exact reader.", "dim-label"),
                                             link("Get ufw.js", READER)), vertical=True, gap=2)
        self.mod = box(self.patch.row, link("Find a matching release patch", PATCH), vertical=True, gap=2)
        self.open_link = link("Get Open firmware.bin", "https://megathelegend.github.io/Open-UV5R-Mini/flash.html")

        self.radios = Gtk.ComboBoxText.new_with_entry()
        self.name = self.radios.get_child()
        self.name.set_placeholder_text("Choose or type a name · blank for temporary")
        self.radios.set_hexpand(True)
        self.name.connect("changed", lambda *_: self.restore.set_sensitive(bool(self.name.get_text().strip())))
        self.restore = button("Restore previous…", lambda: self.confirm("restore"))
        self.restore.set_sensitive(False)
        self.storage = box(label("Virtual radio", "heading"), box(self.radios, self.restore),
                           label("A name saves settings and apps on this computer. Reopen with the same firmware.",
                                 "dim-label"), vertical=True, gap=5)
        self.apps = self.app_controls()
        self.form = box(header, label("No firmware yet? Try the demo and hold Up to turn the blue square green."),
                        Gtk.Separator(), label("Firmware", "heading"), box(self.mode, self.open_link),
                        self.hint, self.firmware.row, self.trust, self.mod, self.tools, Gtk.Separator(),
                        self.storage, self.apps, vertical=True, gap=10)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(self.form)
        self.check = button("Check files", lambda: self.start("check"))
        self.play = button("Open radio", lambda: self.start("play"))
        self.play.add_css_class("suggested-action")
        self.actions = box(self.check, self.play)
        content = box(scroll, Gtk.Separator(), box(self.spinner, self.status), self.actions, vertical=True, gap=12)
        for edge in ("top", "bottom", "start", "end"):
            getattr(content, "set_margin_" + edge)(20)
        self.window.set_child(content)
        self.mode.connect("changed", self.change)
        self.mode.set_active_id("open")
        self.refresh()

    def refresh(self):
        text = self.name.get_text()
        try:
            names = saved.names()
        except (ValueError, OSError) as exc:
            self.status.set_text(f"Cannot list saved radios. {exc}")
            return
        self.radios.remove_all()
        for name in names:
            self.radios.append_text(name)
        self.name.set_text(text)

    def change(self, combo):
        mode = combo.get_active_id()
        self.hint.set_text(MODES[mode][1])
        self.mod.set_visible(mode == "mm9pdy")
        self.tools.set_visible(mode in ("open", "mm9pdy"))
        self.storage.set_visible(mode != "experimental")
        self.trust.set_active(False)
        self.trust.set_visible(mode == "experimental")
        self.open_link.set_visible(mode == "open")
        self.apps.set_visible(mode == "open")
        self.status.set_text("Choose a file or drop it on the firmware button.")

    def app_controls(self):
        self.module = Picker(self, "Choose compiled app")
        self.app = Gtk.ComboBoxText()
        for name in sorted({r.name for r in calc.RELEASES}):
            versions = [r.label.split()[-1] for r in calc.RELEASES if r.name == name]
            self.app.append(name, name + " · tested " + ", ".join(versions))
        self.app.set_active_id("CALC")
        self.folder = Picker(self, "Choose Apps folder", True)
        self.rows = Gtk.ComboBoxText()
        self.rows.set_visible(False)
        self.app_buttons = {key: button(title, lambda k=key: self.start(k))
                            for key, title in (("install", "Install"), ("update", "Update"), ("launch", "Launch"))}
        self.app_buttons["remove"] = button("Remove…", lambda: self.confirm("remove"))
        group = Gtk.Expander(label="Open apps and local catalogue")
        group.set_child(box(label("Name the radio first. Install and update need a matching local app binary."),
                            self.app, self.module.row, box(*self.app_buttons.values()),
                            link("How to build the supported apps", "https://github.com/pskillen/uv5rmini-emu#run-calc-and-antenna-on-an-open-radio"),
                            Gtk.Separator(), label("Read-only catalogue · local UV-5R-Mini-Apps folder", "heading"),
                            self.folder.row, button("Read catalogue", self.browse_apps), self.rows,
                            link("Get Apps source", "https://github.com/MegaTheLEGEND/UV-5R-Mini-Apps/tree/912cbe36f40be09b1903bbbac4547855cfdd4ad5"),
                            vertical=True))
        return group

    def browse_apps(self):
        self.rows.remove_all()
        self.rows.set_visible(False)
        if not self.folder.path:
            self.status.set_text("Choose a local Apps folder first.")
            return
        try:
            revision, rows = catalogue.catalogue(self.folder.path)
        except (OSError, ValueError) as exc:
            self.status.set_text(str(exc))
            return
        for row in rows:
            self.rows.append_text(f"{row.title} {row.version} · " + ("tested build" if row.digest else "unverified"))
        self.rows.set_active(0)
        self.rows.set_visible(True)
        self.status.set_text(f"{len(rows)} apps at {revision[:7]}. Only tested builds can be installed.")

    def request(self, action):
        mode = self.mode.get_active_id()
        return launcher.Request(action, mode, self.firmware.path,
                                self.reader.path if mode in ("open", "mm9pdy") else "",
                                self.patch.path if mode == "mm9pdy" else "",
                                self.name.get_text().strip() if mode != "experimental" else "",
                                self.trust.get_active(), self.app.get_active_id(), self.module.path)

    def confirm(self, action):
        req = self.request(action)
        if not req.name:
            self.status.set_text("Choose a named radio first.")
            return
        message = (f"Remove {req.app} from {req.name}?" if action == "remove"
                   else f"Open the previous save for {req.name}? Closing the panel will keep that version.")
        dialog = Gtk.MessageDialog(transient_for=self.window, modal=True, text=message,
                                   buttons=Gtk.ButtonsType.OK_CANCEL)

        def respond(widget, code):
            widget.destroy()
            if code == Gtk.ResponseType.OK:
                self.start(action)

        dialog.connect("response", respond)
        dialog.present()

    def start(self, action):
        if self.busy:
            return
        req = self.request(action)
        self.busy = True
        self.form.set_sensitive(False)
        self.actions.set_sensitive(False)
        self.spinner.start()
        self.status.set_text("Hold Up in the demo. Close the panel to return." if action == "demo"
                             else "Checking the selected files…")

        def run():
            try:
                message = launcher.invoke(req, lambda text: GLib.idle_add(self.status.set_text, text),
                                          packaged=self.packaged)
            except (OSError, RuntimeError, ValueError) as exc:
                message = "Could not finish. " + str(exc)
            GLib.idle_add(self.finish, message)

        Thread(target=run).start()

    def finish(self, message):
        self.busy = False
        self.form.set_sensitive(True)
        self.actions.set_sensitive(True)
        self.spinner.stop()
        self.refresh()
        self.status.set_text(message)


def main(*, packaged=False):
    GLib.set_application_name("UV-5R Mini emulator")
    application = Gtk.Application(application_id="io.github.pskillen.UV5RMini")

    def activate(app):
        if app.get_active_window() is None:
            app.desktop = Desktop(app, packaged=packaged)
        app.desktop.window.present()

    application.connect("activate", activate)
    raise SystemExit(application.run(None))


if __name__ == "__main__":
    main()
