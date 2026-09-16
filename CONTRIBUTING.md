# Contributing

Thanks for taking an interest in `silomap`. The full contributor
guide lives in `docs/CONVERSATION_LOG.md` and
`docs/ANTI_SLOP.md`. The TL;DR:

1. The non-negotiables in master prompt §2 are *not* aspirational.
   If a PR violates one, it's rejected.
2. Match by content, not by header. See
   `silomap/matching/workers/identifier_worker.py` for the rule.
3. Every PR must keep `make verify` green.
4. No undocumented feature claim. `README`, docs, `--help` must
   match what ships.
5. New connectors, workers, exporters each ship with at least one
   synthetic test that emits real evidence on the synthetic bank
   fixture.

## Branching

* `main` is the working branch.
* Feature branches: `feat/<slug>`.
* Bug fixes: `fix/<slug>`.
* Releases: `release/<version>`.

## Commit messages

Use Conventional Commits (`feat:`, `fix:`, `docs:`, `chore:` …).
Each commit must leave the test suite green.

## Licence

By contributing you agree your contribution is licensed under
EUPL-1.2.