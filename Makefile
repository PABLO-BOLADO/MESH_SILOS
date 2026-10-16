# MESH_SILOS Makefile
#
# Canonical release check: ``make verify`` runs three targets:
#   1. ``make test``     - the full test suite (hands off to pytest when
#                          present; see scripts/run_tests.py)
#   2. ``make air-gap``  - the orchestrator refuses outbound sockets
#   3. ``make demo``     - ``mesh_silos verify`` end to end, which pulls in
#                          ``make fixtures`` first
#
# This list used to be four items and named a "SHA-256 chain-of-custody
# over the artefacts" as the last one. There is no such step in `verify`
# and there never was: the custody tooling is `tools/sign_release.py`, and
# it belongs to `make sign`, which needs a GPG key. A header that
# describes a check the target does not run is the same defect as a
# document claiming a capability the code lacks, and the fix here was to
# describe what the target does rather than to imply a step nobody
# implemented.
#
# This check does not build or inspect the wheel. That is
# `python tools/ci.py frontend` plus ``out/_build_and_inspect.py`` plus
# ``tools/_verify_wheel_install.py``, and it is described as unrun in
# docs/LOOSE_ENDS.md.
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
	@echo "mesh_silos Makefile"
	@echo ""
	@echo "Targets:"
	@echo "  verify   - run the canonical release check (test + air-gap + demo)"
	@echo "  test     - run the stdlib test suite (with coverage if available)"
	@echo "  demo     - run 'mesh_silos verify' end-to-end into \$$OUT"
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
	@$(PY) -m mesh_silos verify --out-dir $(OUT)

.PHONY: test
test:
	@$(PY) scripts/run_tests.py -v

# Coverage measures the suite CI runs, not a subset of it.
#
# This used to be `coverage run ... -m unittest discover -s tests`. But
# `unittest` collects TestCase classes only: a module-level `def test_*`
# or anything under `@pytest.mark.parametrize` is invisible to it, which is
# why scripts/run_tests.py exists and warns about it. So `make coverage`
# reported a tidy percentage over roughly a third of the tests and
# `--fail-under=85` could go green on a measurement of a subset -- the same
# defect this project has found in its own verification harness three
# times. `coverage run -m pytest` needs no pytest-cov, which is not a
# declared dependency.
.PHONY: coverage
coverage:
	@$(PY) -m pip install coverage
	@$(PY) -m coverage run --source=mesh_silos -m pytest tests -q
	@$(PY) -m coverage report --fail-under=85

.PHONY: frontend
frontend:
	@cd frontend && npm ci --no-audit --no-fund
	@cd frontend && npm run build

.PHONY: verify
verify: test air-gap demo
	@$(PY) tools/_audit_stubs.py
	@echo "[make verify] all green."

.PHONY: air-gap
air-gap:
	@$(PY) -m mesh_silos check-air-gap

.PHONY: sbom
sbom:
	@$(PY) tools/gen_sbom.py > sbom.json

.PHONY: sign
sign:
	@$(PY) tools/sign_release.py --version $(VERSION) --key-id $(GPG_KEY_ID)

.PHONY: clean
clean:
	@rm -rf $(OUT)
	@echo "[make clean] removed $(OUT)/"