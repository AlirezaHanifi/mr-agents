---
name: deploy-offline
description: Checklist for deploying the agent in a network without internet. Use when planning or reviewing such a deployment.
---

# Deploy without internet

Follow `docs/deployment.md`. That page has not been tested, so verify each step and
tell the user what you could not check. Do not deploy or create tokens without
their approval.

## Checklist

- [ ] Agent image built for `linux/amd64` with `BASE_IMAGE` from the internal registry
- [ ] vLLM image pinned to a version that supports the model
- [ ] Weights copied and sha256 verified
- [ ] vLLM runs from the local path with `HF_HUB_OFFLINE=1` and tool calling flags
- [ ] Project access token: Reporter role, `api` scope, expiry and rotation planned
- [ ] Token file and data directory accessible to user 10001
- [ ] CA bundle set if GitLab uses a private CA
- [ ] One opted-in project; team knows open merge requests are analyzed at first start
- [ ] Someone reads `runs.jsonl` in the first week
