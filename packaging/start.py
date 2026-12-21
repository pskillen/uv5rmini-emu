#!/usr/bin/python3 -IB
"""Installed entry point shared by desktop, demo, worker and smoke check."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import uv5rmini_emu
import pi32v2_emu

try:
    pi32v2_emu.build(require_installed=True)
except (OSError, ValueError) as exc:
    raise SystemExit(f"Reinstall the Mini emulator. {exc}") from exc

if len(sys.argv) == 1:
    from uv5rmini_emu.desktop import main
    main(packaged=True)
elif sys.argv[1:] == ["--worker"]:
    from uv5rmini_emu.launcher import worker
    worker()
elif sys.argv[1:] == ["--check"]:
    from uv5rmini_emu.viewer_mini import check
    check()
else:
    raise SystemExit("Use uv5rmini-emu to open the desktop or --check to test the demo.")
