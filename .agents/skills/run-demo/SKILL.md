---
name: run-demo
description: Start the local demo, verify the results and fix common start-up errors. Use when asked to run, try or debug the demo.
---

# Run the demo

## Start

1. `make demo` from the repository root. It is safe to run again.
2. It waits up to 30 minutes for the six demo merge requests.

## Verify

- `make status`: containers, LLM state and the results table.
- "as expected" `yes` means the run matched the scenario. `no: ...` is a model miss,
  not a broken setup.
- `make logs`: one line per analysis. `.run/data/runs.jsonl` has the details.
- `make offline-check`: GitLab and the agent cannot reach the internet.

## Errors

| Message | Fix |
| --- | --- |
| the Docker daemon is not running | start Docker |
| Docker has less than 4 GB of memory | raise the limit, about 6 GB is comfortable |
| port 8929 is in use | free it, or set `GITLAB_PORT` in `.env` |
| vllm is not installed | see Quick start in README, or use another server |
| only starts vLLM on Apple silicon | run a server, set `LLM_UPSTREAM` and `LLM_MODEL` |
| vLLM stopped while starting | read `.run/llm.log` |
| does not serve MODEL | set `LLM_MODEL` to a name from the server's `/v1/models` |
| GitLab is not healthy after 15 minutes | `docker compose logs gitlab`, check memory |
| the admin token does not work after bootstrap | `docker compose logs gitlab` |
| .env needs GITLAB_ROOT_PASSWORD and GITLAB_ADMIN_TOKEN | fill both, see `.env.example` |
| some merge requests were not handled | `make logs`; `model_error` is retried |
| configuration error: missing settings | the named variable is not set for the agent |

## Stop

`make down` keeps data. `make clean` deletes volumes and `.run`, so ask first.
`local/llm.sh stop` stops only a vLLM server that this project started.
