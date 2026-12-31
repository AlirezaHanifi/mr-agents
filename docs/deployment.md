# Deploying in a network without internet

**This page has NOT been tested.** Only the local demo (`make demo`) has been run.
Treat every command here as a starting point and check it in your environment.

`compose.yaml` and the gateway are for the demo. In a company network you use your
existing GitLab, a GitLab Runner and one vLLM server.

## What to carry in

Prepare these on a machine with internet access.

| Item | How |
| --- | --- |
| Image of the jobs | build it, then `docker save` |
| Runner helper image | only if your runners do not have it yet |
| vLLM image | `docker pull --platform linux/amd64 vllm/vllm-openai:<tag>`, then `docker save` |
| Model weights | a tar file of `Qwen/Qwen3.5-9B` plus its sha256 |
| This repository | an archive of the source |

Pick a vLLM version that supports Qwen3.5, and pin the tag.

## Build the image of the jobs

The build installs git with `apt-get`. Build where there is internet, or use a base image that
points at your internal package mirror:

```sh
docker build --platform linux/amd64 \
  --build-arg BASE_IMAGE=registry.example.internal/library/python:3.12-slim \
  -t registry.example.internal/platform/mr-agents:1 .
```

## Model weights

Ship the weights as a raw artifact (for example in your artifact repository), not
inside an image.

```sh
# outside
hf download Qwen/Qwen3.5-9B --local-dir Qwen3.5-9B
tar -cf Qwen3.5-9B.tar Qwen3.5-9B
shasum -a 256 Qwen3.5-9B.tar > Qwen3.5-9B.tar.sha256

# inside, on the GPU host
sha256sum -c Qwen3.5-9B.tar.sha256
tar -xf Qwen3.5-9B.tar -C /srv/models
```

## vLLM on one 32 GB GPU

```sh
docker run -d --name vllm --restart unless-stopped \
  --gpus '"device=0"' --ipc=host -p 8000:8000 \
  -v /srv/models/Qwen3.5-9B:/models/Qwen3.5-9B:ro \
  -e HF_HUB_OFFLINE=1 \
  -e VLLM_API_KEY \
  registry.example.internal/vllm/vllm-openai:<tag> \
  --model /models/Qwen3.5-9B --served-model-name Qwen/Qwen3.5-9B \
  --max-model-len 8192 \
  --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3
```

Set `VLLM_API_KEY` in your shell first and give the jobs the same value as
`TF_VAR_llm_api_key`. The agent's prompts are sized for an 8192 token context.

## GitLab

The setup is code in `infra/gitlab`: a runner, a project access token with the **Developer**
role, the CI/CD variables, the labels, and protection of the default branch. The demo applies
the same code. For a real project:

1. Build the image where there is internet, or point `TF_CLI_CONFIG_FILE` at an internal
   provider mirror: `docker build --platform linux/amd64 -t mr-agents-infra:1 infra`.
2. Keep the state in GitLab, not on a laptop. Add `infra/gitlab/backend.tf` with
   `terraform { backend "http" {} }` and follow "GitLab-managed Terraform state" in the
   GitLab docs. The state contains the token of the agents and of the runner.
3. Set `GITLAB_BASE_URL`, `GITLAB_TOKEN` (a Maintainer of the project), `TF_VAR_project`, the
   `TF_VAR_job_*` variables and `TF_VAR_job_settings` (see the `infra` service in
   `compose.yaml` for an example). Run `tofu plan` in merge requests and `tofu apply` on the default
   branch.
4. If somebody protected the default branch already, import it first:
   `tofu import gitlab_branch_protection.default <project id>:<branch>`.
5. Run it on a schedule: an apply in the last quarter of the token's life replaces the token
   and the CI/CD variable. It keeps the bot user, so the agents still own their report.

Your administrator may have disabled project access tokens. The demo uses GitLab
CE 19.7.0; other versions are untested.

## Pipeline and runner

1. Read [The token and the CI file](architecture.md#the-token-and-the-ci-file) and choose where
   `ci/merge-request-agents.yml` lives. To add the jobs to a project that has a pipeline, use
   `include:`, and adapt `stages`.
2. Change `image:` in that file to your registry.
3. Write the runner's `config.toml` with `tofu output -raw runner_config`, or use a runner that
   you have and leave `gitlab_user_runner` out. In the demo the runner uses the Docker socket,
   which gives it full control over that machine. Give it a machine of its own.
4. `concurrent` in `config.toml` limits the load on the model.

- With a private CA, add the bundle to the image and set `SSL_CERT_FILE` to it.
- The report job does not follow GitLab redirects. Use the final `https` URL.
- Do not set `HTTP_PROXY` for the jobs, or model calls may go through it.

The variables of the jobs are the ones in `src/mr_agents/config.py`.

## First week

- Choose one project whose team opts in.
- Open merge requests get their report with their next commit.
- Look at the `ai-agents` jobs daily. The artifact of each has `outcome`, `findings`,
  `rejections` (with the rule that failed), `seconds` and `error`.
- Watch for repeated `model_error`, and ask the team which comments were wrong.
- The job logs contain code, document lines and model text. If the project is internal or
  public, turn off "Project-based pipeline visibility", or outsiders can read them.
- To stop: remove the jobs and revoke the token. Comments already posted stay.
