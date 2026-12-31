---
name: add-agent
description: Add another merge request agent as a CI job. Use when asked for a new agent or a new kind of automatic comment.
---

# Add an agent

`src/mr_agents/code_review/` is the example to copy.

1. Write the scenarios first: cases that need a comment, cases that need silence, one
   injection. Let someone else write the held-out set.
2. In a new package write `analyze(mr, client, max_steps) -> report`. The report needs
   `outcome`, `steps`, `seconds` and `error`. Let code find the candidates and ask the model
   one small question with fixed answers about each.
3. Write `card(report)`: the state, one sentence on what was checked, what the reader should
   do and one line per checked thing. Cover every outcome, above all "nothing found", "not
   relevant" and "not checked". Use fixed text, and `comment.code` around text from the merge
   request. Return `Thread`s only for lines of the diff.
4. Add an entry to `registry.py`. `describe` and `explain` must not leak secrets, and
   `explain` uses `repr`.
5. Add a job to `ci/merge-request-agents.yml` that extends `.ai-agent`, and the name to `needs`
   and `script` of `ai-report`. A test compares the file with the registry.
6. Measure it against a version without a model. If it is not better, do not ship it.

An agent that pushes, or runs code from a merge request, does not belong here: it needs its
own token and an isolated runner.
