"""Settings, read from environment variables only. Documented in .env.example."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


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
class GitLabSettings:
    url: str
    project: str  # full path, for example platform/demo-cluster
    token: str
    poll_seconds: float
    data_dir: Path  # state.json and runs.jsonl

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> GitLabSettings:
        token = env.get("GITLAB_TOKEN", "")
        token_file = env.get("GITLAB_TOKEN_FILE", "")
        if not token and token_file:
            try:
                token = Path(token_file).read_text(encoding="utf-8").strip()
            except OSError as error:
                raise ConfigError(f"cannot read GITLAB_TOKEN_FILE: {error}") from error
        missing = [
            name
            for name, value in (
                ("GITLAB_URL", env.get("GITLAB_URL", "")),
                ("GITLAB_PROJECT", env.get("GITLAB_PROJECT", "")),
                ("GITLAB_TOKEN or GITLAB_TOKEN_FILE", token),
            )
            if not value
        ]
        if missing:
            raise ConfigError("missing settings: " + ", ".join(missing))
        return cls(
            url=env["GITLAB_URL"].rstrip("/"),
            project=env["GITLAB_PROJECT"],
            token=token,
            poll_seconds=float(env.get("POLL_SECONDS", "10")),
            data_dir=Path(env.get("DATA_DIR", ".run/data")),
        )
