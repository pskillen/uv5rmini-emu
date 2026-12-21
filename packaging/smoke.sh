#!/bin/sh
# Run in a disposable, offline Ubuntu runtime container only.
set -eu
test -f /.dockerenv
test "${1:-}" = disposable-install
test ! -e /usr/bin/uv5rmini-emu
for tool in cc gcc git; do
    if command -v "$tool"; then exit 1; fi
done
test ! -d /usr/include/python3.12
app=/usr/bin/uv5rmini-emu
base=/usr/lib/uv5rmini-emu
export XDG_STATE_HOME="/home/ubuntu/My radios Δ"
run() {
    runuser -u ubuntu -- env CC=/bin/false PI32V2_EMU_BUILD=/proc/forbidden "$@"
}
dpkg -i /previous.deb
run "$app" --check
state="$XDG_STATE_HOME/uv5rmini-emu/radios/Office/current"
run mkdir -p "$(dirname "$state")"
run sh -c 'echo untouched > "$1"' sh "$state"
dpkg -i /candidate.deb
test "$(cat "$state")" = untouched
desktop-file-validate /usr/share/applications/uv5rmini-emu.desktop
cd /tmp
run "$app" --check
run timeout 60 xvfb-run -a sh -ec '
    uv5rmini-emu &
    pid=$!
    win=$(timeout 20 xdotool search --sync --onlyvisible --name "UV-5R Mini emulator" | head -1)
    test -n "$win"
    xdotool windowfocus "$win" key space
    panel=$(timeout 20 xdotool search --sync --onlyvisible --name "Hold UP for green" | head -1)
    test -n "$panel"
    xdotool windowfocus "$panel" keydown Up
    sleep 1
    xdotool keyup Up
    echo "GTK desktop opened its demo panel"
    # Xvfb has no window manager. Send the normal WM_DELETE_WINDOW
    # message to the panel and then the launcher, and require clean exit.
    python3 -I - "$panel" "$win" <<PY
import ctypes as c
import sys
import time
x = c.CDLL("libX11.so.6")
x.XOpenDisplay.restype = c.c_void_p
display = c.c_void_p(x.XOpenDisplay(None))
def atom(name):
    return x.XInternAtom(display, name, 0)
for window in map(int, sys.argv[1:]):
    event = (c.c_long * 24)(33, 0, 1, display.value, window, atom(b"WM_PROTOCOLS"),
                             32, atom(b"WM_DELETE_WINDOW"))
    x.XSendEvent(display, window, 0, 0, c.byref(event))
    x.XFlush(display)
    time.sleep(1)
PY
    wait "$pid"
'
# A packaged entry and its subprocess must both reject missing native files.
mv "$base/pi32v2_emu/_native" /tmp/native
for entry in --check --worker; do
    if run "$app" "$entry" </dev/null > /tmp/error 2>&1; then exit 1; fi
    grep 'missing installed native build' /tmp/error
done
mv /tmp/native "$base/pi32v2_emu/_native"
dpkg --purge uv5rmini-emu
test ! -e "$app"
test ! -e "$base"
test "$(cat "$state")" = untouched
echo "Upgrade and removal preserved user state"
