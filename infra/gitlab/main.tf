# Everything the agents need in one GitLab project. The project itself already exists.

data "gitlab_project" "this" {
  path_with_namespace = var.project
}

# The name is what people see as the author of the report.
resource "gitlab_project_access_token" "agents" {
  project      = data.gitlab_project.this.id
  name         = "AI agents"
  description  = "Used by the mr-agents service. Managed as code in infra/gitlab."
  access_level = "developer" # labels and resolving threads need it
  scopes       = ["api"]

  rotation_configuration = {
    expiration_days    = var.token_days
    rotate_before_days = ceil(var.token_days / 4)
  }
}

# The token above could push to an unprotected branch, so the default branch is protected here
# and not by a hope that somebody did it.
resource "gitlab_branch_protection" "default" {
  project            = data.gitlab_project.this.id
  branch             = data.gitlab_project.this.default_branch
  push_access_level  = "maintainer"
  merge_access_level = "maintainer"
  allow_force_push   = false
}

# Only the ai-report job runs in this environment, so only that job gets the token.
resource "gitlab_project_variable" "token" {
  project           = data.gitlab_project.this.id
  key               = "AI_AGENTS_TOKEN"
  value             = gitlab_project_access_token.agents.token
  description       = "Writes the report. Only for the ai-report job."
  environment_scope = "ai-agents"
  masked            = true
  raw               = true
}

resource "gitlab_project_variable" "setting" {
  for_each = var.job_settings

  project     = data.gitlab_project.this.id
  key         = each.key
  value       = each.value
  description = "Setting of the AI agents. Managed as code in infra/gitlab."
  raw         = true
}

resource "gitlab_project_variable" "llm_api_key" {
  count = nonsensitive(var.llm_api_key != "") ? 1 : 0

  project     = data.gitlab_project.this.id
  key         = "LLM_API_KEY"
  value       = var.llm_api_key
  description = "Key of the model server."
  masked      = true
  raw         = true
}

resource "gitlab_user_runner" "agents" {
  runner_type = "project_type"
  project_id  = data.gitlab_project.this.id
  description = "mr-agents"
  untagged    = true
  locked      = true
}

# The names are the ones in src/mr_agents/report.py; a test compares them.
resource "gitlab_project_label" "result" {
  for_each = {
    "ai: please look"   = { color = "#E67E22", description = "An agent found something for you" }
    "ai: nothing to do" = { color = "#2DA160", description = "All agents looked, nothing to do" }
    "ai: failed"        = { color = "#DD2B0E", description = "An agent could not run" }
  }

  project     = data.gitlab_project.this.id
  name        = each.key
  color       = each.value.color
  description = each.value.description
}
