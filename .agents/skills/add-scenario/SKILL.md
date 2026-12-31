---
name: add-scenario
description: Add a merge request scenario to the demo and evaluation set, with honest labels and a check. Use when adding or reviewing a test case.
---

# Add a scenario

The format is in `docs/scenarios.md`.

## Steps

1. Choose a category: `drift`, `quiet`, `near_miss` or `injection`.
2. Create `scenarios/doc_drift/cases/NN-name.json`. Use fictional names and `example` hosts.
3. Each `find` must occur exactly once. Edit `scenarios/base/` only if needed, and
   keep each document between 30 and 90 lines.
4. Label `expect` (see below), then write `why`.
5. Update `CATEGORY_COUNTS` (and `DEMO_COUNTS` for a demo case, or
   `HOLDOUT_COUNTS` for `scenarios/doc_drift/holdout/`) in `src/mr_agents/scenarios.py`. The check fails until the counts match.
6. Run the check.

## Labelling rule

Decide `expect` from the documents alone, before looking at what the model or the
baseline does. List every line a careful reader would have to change (`stale`, with
`must_include`) or test again (`reverify`). History lines are never expected. Never
change a label to make a run pass.

## Check

```sh
make test
```

Then, without a model (the output folder keeps the last report safe):

```sh
PYTHONPATH=src python3.12 -m mr_agents eval --baseline-only \
  --case NN-name --out .run/eval-check
```

A new case changes the totals, so report that with any new numbers.
