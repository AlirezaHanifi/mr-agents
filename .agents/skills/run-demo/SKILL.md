---
name: run-demo
description: Start the local demo, verify the results and fix common start-up errors. Use when asked to run, try or debug the demo.
---

# Run the demo

## Start

1. `make demo` from the repository root. It is safe to run again.
2. At a terminal it opens the merge requests in the browser (`OPEN_BROWSER=0`: no).
   `make open` opens them again, `make password` prints the login password. Do not
   run `make password` yourself: it puts the password in your transcript.
3. It waits up to 30 minutes for the pipelines of the eleven demo merge requests.

## Verify

- `make status`: containers, LLM state and the results table.
- "as expected" `yes` means the run matched the scenario. `no: ...` is a model miss,
  not a broken setup.
- The job log in GitLab has every question and answer; the artifact `ai-result/` the details.
  `make logs` is the log of the runner.
- Every demo merge request has a report by "AI agents", an `ai:` label and a pipeline with the
  jobs `doc-drift`, `code-review` and `ai-report`.
- `make offline-check`: GitLab and the jobs cannot reach the internet.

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
| some pipelines did not finish | open the pipeline in GitLab; if jobs are pending, `make logs` |
| the runner cannot reach GitLab | `make logs` |
| configuration error: not set (job log) | the CI/CD variable is missing: `make infra-plan` |

## Stop

`make down` keeps data. `make clean` deletes volumes and `.run`, so ask first.
`local/llm.sh stop` stops only a vLLM server that this project started.
