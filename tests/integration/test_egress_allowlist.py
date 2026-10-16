"""The destination allowlist that decides which databases may be reached.

The air-gap denies every non-loopback destination by default. Reaching a
corporate database needs a second, narrower declaration:
``MESH_EGRESS_ALLOW``, checked against the **resolved address** rather than
the name, so a name whose DNS answers with an address the operator never
declared is refused.

These tests are written in both directions because the brief for this work is
explicit: a policy that can only fail open is not a control. Each case states
what must be allowed AND what must not.
"""

from __future__ import annotations

import pytest

from mesh_silos.security import air_gap


@pytest.fixture(autouse=True)
def _clean_allowlist(monkeypatch):
    """No test may inherit another test's allowlist."""
    monkeypatch.delenv("MESH_EGRESS_ALLOW", raising=False)
    monkeypatch.delenv("MESH_ALLOW_NETWORK", raising=False)
    yield


# --- parsing ---------------------------------------------------------------


def test_allowlist_parses_network_and_port(monkeypatch):
    monkeypatch.setenv("MESH_EGRESS_ALLOW", "10.20.0.0/16:5432,10.20.1.5:3306")
    assert air_gap._egress_allowlist() == (
        ("10.20.0.0/16", 5432),
        ("10.20.1.5", 3306),
    )


def test_allowlist_entry_without_port_means_any_port(monkeypatch):
    monkeypatch.setenv("MESH_EGRESS_ALLOW", "10.20.0.0/16")
    assert air_gap._egress_allowlist() == (("10.20.0.0/16", None),)


def test_empty_allowlist_is_the_default(monkeypatch):
    assert air_gap._egress_allowlist() == ()


# --- what is allowed --------------------------------------------------------


def test_declared_cidr_on_its_declared_port_is_allowed(monkeypatch):
    monkeypatch.setenv("MESH_EGRESS_ALLOW", "10.20.0.0/16:5432")
    assert air_gap._egress_allows("10.20.1.5", 5432) is True


def test_declared_ip_literal_is_allowed(monkeypatch):
    monkeypatch.setenv("MESH_EGRESS_ALLOW", "10.20.1.5:3306")
    assert air_gap._egress_allows("10.20.1.5", 3306) is True


# --- what is refused --------------------------------------------------------


def test_without_an_allowlist_nothing_is_allowed(monkeypatch):
    """Deny-by-default must survive the addition of the feature."""
    assert air_gap._egress_allows("10.20.1.5", 5432) is False


def test_declared_network_refuses_the_wrong_port(monkeypatch):
    monkeypatch.setenv("MESH_EGRESS_ALLOW", "10.20.0.0/16:5432")
    assert air_gap._egress_allows("10.20.1.5", 3306) is False


def test_public_address_is_refused_even_when_it_resolves(monkeypatch):
    monkeypatch.setenv("MESH_EGRESS_ALLOW", "10.20.0.0/16:5432")
    assert air_gap._egress_allows("93.184.216.34", 443) is False


def test_address_outside_every_declared_network_is_refused(monkeypatch):
    monkeypatch.setenv("MESH_EGRESS_ALLOW", "10.20.0.0/16:5432")
    assert air_gap._egress_allows("192.168.5.5", 5432) is False


def test_unresolvable_name_is_refused_not_treated_as_a_pass(monkeypatch):
    monkeypatch.setenv("MESH_EGRESS_ALLOW", "db.corp.local:27017")
    assert air_gap._egress_allows("db.invalido.invalid", 27017) is False


# --- DNS rebinding ----------------------------------------------------------


def test_name_that_rebounds_to_an_undeclared_address_is_refused(monkeypatch):
    """A name is judged on where it points *now*, not on what it is called.

    The operator declared ``db.corp.local``; an answer that places it outside
    every declared network is exactly the attack the resolved-address check
    exists to catch.
    """
    monkeypatch.setenv("MESH_EGRESS_ALLOW", "db.corp.local:27017")
    monkeypatch.setitem(
        air_gap._ORIGINALS,
        "getaddrinfo",
        lambda host, port, **kwargs: [(2, 1, 6, "", ("93.184.216.34", port or 0))],
    )
    assert air_gap._egress_allows("db.corp.local", 27017) is False


def test_name_that_resolves_inside_the_declared_network_is_allowed(monkeypatch):
    monkeypatch.setenv("MESH_EGRESS_ALLOW", "10.20.0.0/16:5432,db.corp.local:5432")
    monkeypatch.setitem(
        air_gap._ORIGINALS,
        "getaddrinfo",
        lambda host, port, **kwargs: [(2, 1, 6, "", ("10.20.9.9", port or 0))],
    )
    assert air_gap._egress_allows("db.corp.local", 5432) is True


def test_a_name_resolving_partly_outside_is_refused(monkeypatch):
    """One bad address in the answer is enough to refuse the whole name."""
    monkeypatch.setenv("MESH_EGRESS_ALLOW", "10.20.0.0/16:5432,db.corp.local:5432")
    monkeypatch.setitem(
        air_gap._ORIGINALS,
        "getaddrinfo",
        lambda host, port, **kwargs: [
            (2, 1, 6, "", ("10.20.9.9", port or 0)),
            (2, 1, 6, "", ("93.184.216.34", port or 0)),
        ],
    )
    assert air_gap._egress_allows("db.corp.local", 5432) is False


# --- reporting --------------------------------------------------------------


def test_status_reports_the_policy_not_just_the_setting(monkeypatch):
    """The posture must say what is permitted, like ``air_gap_enforced`` does."""
    monkeypatch.setenv("MESH_EGRESS_ALLOW", "10.20.0.0/16:5432,db.corp.local:27017")
    posture = air_gap.status()
    assert posture["egress_allow"] == ["10.20.0.0/16:5432", "db.corp.local:27017"]
    assert "egress_allowed_count" in posture


def test_loopback_is_untouched_by_the_allowlist(monkeypatch):
    """Adding the feature must not change what already worked.

    ``_is_loopback`` deliberately answers only for IP literals -- it parses an
    address, it does not resolve a name. ``localhost`` is a *name*, so it
    travels the DNS path instead (``_LOCAL_NAMES``) and is reachable without
    ever consulting the egress allowlist. Both paths are asserted here because
    conflating them is exactly how a local-only regression would hide.
    """
    monkeypatch.setenv("MESH_EGRESS_ALLOW", "10.20.0.0/16:5432")
    assert air_gap._is_loopback("127.0.0.1") is True
    assert air_gap._is_loopback("::1") is True
    # A name is not loopback by that test; it is allowed to resolve locally.
    assert air_gap._is_loopback("localhost") is False
    assert air_gap._name_may_resolve("localhost") is True