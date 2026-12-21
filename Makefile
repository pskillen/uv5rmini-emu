PYTHON ?= python3

.PHONY: check demo-mini viewer dist check-dist
check:
	$(PYTHON) -I tests/run.py
	$(PYTHON) -m uv5rmini_emu.viewer_mini --check

demo-mini:
	$(PYTHON) -I examples/mini.py

viewer:
	$(PYTHON) -m uv5rmini_emu.viewer_mini

dist:
	$(PYTHON) -I preview.py

check-dist:
	$(PYTHON) -I preview.py --check
