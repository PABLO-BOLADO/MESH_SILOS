"""Regression tests for the rate-limiter hardening (findings F1 + F5).

F1 — ``X-Forwarded-For`` was trusted unconditionally, so rotating the
header minted a brand-new bucket per request and the ``/auth/token``
limit was fully evadable (unlimited password guessing).

F5 — only ``/auth/token`` was limited, every state-changing endpoint was
not, and the one counter mixed successful and failed logins, so the 6th
*correct* login was answered with a 429 and locked the legitimate user
out of their own API.

Each test here fails if its bug comes back — the assertions are pinned
to the concrete counts the exploit produced, not just to "a 429 exists".
Written as plain ``unittest.TestCase`` so ``pytest`` and the stdlib
runner (``scripts/run_tests.py``) agree, like every other test module.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

# Tests opt out of the air-gap guard and pin the secret before the
# backend module is imported.
os.environ["MESH_ALLOW_NETWORK"] = "1"
os.environ.setdefault("MESH_API_SECRET", "rate-limit-test-secret")

import mesh_silos.connectors  # noqa: F401 - side-effect: registers connectors
import mesh_silos.connectors.csv_connector  # noqa: F401

from fastapi.testclient import TestClient

import mesh_silos.backend.app as live  # noqa: E402 - env must be set first
from mesh_silos.backend.app import _client_ip, _normalise_ip, _trust_forwarded_for  # noqa: E402
from mesh_silos.backend.auth import issue_token  # noqa: E402
from mesh_silos.backend.errors import MeshSilosError  # noqa: E402

# Every limiter knob this module touches. Snapshot / restore around each
# test so we cannot leak state into the rest of the suite (the limits are
# read from the environment on every request, by design).
_RATE_ENV = (
    "MESH_RATE_LIMIT_DISABLE",
    "MESH_AUTH_RATELIMIT_DISABLE",
    "MESH_AUTH_RATELIMIT_MAX",
    "MESH_AUTH_RATELIMIT_TOTAL_MAX",
    "MESH_AUTH_RATELIMIT_WINDOW",
    "MESH_WRITE_RATELIMIT_MAX",
    "MESH_WRITE_RATELIMIT_WINDOW",
    "MESH_TRUSTED_PROXY",
    "MESH_DATA_ROOT",
    "MESH_DATA_ROOTS",
)

_USER = "rl_steward"
_PASS = "rl-steward-passphrase-1"


class RateLimitTestBase(unittest.TestCase):
    """Shared fixture: one steward, a token, and clean limiters."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(live.app)
        try:
            live._user_store.create_user(_USER, _PASS, "steward")
        except MeshSilosError:
            pass  # already seeded by an earlier reload of mesh_silos.backend.app
        cls.token = issue_token(_USER, "steward")
        cls.auth = {"Authorization": f"Bearer {cls.token}"}
        cls.data_dir = Path(tempfile.mkdtemp(prefix="mesh_silos_ratelimit_"))
        csv_path = cls.data_dir / "crm.csv"
        csv_path.write_text("id,email\n1,a@b.c\n2,d@e.f\n", encoding="utf-8")
        cls.silo_body = {"name": "crm", "uri": "csv:" + str(csv_path)}
        cls.review_body = {"pair_key": "crm.email<->erp.mail", "decision": "accept"}
        cls.intake_body = {"framework_yaml": "framework: v1\n"}

    def setUp(self) -> None:
        self._env_backup = {k: os.environ.get(k) for k in _RATE_ENV}
        for key in _RATE_ENV:
            os.environ.pop(key, None)
        # Our CSV fixture lives outside ./data, and ``_validate_uri``
        # refuses paths outside the configured roots.
        os.environ["MESH_DATA_ROOT"] = str(self.data_dir)
        live._auth_limiter.reset()
        live._write_limiter.reset()
        # ``_state`` is a module-level singleton shared with the rest of
        # the suite, and these tests deliberately POST/DELETE silos. Put
        # the shared project back exactly as we found it so a later module
        # cannot inherit our deletions (``require_silos`` would answer 404
        # on POST /jobs/weave).
        project = live._state.project
        self._silos_backup = list(project.silos)
        self._audit_backup = len(project.audit_entries)

    def tearDown(self) -> None:
        for key, value in self._env_backup.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        project = live._state.project
        project.silos = self._silos_backup
        del project.audit_entries[self._audit_backup :]
        live._auth_limiter.reset()
        live._write_limiter.reset()

    def _login(self, password: str, **headers):
        return self.client.post(
            "/api/auth/token",
            json={"username": _USER, "password": password},
            headers=headers or None,
        )


# ---------------------------------------------------------------------------
# F1 — client identity must not be attacker-controlled.
# ---------------------------------------------------------------------------


class TestClientIdentity(RateLimitTestBase):

    def test_xff_is_ignored_by_default(self):
        """The forged header must not move the identity."""
        os.environ["MESH_TRUSTED_PROXY"] = "0"
        request = _scope_request(peer="203.0.113.9", headers={"x-forwarded-for": "10.0.0.1"})
        self.assertFalse(_trust_forwarded_for())
        self.assertEqual(_client_ip(request), "203.0.113.9")

    def test_xff_honoured_only_with_explicit_opt_in(self):
        os.environ["MESH_TRUSTED_PROXY"] = "1"
        self.assertTrue(_trust_forwarded_for())
        request = _scope_request(peer="203.0.113.9", headers={"x-forwarded-for": "198.51.100.7"})
        self.assertEqual(_client_ip(request), "198.51.100.7")

    def test_trusted_proxy_takes_rightmost_hop(self):
        """A client prepending its own XFF entry must not move the key.

        With one trusted proxy the real client address is *appended*, so
        the right-most entry is the one the proxy vouched for.
        """
        os.environ["MESH_TRUSTED_PROXY"] = "1"
        request = _scope_request(peer="10.0.0.1", headers={"x-forwarded-for": "1.2.3.4, 198.51.100.7"})
        self.assertEqual(_client_ip(request), "198.51.100.7")

    def test_missing_or_garbage_xff_falls_back_to_peer(self):
        os.environ["MESH_TRUSTED_PROXY"] = "1"
        for value in ("", "unknown", "not-an-ip", "999.999.999.999"):
            request = _scope_request(peer="203.0.113.9", headers={"x-forwarded-for": value})
            self.assertEqual(_client_ip(request), "203.0.113.9", msg=value)
        request = _scope_request(peer="203.0.113.9", headers={})
        self.assertEqual(_client_ip(request), "203.0.113.9")

    def test_normalise_ip_handles_proxy_notation(self):
        self.assertEqual(_normalise_ip("1.2.3.4"), "1.2.3.4")
        self.assertEqual(_normalise_ip(" 1.2.3.4:8443 "), "1.2.3.4")
        self.assertEqual(_normalise_ip("[2001:db8::1]:443"), "2001:db8::1")
        self.assertEqual(_normalise_ip("2001:db8::1"), "2001:db8::1")
        self.assertEqual(_normalise_ip("localhost"), "")


class TestF1RateLimitEvasion(RateLimitTestBase):

    def test_rotating_xff_no_longer_evades_the_auth_limit(self):
        """THE F1 REGRESSION.

        Before the fix: 10 bad logins with 10 distinct XFF values returned
        ``[401 x10]`` — every request got a fresh bucket, so the 5/min
        limit never engaged and password guessing was unlimited.
        After: the forged header is ignored, one bucket is shared, and the
        failure budget stops the guesser at 5 attempts.
        """
        codes = [self._login("WRONG", **{"X-Forwarded-For": f"10.0.0.{i}"}).status_code for i in range(10)]
        self.assertEqual(
            codes,
            [401] * 5 + [429] * 5,
            msg="rotating X-Forwarded-For must not buy fresh rate-limit budget",
        )

    def test_rotating_xff_cannot_evade_a_secondary_source_spoof(self):
        """Same attack, plus the headers a real attacker stack sends."""
        codes = []
        for i in range(10):
            r = self._login(
                "WRONG",
                **{
                    "X-Forwarded-For": f"{i}.0.0.1",
                    "X-Real-IP": f"{i}.0.0.1",
                    "Forwarded": f'for={i}.0.0.1',
                    "True-Client-IP": f"{i}.0.0.1",
                },
            )
            codes.append(r.status_code)
        self.assertEqual(codes, [401] * 5 + [429] * 5)

    def test_trusted_proxy_opt_in_does_reopen_rotation(self):
        """Documented trade-off, pinned on purpose.

        With ``$MESH_TRUSTED_PROXY=1`` the operator asserts a reverse
        proxy rewrites XFF. If that assertion is wrong (i.e. the port is
        also directly reachable) rotation works again — which is exactly
        why the flag defaults to off. This test fails if someone silently
        flips the default back on.
        """
        os.environ["MESH_TRUSTED_PROXY"] = "1"
        codes = [self._login("WRONG", **{"X-Forwarded-For": f"10.0.0.{i}"}).status_code for i in range(10)]
        self.assertEqual(codes, [401] * 10, msg="opt-in must restore per-client buckets for proxied deploys")


# ---------------------------------------------------------------------------
# F5 — success and failure budgets must not share a counter.
# ---------------------------------------------------------------------------


class TestF5SuccessFailureSplit(RateLimitTestBase):

    def test_many_correct_logins_are_never_locked_out(self):
        """THE F5 REGRESSION (the audit's lockout line).

        Before: ``[200,200,200,200,200,429,429,429]`` — six correct
        logins, three of them refused, purely because successes and
        failures shared one counter.
        After: a run of correct logins only spends the generous total
        budget, never the failure budget.
        """
        codes = [self._login(_PASS).status_code for _ in range(30)]
        self.assertEqual(codes, [200] * 30, msg="successful logins must not consume failure budget")

    def test_failures_still_throttled_when_interleaved_with_successes(self):
        """Failures keep the tight budget even if successes happen too."""
        seq = []
        for _ in range(4):
            seq.append(self._login("WRONG").status_code)
        seq.append(self._login(_PASS).status_code)  # honest retry in between
        seq.append(self._login("WRONG").status_code)
        seq.append(self._login("WRONG").status_code)
        self.assertEqual(
            seq,
            [401] * 4 + [200] + [401, 429],
            msg="successes must not refill the failure budget, and must not consume it either",
        )

    def test_totally_wrong_password_is_still_throttled(self):
        codes = [self._login("WRONG").status_code for _ in range(10)]
        self.assertEqual(codes, [401] * 5 + [429] * 5)

    def test_total_budget_still_caps_request_volume(self):
        """An unbounded flood must not become a cheap Argon2 CPU DoS."""
        os.environ["MESH_AUTH_RATELIMIT_TOTAL_MAX"] = "8"
        os.environ["MESH_AUTH_RATELIMIT_MAX"] = "3"
        codes = [self._login(_PASS).status_code for _ in range(12)]
        self.assertEqual(codes, [200] * 8 + [429] * 4)

    def test_operator_can_retune_limits_without_a_restart(self):
        os.environ["MESH_AUTH_RATELIMIT_MAX"] = "2"
        self.assertEqual([self._login("WRONG").status_code for _ in range(4)], [401, 401, 429, 429])

    def test_auth_429_carries_the_retry_after_header(self):
        """RFC 6585: the auth 429 must carry ``Retry-After`` like the write one.

        Before: the write-rate-limit middleware set the header itself, but
        the ``/auth/token`` limiter raised a bare ``MeshSilosError`` that only
        carried ``details.retry_after`` in the JSON body. So the two 429
        surfaces disagreed, and a client (or backoff library) that honours
        the standard header got nothing from the brute-force limiter —
        exactly the surface where it matters most. The header is now
        derived once in the ``MeshSilosError`` handler from the same detail.
        """
        os.environ["MESH_AUTH_RATELIMIT_MAX"] = "2"
        responses = [self._login("WRONG") for _ in range(3)]
        self.assertEqual([r.status_code for r in responses], [401, 401, 429])
        r = responses[-1]
        self.assertIn("retry-after", {k.lower() for k in r.headers})
        self.assertTrue(1 <= int(r.headers["retry-after"]) <= 60)
        # The header and the body field must agree: both come from the
        # same ``retry_after`` computation on the same request.
        self.assertEqual(int(r.headers["retry-after"]), int(r.json()["details"]["retry_after"]))


# ---------------------------------------------------------------------------
# F5 — write endpoints must be limited.
# ---------------------------------------------------------------------------


class TestWriteEndpointLimits(RateLimitTestBase):

    def test_silo_registration_is_rate_limited(self):
        """THE F5 REGRESSION (the audit's ``30x POST /silos`` line).

        Before: ``[201] x30``, zero 429s — unlimited write flood.
        After: the shipped default of 20/min per (ip | user | route)
        blocks the tail.
        """
        codes = [self.client.post("/api/silos", json=self.silo_body, headers=self.auth).status_code for _ in range(30)]
        self.assertEqual(codes, [201] * 20 + [429] * 10)

    def test_review_submission_is_rate_limited(self):
        codes = [
            self.client.post("/api/review", json=self.review_body, headers=self.auth).status_code for _ in range(30)
        ]
        self.assertEqual(codes, [201] * 20 + [429] * 10)

    def test_intake_save_is_rate_limited(self):
        codes = [
            self.client.post("/api/intake/save", json=self.intake_body, headers=self.auth).status_code for _ in range(30)
        ]
        self.assertEqual(codes, [200] * 20 + [429] * 10)

    def test_delete_and_weave_are_rate_limited(self):
        for path, method in (("/api/silos/crm", "DELETE"), ("/api/jobs/weave", "POST")):
            with self.subTest(path=path):
                live._write_limiter.reset()
                codes = [
                    self.client.request(method, path, headers=self.auth).status_code for _ in range(30)
                ]
                self.assertEqual(codes[-1], 429, msg=f"{method} {path} is unlimited")
                self.assertEqual(codes.count(429), 10)

    def test_limit_is_per_route_not_global(self):
        """A silo import must not starve a reviewer on the same host."""
        os.environ["MESH_WRITE_RATELIMIT_MAX"] = "3"
        for _ in range(10):
            self.client.post("/api/silos", json=self.silo_body, headers=self.auth)
        self.assertEqual(self.client.post("/api/silos", json=self.silo_body, headers=self.auth).status_code, 429)
        self.assertEqual(
            self.client.post("/api/review", json=self.review_body, headers=self.auth).status_code,
            201,
            msg="a different route must keep its own budget",
        )

    def test_path_parameters_do_not_fan_out_the_bucket(self):
        """``/silos/{name}`` must be one bucket, not one per name."""
        os.environ["MESH_WRITE_RATELIMIT_MAX"] = "3"
        codes = [
            self.client.request("DELETE", f"/api/silos/silo-{i}", headers=self.auth).status_code for i in range(10)
        ]
        self.assertEqual(codes.count(429), 7)

    def test_anonymous_flood_cannot_lock_out_the_legitimate_user(self):
        """The lockout we just fixed must not reappear one layer down.

        Keying writes by IP alone would let anyone sharing a NAT or a
        reverse proxy with the real user spend their budget.
        """
        os.environ["MESH_WRITE_RATELIMIT_MAX"] = "3"
        anon = [self.client.post("/api/review", json=self.review_body).status_code for _ in range(10)]
        self.assertEqual(anon[:3], [401, 401, 401])
        self.assertEqual(anon.count(429), 7)
        legit = [self.client.post("/api/review", json=self.review_body, headers=self.auth).status_code for _ in range(3)]
        self.assertEqual(legit, [201, 201, 201], msg="anon flood spent the honest user's budget")

    def test_reads_are_never_rate_limited(self):
        os.environ["MESH_WRITE_RATELIMIT_MAX"] = "2"
        codes = [self.client.get("/api/silos", headers=self.auth).status_code for _ in range(40)]
        self.assertEqual(set(codes), {200}, msg="rate limiting must not touch read traffic")

    def test_429_envelope_and_retry_after_header(self):
        os.environ["MESH_WRITE_RATELIMIT_MAX"] = "1"
        self.client.post("/api/review", json=self.review_body, headers=self.auth)
        r = self.client.post("/api/review", json=self.review_body, headers=self.auth)
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r.json()["code"], "MESH_E010")
        self.assertIn("retry_after", r.json()["details"])
        self.assertTrue(1 <= int(r.headers["retry-after"]) <= 60)
        # Security headers and CORS must still be present on a 429 so a
        # browser can actually read the error.
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")
        self.assertIn("content-security-policy", r.headers)

    def test_master_switch_disables_write_limits(self):
        os.environ["MESH_RATE_LIMIT_DISABLE"] = "1"
        codes = [self.client.post("/api/review", json=self.review_body, headers=self.auth).status_code for _ in range(50)]
        self.assertEqual(set(codes), {201})

    def test_auth_only_switch_does_not_disable_write_limits(self):
        os.environ["MESH_AUTH_RATELIMIT_DISABLE"] = "1"
        self.assertEqual([self._login("WRONG").status_code for _ in range(10)], [401] * 10)
        os.environ["MESH_WRITE_RATELIMIT_MAX"] = "2"
        codes = [self.client.post("/api/review", json=self.review_body, headers=self.auth).status_code for _ in range(5)]
        self.assertEqual(codes, [201, 201, 429, 429, 429])

    def test_auth_token_is_not_double_counted_by_the_write_limiter(self):
        """``/auth/token`` has its own two-bucket limiter; being counted
        by the generic write limiter too would cap logins at 20/min."""
        codes = [self._login(_PASS).status_code for _ in range(40)]
        self.assertEqual(codes, [200] * 40)


def _scope_request(*, peer: str, headers: dict[str, str]):
    """Build a real Starlette ``Request`` so ``_client_ip`` is exercised
    end-to-end (header decoding + peer resolution), not stubbed."""
    from starlette.requests import Request

    raw = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()]
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/auth/token",
        "headers": raw,
        "client": (peer, 51234),
        "query_string": b"",
    }
    return Request(scope)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
