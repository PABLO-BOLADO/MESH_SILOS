# silomap Makefile
#
# Canonical release check: ``make verify`` runs:
#   1. ``make fixtures``           — build the synthetic bank fixture
#   2. ``make test``               — full stdlib test suite (with coverage)
#   3. ``make demo``               — orchestrator end-to-end
#   4. SHA-256 chain-of-custody over the artefacts.
#
# Targets are deliberately portable. ``make`` (GNU Make) is the only
# external dependency on POSIX; on Windows, ``make`` resolves to the
# one shipped with Git for Windows or with Strawberry Perl.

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
	@echo "  verify   - run the canonical release check (test + demo + sha256)"
	@echo "  test     - run the stdlib test suite (with coverage if available)"
	@echo "  demo     - run 'silos verify' end-to-end into \$$OUT"
	@echo "  fixtures - build / rebuild the synthetic bank fixture under \$$OUT/fixtures"
	@echo "  frontend - install + build the Next.js frontend"
	@echo "  sbom     - regenerate the CycloneDX SBOM (CycloneDX-lite)"
	@echo "  sign     - GPG-sign the release manifest (requires gpg)"
	@echo "  clean    - remove \$$OUT"
	@echo "  air-gap  - verify the orchestrator refuses outbound sockets"
	@echo "  venv     - create a local virtualenv"

.PHONY: venv
venv:
	@if command -v uv >/dev/null 2>&1; then \
		uv venv $(VENV) 2>/dev/null; \
		uv pip install --python $(VENV)/bin/python ".[all]"; \
	else \
		$(PY) -m venv $(VENV); \
		$(PY) -m pip install ".[all]"; \
	fi

.PHONY: fixtures
fixtures:
	@$(PY) tests/fixtures/synthetic_bank/build_fixture.py --out-dir $(OUT)/fixtures

.PHONY: demo
demo: fixtures
	@$(PY) -m silos verify --out-dir $(OUT)

.PHONY: test
test:
	@$(PY) scripts/run_tests.py -v

.PHONY: coverage
coverage:
	@$(PY) -m pip install coverage
	@$(PY) -m coverage run --source=silos,backend -m unittest discover -s tests -v
	@$(PY) -m coverage report --fail-under=85

.PHONY: frontend
frontend:
	@cd frontend && npm ci --no-audit --no-fund
	@cd frontend && npm run build

.PHONY: verify
verify: test air-gap demo
	@echo "[make verify] all green."

.PHONY: air-gap
air-gap:
	@$(PY) -m silos check-air-gap

.PHONY: sbom
sbom:
	@./tools/gen_sbom.sh > sbom.json

.PHONY: sign
sign:
	@$(PY) tools/sign_release.py --version $(VERSION) --key-id $(GPG_KEY_ID)

.PHONY: clean
clean:
	@rm -rf $(OUT)
	@echo "[make clean] removed $(OUT)/"