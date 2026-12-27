"""Check source or isolated installation without an ambient checkout."""
import sys
import unittest
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root), str(root / "tests")]
import uv5rmini_emu
import pi32v2_emu

for module in (uv5rmini_emu, pi32v2_emu):
    if Path(module.__file__).resolve().parent != root / module.__name__:
        raise SystemExit("unexpected module origin")
names = ["test_mini", "test_buses", "test_spi_clock", "test_viewer", "test_profile", "test_raw", "test_recovery", "test_open", "test_import", "test_mm9pdy", "test_mod_viewer", "test_saved", "test_calc", "test_calc_slot", "test_catalogue", "test_launcher"]
suite = unittest.defaultTestLoader.loadTestsFromNames(names)
result = unittest.TextTestRunner(verbosity=2).run(suite)
if result.skipped or not result.testsRun or not result.wasSuccessful() or "gi" in sys.modules:
    raise SystemExit(1)
