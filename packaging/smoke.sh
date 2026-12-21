#!/bin/sh
# Run in a disposable, offline Ubuntu runtime container only.
set -eu
test -f /.dockerenv
test "${1:-}" = disposable-install
test ! -e /usr/bin/uv5rmini-emu
! command -v cc
! command -v gcc
! command -v git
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
run xvfb-run -a sh -ec '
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
    kill "$pid"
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
