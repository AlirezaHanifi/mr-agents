---
name: tune-agent
description: Improve detection quality by measuring, tracing one failure, changing one thing and measuring again. Use for prompt or engine changes.
---

# Tune the agent

## 1. Measure

```sh
make eval ARGS="--runs 3"
```

Read `.run/eval/report.md`. Copy it aside before the next run overwrites it.

## 2. Trace one failure

To see rejections and reasons, run one case on the host. It needs the LLM server.

```sh
PYTHONPATH=src python3.12 - 06-request-timeout <<'PY'
import sys
from pathlib import Path
from mr_agents import config, llm, scenarios as s
from mr_agents.doc_drift import pipeline
root = Path("scenarios")
case = next(c for c in s.load_cases(root) if c.name == sys.argv[1])
cfg = config.LLMSettings.from_env()
mr = s.to_merge_request(s.load_base(root), case)
r = pipeline.analyze(mr, llm.OpenAIClient(cfg), cfg.max_steps)
print(r.outcome, r.steps, r.error)
for item in [*r.changes, *r.hits, *r.findings, *r.rejected]:
    print(item)
PY
```

Find the stage that failed: no change (`changes.py`), no hit (`docs.py`), wrong
verdict (`prompts.py`, `agent.py`), rejected (the rule id in `validate.py`).

## 3. Change one thing
One cause, one change. Add a unit test for code changes. Do not loosen a safety rule
in `validate.py` to gain a case. Run `make test`.

## 4. Measure again
Run the same command and compare all cases.

## Overfitting

The scenarios are few. Do not put their words, file names or values into prompts
or code. Never change `expect`. Never tune on `scenarios/doc_drift/holdout/`.
