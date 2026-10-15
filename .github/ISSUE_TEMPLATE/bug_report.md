---
name: Bug report
about: Report something that doesn't work
title: "[bug] "
labels: bug
assignees: ""
---

## What I ran

```bash
mesh_silos verify --out-dir out
```

(Or paste the command that misbehaved.)

## What I expected

## What happened

```
<full traceback or stderr>
```

## Environment

* mesh_silos version: `mesh_silos --version`
* Python: `python --version`
* OS: `<distribution + version>`

## Reproducibility

* [ ] I can reproduce on a fresh clone with `make verify`.
* [ ] I attached a minimal fixture (CSV / JSON / SQLite) if relevant.
* [ ] I confirmed `check-air-gap` passes.