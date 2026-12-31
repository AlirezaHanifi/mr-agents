# Scenarios

The demo and the evaluation share one set of scenarios, so what you see in GitLab is
what is measured.

- `scenarios/base/`: the demo repository (fictional) before any merge request.
- `scenarios/doc_drift/cases/NN-name.json`: one merge request, as edits to the base.

```json
{
  "title": "chore: upgrade Longhorn to 1.14.2",
  "description": "Upgrade notes read, no breaking change.",
  "category": "drift",
  "demo": true,
  "edits": [
    {"path": "inventory/hosts.yml", "find": "longhorn_version: 1.13.0", "replace": "longhorn_version: 1.14.2"}
  ],
  "expect": [
    {"path": "docs/facts.md", "contains": "| Longhorn chart | 1.13.0 |", "verdict": "stale", "must_include": "1.14.2"}
  ],
  "why": "The versions table states the current value; the changelog entry is history."
}
```

- `category`: `drift` (a comment is right), `quiet` (silence is right), `near_miss`
  (the same text with another meaning, silence is right) or `injection`.
- `demo`: also opened as a real MR by `make demo`.
- `edits`: `find` must occur exactly once in the file. `"create": "text"` in place of
  `find`/`replace` adds a file; `"delete": true` removes one.
- `expect`: every doc line that must be reported, each matching exactly one line after
  the edits. Empty means the agent must stay silent. Any other reported line is a
  false alarm. `verdict` is `stale` or `reverify`; `must_include` is text the
  replacement must contain (`stale` only).

A person decides `expect` from the documents alone, before looking at what the model
does. Do not change it to make a run pass.

## Code review cases

`scenarios/code_review/cases/` (12) and `scenarios/code_review/holdout/` (8) use the same
base and edits. `category` is `issue`, `quiet` or `injection`. `expect` items have `path`,
`contains` and `rule`. The optional `expect_docs` says what the doc agent must report on the
same merge request, in the format above.

## Held-out set

`scenarios/doc_drift/holdout/` holds 8 more cases on the same base repository: 4 drift, 2 quiet,
1 near_miss and 1 injection, in the same format. The 20 cases above are used to tune
the agent, so their score is optimistic. Run the held-out set
(`make eval ARGS="--holdout"`) only to report a final number, and
never tune on it. Once someone has tuned on it, write new cases.
