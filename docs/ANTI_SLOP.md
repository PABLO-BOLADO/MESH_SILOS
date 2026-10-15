# MESH_SILOS — Anti-AI-slop rules

> These are binding for every PR. If you cannot satisfy them, the
> PR is rejected. The master prompt §13 has the long version.

1. **No undocumented feature claim.** `README`, docs, `--help`
   must not list features that aren't actually implemented.
   Partial features are labelled `experimental` or `partial`.
2. **Every connector ships with at least one fixture test.**
3. **Every worker ships with at least one synthetic test that
   emits real evidence on the synthetic bank fixture.** A worker
   that cannot demonstrate its evidence is moved to
   `experimental/`.
4. **Every export ships with a verification command.**
5. **Every SLM call site logs prompt + output + model version.**
6. **Every command refuses payroll data unless opted in
   explicitly** — implemented: `mesh_silos/core.py::EXCLUDED_PATTERNS`
   plus the `payroll_guard` worker, with `tests/unit/` covering the
   refusal. (This rule said "Sprint 2" for four releases after the
   feature shipped, which is exactly the drift rule 1 exists to stop.)
7. **CI runs with the network off; the build must succeed.**
8. **SBOM is generated on every release** — `--emit all` writes
   `artefacts.sha256`, and `tools/sign_release.py` signs the release.
   Still *partial*: the manifest covers artefacts, not the dependency
   set, so it is a chain of custody and not a CycloneDX SBOM. Labelled
   as such rather than claimed.
9. **The success criterion is `make verify` against the synthetic
   bank, not marketing claims in the README.**
10. **If a stranger cloning the repo and running `make verify`
    does not get the experience the README describes, the README
    is wrong and the PR is rejected.**
11. **Every `file:line` citation in the compliance register must
    resolve to the symbol it names.** Anchors rot on any edit;
    `tests/unit/test_compliance_claims.py` enforces it and
    `tools/_gen_citation_table.py` regenerates the table.
12. **A user-visible defect found by running the product gets a
    check at the layer that can see it.** Three bugs shipped in
    0.8.58 that the whole suite passed through — a stale CSP hash
    file, a paged response typed as an array, and epoch seconds read
    as milliseconds. Each now has a test *where it can be true*:
    `tests/unit/test_csp_export_match.py`,
    `tests/integration/test_audit_and_time_contract.py`,
    `frontend/scripts/verify-time.mjs`, `tools/_smoke_ui.py`.
    Instrumenting the same thing twice is waste; instrumenting it
    nowhere is how 1393 green tests hid a blank page.
