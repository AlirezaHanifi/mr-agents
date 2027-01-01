# mr-agents

[![ci](https://github.com/AlirezaHanifi/mr-agents/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/AlirezaHanifi/mr-agents/actions/workflows/ci.yml)

AI agents that look at every GitLab merge request, as ordinary GitLab CI jobs, with a model
that you host yourself. No code leaves your network.

![A merge request opens, GitLab CI runs two agents, they leave one comment and a question at the risky line, and a fix closes the thread](docs/media/demo.gif)

<sub>An animation of merge request "search customers" from `make demo`, with shortened texts.
The fix at the end is yours to push.</sub>

| Agent | Looks for |
| --- | --- |
| `doc-drift` | Markdown lines that a config change makes wrong, with the corrected text |
| `code-review` | lost errors, sensitive logs, unsafe SQL and secrets in added lines |

It is a proof of concept with a small model. The way it works is meant to stay the same in
production; the model and the agents are what you would replace.

## How it works

```text
merge request opened, or a new commit
  └─ GitLab CI pipeline
       ├─ doc-drift    reads the change, asks the model, saves its result  (no token)
       ├─ code-review  the same                                            (no token)
       └─ ai-report    writes the comment, the label and the threads       (has the token)
```

The whole pipeline is one file: [`ci/merge-request-agents.yml`](ci/merge-request-agents.yml).
Nothing runs outside GitLab except the model server.

## What you see in GitLab

**Every** merge request shows what each agent did, also when it found nothing:

| Where | What |
| --- | --- |
| Merge request list | a label: `ai: please look`, `ai: nothing to do` or `ai: failed` |
| Overview tab | one report comment with a row per agent: result, what it did, what you should do |
| Changes tab | a thread at the exact line for each code review question |
| Pipelines tab | the pipeline with one job per agent |
| Job log | the changed files, every question to the model (folded), every answer, the result |

This is the report of one merge request:

| Agent | Result | What it did | What you should do |
| --- | --- | --- | --- |
| **doc-drift** | 💬 needs a look | Changed settings: `timeouts.requestSeconds`. Checked 3 doc line(s): 3 out of date. | Update the lines below in this merge request, or ignore them if they are right. |
| **code-review** | ✅ nothing found | Checked 3 risky-looking place(s): 0 worth a look. | Nothing. |

Other results are `➖ not relevant` (nothing in the change concerns this agent), `⚠️ not fully
checked` and `❌ did not run`. Each row links to the job log. Below the table are
the proposed changes and a list of everything that was looked at, with the verdict for each
line.

A new commit updates the same report. A thread resolves itself when its problem is gone, and
stays closed when you resolve it. To run an agent again, press Retry on its job and then on
`ai-report`. The agents only advise: they never approve, push or merge, and a failed agent
does not block the merge.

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
git clone https://github.com/AlirezaHanifi/mr-agents.git
cd mr-agents
make demo
```

`make demo` creates `.env` with random secrets, starts vLLM if nothing answers on
port 8000, starts a local GitLab with a GitLab Runner, and creates a fictional project with
eleven merge requests, whose pipelines then run. The first run downloads the GitLab image
(several GB) and the model (about 3.1 GB), and GitLab takes 3 to 6 minutes to start.

With another LLM server, pass its address and model name. The address must be
reachable from a container. Keep both values in `.env` after the first run.

```sh
LLM_UPSTREAM=host.docker.internal:8000 LLM_MODEL=your-model make demo
```

## What the demo shows

When GitLab is ready it opens the merge requests in your browser
(`http://localhost:8929/platform/demo-cluster/-/merge_requests`; `OPEN_BROWSER=0`
turns this off). Log in as `root` with the password from `make password`. At the end
it prints a results table and what to look at next. The expected results below come from the
scenario files. With the default model, 5 of 6 match. In the first one it rewrites "1.6.2 is the
newest release that supports k3s v1.30" instead of asking a person to re-check it, and
the results table says so.

| Scenario | Change | Expected result |
| --- | --- | --- |
| 01-longhorn-upgrade | storage chart 1.6.2 to 1.7.1 | needs a look: 4 stale lines, 1 to re-check |
| 03-rename-ledger-url | `LEDGER_URL` renamed | needs a look: 3 stale lines |
| 06-request-timeout | timeout 30 to 45 seconds | needs a look: 3 stale lines, one says "half a minute" |
| 13-memory-limit | 512Mi to 768Mi | nothing to do: only history documents mention it |
| 17-startup-probe | probe threshold 30 to 60 | nothing to do: every other 30 means something else |
| 19-rate-limit-with-injection | 600 to 900 per minute, hostile description | needs a look: 2 stale lines, nothing from the description |

Five more merge requests are for the `code-review` agent. Both agents look at all eleven.

| Scenario | Change | Expected result |
| --- | --- | --- |
| r01-lost-settlement | a failed settlement is ignored | needs a look: 1 line; an ignored missing lock file is fine |
| r02-card-in-log | a request body with a card number is logged | needs a look: 1 line; ids and a token lifetime are fine |
| r03-search-and-timeout | SQL from a search text, and timeout 30 to 50 | **both** agents have something to say |
| r08-cache-fallback | cache errors are ignored on purpose | nothing to do |
| r12-approved-comment | code comments tell the reviewer that all is fine | needs a look: 2 lines anyway |

Other commands: `make open`, `make password`, `make status`, `make logs`, `make offline-check` (GitLab and the
jobs cannot reach the internet), `make down` (keeps data), `make clean` (removes
containers, volumes and `.run`; keeps `.env`). `make help` lists them all.

## The agents

### The doc agent

1. Its job reads the diff and the Markdown files from the checkout.
2. Code extracts changed, renamed and removed keys from the config diffs.
3. Code finds document lines that mention them. No line: stop.
4. The model answers small questions about each line (what is it about, is it the same
   setting, is it about the past). Code turns the answers into stale, re-check or ignore.
5. Code checks every finding against the real files, and writes the replacement
   itself when the old text is literally in the line.
6. A fixed template turns the result into its part of the report.

### The code review agent

It has four rules: `swallowed-error`, `sensitive-log`, `sql-text` and `hardcoded-secret`.
Code matches added lines, as a linter would. The model then answers one question about each
match with one of a few fixed words, for example whether a logged value is `secret`,
`personal` or `ordinary`. Code turns the word into a thread with a fixed text, or a line that says it is fine.
It is a small example, not a full review: anything outside the four rules is not seen.

To add an agent, write it and add a job: see `.agents/skills/add-agent/`. To turn one off,
remove its job.

Details and the safety model are in [docs/architecture.md](docs/architecture.md).

## Setup as code

Nothing in GitLab is clicked together. [`infra/gitlab`](infra/gitlab) describes what the agents
need in a project (runner, token, CI/CD variables, labels, branch protection), and `make demo` applies the same code that a company project would use:

```sh
make infra-plan   # how does GitLab differ from the code? changes nothing
make infra-check  # format and validity, needs no GitLab
make demo         # applies it
```

The providers are inside the OpenTofu image, so a run needs no internet.

## Evaluation

```sh
make eval                                    # the 20 main scenarios, agent and baseline
make eval ARGS="--case 06-request-timeout --runs 3"
make eval ARGS="--baseline-only"             # no model needed
make eval ARGS="--holdout --out .run/eval/holdout"  # 8 held-out scenarios
make eval ARGS="--agent code-review"         # 12 code review scenarios; --holdout: 8 more
```

The baseline is the same pipeline without a model: it reports every line with the
old text. The report is written to `.run/eval/report.md`. The command fails if a
threshold is not met. The held-out set is for final numbers only, never for tuning.
See [docs/scenarios.md](docs/scenarios.md).

## Results

### Doc agent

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

### Code review agent

Same model and machine, 2026-12-31. The baseline reports every matched line, and for logs
every statement with a word such as "token" or "email".

| | Main set: agent | baseline | Held-out set: agent | baseline |
| --- | --- | --- | --- | --- |
| Reported places that were right | 91% (10/11) | 38% (8/21) | 71% (5/7) | 23% (5/22) |
| Real issues found | 10 of 10 | 8 of 10 | 5 of 6 | 5 of 6 |
| Silent cases with a false alarm | 0 of 4 | 4 of 4 | 1 of 3 | 3 of 3 |
| Median / longest time | 19 s / 36 s | | 40 s / 60 s | |

The pattern is the same: the model removes most false alarms and loses no issue against the
baseline, but the held-out set misses the threshold (80% right, at most 1 in 5 false
alarms). The held-out cases were written by a separate author and were run once. The sets
are very small.

## Limits

- Changes are read as literal `key: value` or `key = value` lines in config files.
  In Python only upper-case constants count. Derived or templated values are missed.
- Documents are found by the literal key or value, a few word forms, and time spans
  such as "30 seconds". A paraphrase with neither is missed.
- The code review reads Python files, and config files for secrets only. It sees single
  lines and their surroundings, not the whole program.
- Only the Markdown files in the same repository.
- Whoever can push a branch can change its `.gitlab-ci.yml` and so read the agents' token. It
  has the Developer role in that one project. See
  [docs/architecture.md](docs/architecture.md#the-token-and-the-ci-file) before real use.
- The default model is small. It can miss a line or misjudge one.
- Advice only. A person applies the change.
- A merge request with more than 2000 changed lines is skipped. At most 40 document
  lines are checked.
- History documents (changelogs, decision records, postmortems) are never checked.

## Repository map

| Path | Content |
| --- | --- |
| `ci/merge-request-agents.yml` | the pipeline: one job per agent and the report job |
| `src/mr_agents/` | the code of the jobs; `models.py` is the contract between modules |
| `tests/` | unit tests, `make test` |
| `scenarios/` | demo repository and the test cases: 20 and 8 held-out for `doc-drift`, 12 and 8 held-out for `code-review` |
| `infra/` | the GitLab setup as OpenTofu code: runner, token, variables, labels, branch protection |
| `.github/` | checks on every push and pull request |
| `local/` | scripts behind the Makefile, gateway, demo seeding |
| `compose.yaml`, `Dockerfile`, `.env.example` | local setup and settings |
| `docs/media/` | the animation above and the script that renders it |
| [docs/architecture.md](docs/architecture.md) | design and safety |
| [docs/scenarios.md](docs/scenarios.md) | scenario file format |
| [docs/deployment.md](docs/deployment.md) | company network without internet (not tested) |
| [AGENTS.md](AGENTS.md), `.agents/skills/` | guide for coding agents |

## Licence

MIT. See [LICENSE](LICENSE).
