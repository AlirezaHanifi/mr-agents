# Architecture

Agents look at every merge request (MR) as GitLab CI jobs and show in GitLab what they did.

```text
             internal network, no route out
  +-----------------------------------------------------------+
  |  GitLab  <---- asks for jobs ----  Runner                 |
  |     ^                                | starts a container |
  |     |                                v                    |
  |     +--- clone, artifacts, API ---  job                   |
  +-----|--------------------------------|--------------------+
        |        gateway (TCP forward)   v
  browser on the host             LLM server (vLLM, OpenAI API)
```

In the demo everything is on one machine. The parts only talk HTTP, so in production each can
have its own server.

## The pipeline

`ci/merge-request-agents.yml` is the whole process.

| Job | Reads | Writes | Token |
| --- | --- | --- | --- |
| `doc-drift`, `code-review` | the checkout (`checkout.py`) and the model | `ai-result/<agent>.json`, an artifact | none |
| `ai-report` | those artifacts, the MR through the API | comment, label, threads (`publish.py`) | `AI_AGENTS_TOKEN` |

- **Queue**: the runner takes `CONCURRENT_JOBS` jobs at a time, because they share one model.
- **New commit**: the jobs are `interruptible`, so GitLab cancels the older pipeline. If an old
  `ai-report` still runs, it sees that the MR has a newer commit and publishes nothing.
- **Failure**: a job is retried once. After that it is red with a warning, the report says "did
  not run", and `allow_failure` keeps the merge possible. `ai-report` runs in any case, and an
  agent without a result is shown as failed, never as "nothing found".
- **Log**: `joblog.py` prints each question to the model in a folded section and the answer
  below it. Control characters are replaced, so an MR cannot forge log sections.

`registry.py` lists the agents. The jobs do the shared work. An agent only turns a merge
request into a report, and that into a card and threads.

## What is published

`publish.py` is the only module that writes to GitLab. Silence is not a result: an agent that
has nothing to say must be told apart from one that crashed or never ran.

| Channel | Rule |
| --- | --- |
| Report comment (`report.py`) | one per MR, edited in place, with a link to each job log |
| Label | exactly one of three |
| Thread | one per code review problem, with a key that survives moved lines |

Findings never fail a job: advice must not block a merge.

## Code review agent

| Step | Module | Who decides |
| --- | --- | --- |
| Match added lines against four rules | `code_review/candidates.py` | code |
| Answer one question per match, from 2 or 3 fixed words | `code_review/agent.py` | **model** |
| Map the word to report or silence | `code_review/rules.py` | code |
| Render path, line and a fixed text | `code_review/render.py` | code |

Rules: `swallowed-error`, `sensitive-log`, `sql-text`, `hardcoded-secret`. The model sees 8
lines around the match and nothing else, not even the title or description. At most 12
matches are checked. The comment never repeats the matched line, which may hold a
secret. The job log does, because it shows the question to the model.

## Pipeline of the doc agent

| Step | Module | Who decides |
| --- | --- | --- |
| Read the diff and the documents from the checkout | `checkout.py` | code |
| Extract changed keys and values from the diff | `doc_drift/changes.py` | code |
| Find doc lines that mention them, skipping history; none: stop | `doc_drift/docs.py` | code |
| Look around with read-only tools, judge each line | `doc_drift/agent.py`, `llm.py` | **model** |
| Check findings, write literal replacements | `doc_drift/validate.py`, `doc_drift/replace.py` | code |
| Render the comment from a fixed template | `doc_drift/render.py` | code |
| Create the comment, or update the existing one | `publish.py`, in `ai-report` | code |

`doc_drift/pipeline.py` joins the middle steps: `analyze(mr, client, max_steps) -> Report`.
It does no I/O except model calls, so the evaluation runs exactly the production code.
History documents are `CHANGELOG*`, `HISTORY*`, `RELEASE*NOTES*` and anything under
`decisions/`, `adr/` or `postmortems/`.
`doc_drift/baseline.py` is the same pipeline without a model: it reports every line that contains
the old value. The model must beat it to be worth its cost.

## The doc agent's model loop

Hit lines are judged in batches of 8, each in its own short conversation of at most
`AGENT_MAX_STEPS` calls. Each shown line has a hit id. The model has three tools:

- `search_docs(query)`: lines of the MR's documents that contain the text.
- `read_file(path, start_line)`: a numbered window of one document.
- `submit(findings)`: for each hit id, four small answers: `subject`, `same_setting`,
  `past_words` and `says` (`value`, `support`, `neither`). A line the model found itself
  has hit id 0, `path`, `line` and `quote`. Unanswered hits are asked for once more.

Code turns the answers into a verdict. In tests a 4B model was poor at "is this line
stale?", but good at the smaller questions:

| Answers | Verdict | In the comment |
| --- | --- | --- |
| other setting, or quoted past words that are really in the line, or `neither` | `historical` | nothing |
| `support` ("the newest release that supports ...") | `reverify` | "please re-check" |
| otherwise | `stale` | a suggested new line |

If the old value or renamed key is literally in a stale line, code writes the
replacement. The model writes one only otherwise ("half a minute"). A removed key
is always `reverify`. If lines stay undecided and no finding survives, the outcome
is `MODEL_ERROR`, not "no drift", and the job fails.

The tools read an in-memory snapshot of the `*.md` files. The model has no network,
shell, token or write access.

## Safety

The diff, title and documents are written by whoever opened the MR, so assume they
can take over the model completely. These hold anyway:

1. The jobs that read the MR and talk to the model have no token. The model cannot choose the
   project, the MR or the action.
2. `ai-report` has the token. It has no checkout and makes no model call.
3. No code from the MR is executed. Python runs with `PYTHONSAFEPATH`, so a `json.py` in the
   repository is not imported, and git ignores the MR's `.gitattributes`.
4. A finding is dropped unless its quote is really in the document, that passage
   mentions the change, and the replacement is a small edit that introduces no
   number, identifier or link that is not in the old line or the change itself.
5. No free text from the model reaches the comment. The only model text shown is a
   validated replacement, inside a code fence it cannot close.
   Its answers go to the job log only.
6. One report per MR, found by a hidden marker **and** the bot's own user id.

## The token and the CI file

GitLab runs the `.gitlab-ci.yml` of the branch. So whoever can push a branch can change the
jobs and read every variable that is not protected, also `AI_AGENTS_TOKEN`: its environment
scope keeps it out of the other jobs, but not away from somebody who edits the file. The token
is a **project access token with the Developer role**, so it gives little to people who are
Developers already, apart from acting under the name of the bot. The default branch must stay
protected, and `infra/gitlab` does that.

This is accepted for the proof of concept. Before real use, keep the file and the token out of
the watched repository. Two ways that work in every GitLab edition:

- Set "CI/CD configuration file" of the project to a file in another project
  (`agents.yml@platform/ci`), which only its maintainers can change.
- Let a trigger job start the report in a separate project, which alone holds the token.

Merge requests from forks run in the fork, without the variables and the runner of this
project, so they get no report.

## Why CI jobs and not a service

An earlier version was a service woken by a webhook. It worked, but the work happened out of
sight and GitLab only displayed a status. As CI jobs, the definition, the logs, the results,
Retry and the history are where the team already looks, and there is no queue, state file or
server to operate. The price is a runner and the point above about the token. A service is the
better choice for an agent that answers comments, because GitLab starts no pipeline for them.

## Out of scope

Pushing document fixes, documents in other repositories, RAG, answering comments, a UI.
