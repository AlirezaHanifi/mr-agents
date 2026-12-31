---
name: deploy-offline
description: Checklist for deploying the agent in a network without internet. Use when planning or reviewing such a deployment.
---

# Deploy without internet

Follow `docs/deployment.md`. That page has not been tested, so verify each step and
tell the user what you could not check. Do not deploy or create tokens without
their approval.

## Checklist

- [ ] Image of the jobs built for `linux/amd64` with `BASE_IMAGE` from the internal registry
- [ ] vLLM image pinned to a version that supports the model
- [ ] Weights copied and sha256 verified
- [ ] vLLM runs from the local path with `HF_HUB_OFFLINE=1` and tool calling flags
- [ ] Project access token: Developer role, default branch protected, `api` scope, expiry and rotation planned
- [ ] Runner on its own machine, with the job image and helper image in the internal registry
- [ ] Decided where the CI file and the token live (`docs/architecture.md`, "The token and the CI file")
- [ ] CA bundle set if GitLab uses a private CA
- [ ] One opted-in project; team knows what the agents do
- [ ] Someone reads the job artifacts in the first week
