.DEFAULT_GOAL := help
.PHONY: help demo test eval status logs offline-check down clean

help: ## show this list
	@awk 'BEGIN {FS = ":.*## "} /^[a-z-]+:.*## / {printf "  make %-14s %s\n", $$1, $$2}' Makefile

demo: ## everything from zero: LLM, GitLab, demo merge requests, agent, results
	@local/demo.sh demo

test: ## unit tests (no GitLab, no model, no network)
	@local/demo.sh test

eval: ## measure the agent on all scenarios (ARGS="..." is passed on)
	@local/demo.sh eval $(ARGS)

status: ## containers, LLM and the demo results table
	@local/demo.sh status

logs: ## follow the agent log
	@local/demo.sh logs

offline-check: ## prove GitLab and the agent cannot reach the internet
	@local/demo.sh offline-check

down: ## stop the containers, keep the data
	@local/demo.sh down

clean: ## remove this project's containers, volumes and .run
	@local/demo.sh clean
