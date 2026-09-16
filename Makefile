# silomap Makefile
#
# This is the canonical "is this release solid?" entry point.
# ``make verify`` runs:
#   1. the stdlib-only test suite (no pytest required),
#   2. the synthetic bank fixture build,
#   3. the orchestrator end-to-end,
#   4. the CSV / Parquet / JSON exporters,
#   5. the offline map.html writer,
#   6. the air-gap probe,
#   7. a SHA-256 chain-of-custody over the artefacts.
#
# Targets are deliberately portable. ``make`` (GNU Make) is the only
# external dependency on POSIX; on Windows, ``make`` resolves to the
# one shipped with Git for Windows or with Strawberry Perl.
#
# Usage:
#   make verify    # the canonical "is this release solid?" check
#   make test      # just the test suite
#   make demo      # build the synthetic bank + run the demo
#   make fixtures  # build / rebuild the synthetic bank only
#   make clean     # remove artefacts
#   make help      # this help

SHELL := /usr/bin/env bash
PY   ?= python
PYTEST ?= $(PY)

OUT  ?= out
VENV ?= .venv

.DEFAULT_GOAL := help

.PHONY: help
help:
	@echo "silomap Makefile"
	@echo ""
	@echo "Targets:"
	@echo "  verify   - run the canonical release check"
	@echo "  test     - run the stdlib-only test suite"
	@echo "  demo     - build fixtures + run end-to-end demo into \$$OUT"
	@echo "  fixtures - build / rebuild the synthetic bank into \$$OUT/fixtures"
	@echo "  clean    - remove \$$OUT"
	@echo "  venv     - create a local virtualenv (uv-managed if available)"
	@echo "  air-gap  - verify the binary refuses outbound network calls"

.PHONY: venv
venv:
	@if command -v uv >/dev/null 2>&1; then \
		uv venv $(VENV) 2>/dev/null; \
		uv pip install --python $(VENV)/bin/python pyarrow pyyaml; \
	else \
		$(PY) -m venv $(VENV) || true; \
		$(PY) -m pip install pyarrow pyyaml; \
	fi

.PHONY: test
test:
	@$(PYTEST) scripts/run_tests.py -v

.PHONY: fixtures
fixtures:
	@$(PYTEST) -c "import tests.fixtures.synthetic_bank.build_fixture as bf, tempfile, pathlib; bf.build(pathlib.Path('$(OUT)/fixtures'))"

.PHONY: demo
demo: fixtures
	@$(PYTEST) -m silomap verify --out-dir $(OUT)

.PHONY: verify
verify: test
	@$(PYTEST) -m silomap check-air-gap
	@$(PYTEST) -m silomap verify --out-dir $(OUT)
	@echo "[make verify] all green."

.PHONY: air-gap
air-gap:
	@$(PYTEST) -m silomap check-air-gap

.PHONY: clean
clean:
	@rm -rf $(OUT)
	@echo "[make clean] removed $(OUT)/"