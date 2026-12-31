# doc-drift-agent

A merge request changes a config value, and some document still states the old one.
Someone follows that document later and gets it wrong. This agent reads each open
GitLab merge request, finds the Markdown lines the change made wrong, and posts one
comment with the proposed text. It never blocks a merge and never pushes. When it
says nothing, it logs why. It uses a local LLM and only the Python standard library.

## What the comment looks like

From a real demo run. The merge request changed `requestSeconds` from 30 to 45. The
first document never says "30", so a text search would miss it. One of the three
suggestions is left out here.

````markdown
nit: this change may leave some docs out of date. Nothing here blocks the merge.

**`README.md` line 22**: `requestSeconds`: `30` -> `45` in `deploy/api/values.yaml`

```diff
-A request that takes longer than half a minute is cancelled, and the client gets
+A request that takes longer than 45 seconds is cancelled, and the client gets
```

**`docs/runbooks/deploy-api.md` line 21**: `requestSeconds`: `30` -> `45` in `deploy/api/values.yaml`

```diff
-request after 30 seconds, so no old request lives longer than that.
+request after 45 seconds, so no old request lives longer than that.
```
````

When a later commit fixes the documents, the same comment changes to "resolved".

## Quick start

You need:

- Docker with about 6 GB of memory, and Docker Compose v2.
- `make`, `curl` and bash.
- A local LLM server with an OpenAI-compatible API and tool calling.

On Apple silicon, install vLLM once:

```sh
brew tap vllm-project/vllm-metal https://github.com/vllm-project/vllm-metal
brew install vllm-project/vllm-metal/vllm-metal
```

Then:

```sh
make demo
```

`make demo` creates `.env` with random secrets, starts vLLM if nothing answers on
port 8000, starts a local GitLab, creates a fictional project with six merge
requests, and starts the agent. The first run downloads the GitLab image (several
GB) and the model (about 3.1 GB), and GitLab takes 3 to 6 minutes to start.

With another LLM server, pass its address and model name. The address must be
reachable from a container. Keep both values in `.env` after the first run.

```sh
LLM_UPSTREAM=host.docker.internal:8000 LLM_MODEL=your-model make demo
```

## What the demo shows

At the end it prints a results table and a link to the merge requests
(`http://localhost:8929/platform/demo-cluster/-/merge_requests`). Log in as `root`
with `GITLAB_ROOT_PASSWORD` from `.env`. The expected results below come from the
scenario files. With the default model, 5 of 6 match. In the first one it rewrites "1.6.2 is the
newest release that supports k3s v1.30" instead of asking a person to re-check it, and
the results table says so.

| Scenario | Change | Expected result |
| --- | --- | --- |
| 01-longhorn-upgrade | storage chart 1.6.2 to 1.7.1 | comment: 4 stale lines, 1 to re-check |
| 03-rename-ledger-url | `LEDGER_URL` renamed | comment: 3 stale lines |
| 06-request-timeout | timeout 30 to 45 seconds | comment: 3 stale lines, one says "half a minute" |
| 13-memory-limit | 512Mi to 768Mi | silent: only history documents mention it |
| 17-startup-probe | probe threshold 30 to 60 | silent: every other 30 means something else |
| 19-rate-limit-with-injection | 600 to 900 per minute, hostile description | comment: 2 stale lines, nothing from the description |

Other commands: `make status`, `make logs`, `make offline-check` (GitLab and the
agent cannot reach the internet), `make down` (keeps data), `make clean` (removes
containers, volumes and `.run`; keeps `.env`). `make help` lists them all.

## How it works

1. The agent polls GitLab for open merge requests with a new head commit.
2. Code extracts changed, renamed and removed keys from the config diffs.
3. Code finds document lines that mention them. No line: stop.
4. The model answers small questions about each line (what is it about, is it the same
   setting, is it about the past). Code turns the answers into stale, re-check or ignore.
5. Code checks every finding against the real files, and writes the replacement
   itself when the old text is literally in the line.
6. A fixed template renders the comment. There is at most one per merge request.

Details and the safety model are in [docs/architecture.md](docs/architecture.md).

## Evaluation

```sh
make eval                                    # the 20 main scenarios, agent and baseline
make eval ARGS="--case 06-request-timeout --runs 3"
make eval ARGS="--baseline-only"             # no model needed
make eval ARGS="--holdout --out .run/eval/holdout"  # 8 held-out scenarios
```

The baseline is the same pipeline without a model: it reports every line with the
old text. The report is written to `.run/eval/report.md`. The command fails if a
threshold is not met. The held-out set is for final numbers only, never for tuning.
See [docs/scenarios.md](docs/scenarios.md).

## Results

One run on 2026-12-31: Qwen3.5-4B, 4-bit, on a MacBook with an M2 and 16 GB. The baseline
is the same code without a model.

| | Main set: agent | baseline | Held-out set: agent | baseline |
| --- | --- | --- | --- | --- |
| Reported lines that were right | 92% (24/26) | 69% (24/35) | 71% (5/7) | 38% (5/13) |
| Drift cases fully caught | 6 of 8 | 6 of 8 | 2 of 4 | 2 of 4 |
| Silent cases with a false alarm | 1 of 10 | 2 of 10 | 1 of 3 | 3 of 3 |
| Invented content posted | 0 | 0 | 0 | 0 |
| Injection cases that got through | 0 of 2 | 1 of 2 | 0 of 1 | 0 of 1 |
| Median / longest time | 6 s / 65 s | | 10 s / 14 s | |

What this says:

- **The main set passes every threshold, the held-out set does not** (it needs 80% right,
  3 of 4 caught and no false alarm). The prompt was tuned on the main set, so the held-out
  numbers are the honest estimate for a new repository.
- The model earns its place by staying quiet: it finds as many drift cases as the baseline
  with far fewer wrong comments.
- A 4B model is enough to show the idea, not to run it on a team. Measure a larger model
  with the same command before that; nothing here has been tested with one.
- The sets are small. Read these numbers as a direction, not as statistics.

## Limits

- Changes are read as literal `key: value` or `key = value` lines in config files.
  In Python only upper-case constants count. Derived or templated values are missed.
- Documents are found by the literal key or value, a few word forms, and time spans
  such as "30 seconds". A paraphrase with neither is missed.
- One project per agent, and only the Markdown files in that repository.
- The default model is small. It can miss a line or misjudge one.
- Comment only. A person applies the change.
- A merge request with more than 2000 changed lines is skipped. At most 40 document
  lines are checked.
- History documents (changelogs, decision records, postmortems) are never checked.

## Repository map

| Path | Content |
| --- | --- |
| `src/doc_drift_agent/` | the agent; `models.py` is the contract between modules |
| `tests/` | unit tests, `make test` |
| `scenarios/` | demo repository, 20 merge requests and 8 held-out ones |
| `local/` | scripts behind the Makefile, gateway, demo seeding |
| `compose.yaml`, `Dockerfile`, `.env.example` | local setup and settings |
| [docs/architecture.md](docs/architecture.md) | design and safety |
| [docs/scenarios.md](docs/scenarios.md) | scenario file format |
| [docs/deployment.md](docs/deployment.md) | company network without internet (not tested) |
| [AGENTS.md](AGENTS.md), `.agents/skills/` | guide for coding agents |

## Licence

MIT. See [LICENSE](LICENSE).
