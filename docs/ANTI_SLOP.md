# silomap — Anti-AI-slop rules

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
   explicitly.** (Sprint 2.)
7. **CI runs with the network off; the build must succeed.**
8. **SBOM is generated on every release.** (Sprint 2.)
9. **The success criterion is `make verify` against the synthetic
   bank, not marketing claims in the README.**
10. **If a stranger cloning the repo and running `make verify`
    does not get the experience the README describes, the README
    is wrong and the PR is rejected.**