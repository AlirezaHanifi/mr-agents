# Deploying in a network without internet

**This page has NOT been tested.** Only the local demo (`make demo`) has been run.
Treat every command here as a starting point and check it in your environment.

`compose.yaml` and the gateway are for the demo. In a company network you use your
existing GitLab, one vLLM server and one agent container.

## What to carry in

Prepare these on a machine with internet access.

| Item | How |
| --- | --- |
| Agent image | build it, then `docker save` |
| vLLM image | `docker pull --platform linux/amd64 vllm/vllm-openai:<tag>`, then `docker save` |
| Model weights | a tar file of `Qwen/Qwen3.5-9B` plus its sha256 |
| This repository | an archive of the source |

Pick a vLLM version that supports Qwen3.5, and pin the tag.

## Build the agent image

The build downloads nothing except the base image. Inside the network, point
`BASE_IMAGE` at your internal registry:

```sh
docker build --platform linux/amd64 \
  --build-arg BASE_IMAGE=registry.example.internal/library/python:3.12-slim \
  -t registry.example.internal/platform/doc-drift-agent:1 .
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

Set `VLLM_API_KEY` in your shell first and give the agent the same value as
`LLM_API_KEY`. The agent's prompts are sized for an 8192 token context.

## GitLab

In the project, create a **project access token** with the **Reporter** role and the
**api** scope. With it the agent can read and comment. It cannot push or merge.
Your administrator may have disabled project access tokens. The demo uses GitLab
CE 19.7.0; other versions are untested.

## Agent settings

```sh
# agent.env
GITLAB_URL=https://gitlab.example.internal
GITLAB_PROJECT=platform/your-project
GITLAB_TOKEN_FILE=/run/dda/agent_token
DATA_DIR=/data
LLM_BASE_URL=http://gpu-host.example.internal:8000/v1
LLM_MODEL=Qwen/Qwen3.5-9B
LLM_API_KEY=change-me
POLL_SECONDS=60
```

```sh
docker run -d --name doc-drift-agent --restart unless-stopped \
  --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  --env-file agent.env \
  -v /srv/dda/secrets:/run/dda:ro -v /srv/dda/data:/data \
  registry.example.internal/platform/doc-drift-agent:1
```

- The container runs as user 10001. It must read the token file and write `/data`.
- With a private CA, mount the bundle and set `SSL_CERT_FILE` to it.
- The agent does not follow GitLab redirects. Use the final `https` URL.
- Do not set `HTTP_PROXY` for the container, or model calls may go through it.
- The token is read at start. Restart the agent after you rotate it. Rotate the
  token instead of creating a new one, so the agent still owns its comments.
- Run one agent per project and per data directory.

Other settings are described in [.env.example](../.env.example).

## First week

- Choose one project whose team opts in. The agent watches only `GITLAB_PROJECT`.
- On first start it analyzes every open merge request. Expect several comments.
- Read `/data/runs.jsonl` daily. Each line has `outcome`, `findings`, `rejections`
  (with the rule that failed), `comment`, `seconds` and `error`.
- Watch for repeated `model_error`, and ask the team which comments were wrong.
- The log contains document lines and model text. Protect it like the repository.
- To stop: stop the container and revoke the token. Comments already posted stay.
