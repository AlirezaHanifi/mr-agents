.DEFAULT_GOAL := help
.PHONY: help demo test eval open password status logs offline-check infra-plan infra-check lint down clean

help: ## show this list
	@awk 'BEGIN {FS = ":.*## "} /^[a-z-]+:.*## / {printf "  make %-14s %s\n", $$1, $$2}' Makefile

demo: ## everything from zero: LLM, GitLab, runner, demo merge requests, results
	@local/demo.sh demo

open: ## open the demo merge requests in the browser
	@local/demo.sh open

password: ## print the password of the GitLab root user
	@local/demo.sh password

test: ## unit tests (no GitLab, no model, no network)
	@local/demo.sh test

lint: ## ruff (needs uv, or ruff on the path)
	@if command -v uvx >/dev/null; then run="uvx ruff@0.17.8"; else run=ruff; fi; \
	  $$run check . && $$run format --check .

infra-plan: ## show how GitLab differs from infra/gitlab (changes nothing)
	@local/demo.sh infra-plan

infra-check: ## format and validity of infra/gitlab (no GitLab needed)
	@local/demo.sh infra-check

eval: ## measure the agent on all scenarios (ARGS="..." is passed on)
	@local/demo.sh eval $(ARGS)

status: ## containers, LLM and the demo results table
	@local/demo.sh status

logs: ## follow the log of the GitLab Runner
	@local/demo.sh logs

offline-check: ## prove GitLab and the jobs cannot reach the internet
	@local/demo.sh offline-check

down: ## stop the containers, keep the data
	@local/demo.sh down

clean: ## remove this project's containers, volumes and .run
	@local/demo.sh clean
