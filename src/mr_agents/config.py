"""Settings, read from environment variables only. In a job, GitLab CI sets them all."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass


class ConfigError(Exception):
    """A required setting is missing or invalid."""


@dataclass(frozen=True)
class LLMSettings:
    base_url: str
    model: str
    api_key: str
    timeout: float
    max_steps: int

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> LLMSettings:
        return cls(
            base_url=env.get("LLM_BASE_URL", "http://127.0.0.1:8000/v1").rstrip("/"),
            model=env.get("LLM_MODEL", "mlx-community/Qwen3.5-4B-MLX-4bit"),
            api_key=env.get("LLM_API_KEY", ""),
            timeout=float(env.get("LLM_TIMEOUT_SECONDS", "300")),
            max_steps=int(env.get("AGENT_MAX_STEPS", "8")),
        )


@dataclass(frozen=True)
class MergeRequestSettings:
    """What GitLab tells every job of a merge request pipeline."""

    iid: int
    title: str
    description: str  # GitLab cuts it after 2700 characters
    sha: str
    base_sha: str  # where the branch started: the diff is taken from here
    pipeline_id: int

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> MergeRequestSettings:
        _require(
            env,
            "CI_MERGE_REQUEST_IID",
            "CI_MERGE_REQUEST_DIFF_BASE_SHA",
            "CI_COMMIT_SHA",
            "CI_PIPELINE_ID",
        )
        return cls(
            iid=int(env["CI_MERGE_REQUEST_IID"]),
            title=env.get("CI_MERGE_REQUEST_TITLE", ""),
            description=env.get("CI_MERGE_REQUEST_DESCRIPTION", ""),
            sha=env["CI_COMMIT_SHA"],
            base_sha=env["CI_MERGE_REQUEST_DIFF_BASE_SHA"],
            pipeline_id=int(env["CI_PIPELINE_ID"]),
        )


@dataclass(frozen=True)
class GitLabSettings:
    url: str
    project: str  # full path, for example platform/demo-cluster
    token: str

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> GitLabSettings:
        _require(env, "CI_SERVER_URL", "CI_PROJECT_PATH", "AI_AGENTS_TOKEN")
        return cls(
            # The address for people may not work inside a job, as in the demo (localhost).
            url=(env.get("AI_GITLAB_URL") or env["CI_SERVER_URL"]).rstrip("/"),
            project=env["CI_PROJECT_PATH"],
            token=env["AI_AGENTS_TOKEN"],
        )


def _require(env: Mapping[str, str], *names: str) -> None:
    missing = [name for name in names if not env.get(name)]
    if missing:
        raise ConfigError("not set: " + ", ".join(missing))
