# Architecture

A merge request (MR) changes a config value; some document still states the old one.
The agent finds that document and posts **one** comment with the proposed text, or
stays silent and logs why.

```text
             internal network, no route out
  +--------------------------------------------------+
  |  GitLab CE  <---- poll / one comment ----  agent |
  +------^--------------------------------------|----+
         |            gateway (TCP forward)     v
  browser on the host                    LLM server (vLLM, OpenAI API)
```

## Pipeline

| Step | Module | Who decides |
| --- | --- | --- |
| Find open MRs with a new head commit | `service.py`, `gitlab.py` | code |
| Extract changed keys and values from the diff | `changes.py` | code |
| Find doc lines that mention them, skipping history; none: stop | `docs.py` | code |
| Look around with read-only tools, judge each line | `agent.py`, `llm.py` | **model** |
| Check findings, write literal replacements | `validate.py`, `replace.py` | code |
| Render the comment from a fixed template | `render.py` | code |
| Create the comment, or update the existing one | `gitlab.py` | code |

`pipeline.py` joins the middle steps: `analyze(mr, client, max_steps) -> Report`.
It does no I/O except model calls, so the evaluation runs exactly the production code.
History documents are `CHANGELOG*`, `HISTORY*`, `RELEASE*NOTES*` and anything under
`decisions/`, `adr/` or `postmortems/`.
`baseline.py` is the same pipeline without a model: it reports every line that contains
the old value. The model must beat it to be worth its cost.

## Agent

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
is `MODEL_ERROR`, not "no drift"; the service retries it up to 3 times.

The tools read an in-memory snapshot of the `*.md` files. The model has no network,
shell, token or write access.

## Safety

The diff, title and documents are written by whoever opened the MR, so assume they
can take over the model completely. These hold anyway:

1. The model never sees the token and cannot choose the project, the MR or the action.
2. The GitLab token is a **project access token with the Reporter role**: it can
   comment, it cannot push, approve or merge.
3. The agent is a separate service. It never runs code or CI config from the MR.
4. A finding is dropped unless its quote is really in the document, that passage
   mentions the change, and the replacement is a small edit that introduces no
   number, identifier or link that is not in the old line or the change itself.
5. No free text from the model reaches the comment. The only model text shown is a
   validated replacement, inside a code fence it cannot close.
   Its answers go to the log only.
6. One comment per MR, found by a hidden marker **and** the bot's own user id.

## Out of scope

Pushing document fixes, reviewing code quality, documents in other repositories,
RAG, multiple agents, a UI.
