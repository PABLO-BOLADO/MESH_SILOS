"""Test-suite-wide environment.

The product no longer has a login in its default flow: a request without
credentials is answered as the operating system's user. That is the intended
deployment, and it is asserted directly by
``test_role_matrix.py::test_system_identity_mode_answers_without_a_token`` and
``test_token_revocation.py::test_logout_without_a_token_is_served_under_system_identity``.

Almost everything else in this suite predates that change and asserts the
*strict* deployment: that a gated endpoint answers 401 without credentials.
Pinning ``MESH_AUTH_MODE=local`` for the suite keeps every one of those
assertions meaningful -- local mode is a superset of what they were written
to check -- without editing eight test files to add a mode they do not care
about. And it means the opt-in hardening cannot rot unnoticed: if the local
path ever stopped demanding tokens, a large number of unrelated tests would
start failing.

A test that is about the no-login default says so, by setting
``MESH_AUTH_MODE=system`` for itself.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _strict_auth_by_default(monkeypatch):
    """Run the suite against the opt-in local-auth deployment.

    Autouse and unconditional on purpose: the suite's assertions describe the
    strict mode, and quietly running some tests in one mode and some in the
    other would make a green run ambiguous about which was exercised.
    """
    monkeypatch.setenv("MESH_AUTH_MODE", "local")
    yield


@pytest.fixture(autouse=True)
def _no_network_escape_hatch(monkeypatch):
    """``MESH_ALLOW_NETWORK`` is a development hatch and must never be on.

    If it leaked into the test environment the guard would not be installed at
    all, and every egress assertion would silently pass for the wrong reason.
    """
    monkeypatch.delenv("MESH_ALLOW_NETWORK", raising=False)
    yield


@pytest.fixture(autouse=True)
def _egress_allowlist_is_empty(monkeypatch):
    """No destination allowlist unless a test declares one.

    The product denies every non-loopback destination by default, and a
    machine that happens to export ``MESH_EGRESS_ALLOW`` would otherwise make
    the suite pass against a wider policy than the one being shipped.
    """
    monkeypatch.delenv("MESH_EGRESS_ALLOW", raising=False)
    yield