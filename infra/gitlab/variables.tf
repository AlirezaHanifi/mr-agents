variable "project" {
  description = "Full path of the project that the agents watch, for example platform/demo-cluster."
  type        = string
}

variable "token_days" {
  description = "Lifetime of the agents' token. An apply in its last quarter replaces it."
  type        = number
  default     = 30

  validation {
    condition     = var.token_days >= 4 && var.token_days <= 365
    error_message = "Choose between 4 and 365 days."
  }
}

variable "job_settings" {
  description = "Settings of the agents, as CI/CD variables of the project. Not secret."
  type        = map(string)
}

variable "llm_api_key" {
  description = "Key of the model server. Empty if it needs none."
  type        = string
  default     = ""
  sensitive   = true
}

variable "job_gitlab_url" {
  description = "Address of GitLab as the runner and the jobs reach it."
  type        = string
}

variable "job_network" {
  description = "Docker network of the job containers."
  type        = string
}

variable "job_image" {
  description = "The only image that the runner accepts."
  type        = string
  default     = "mr-agents:local"
}

variable "concurrent_jobs" {
  description = "Jobs at the same time. This is the queue in front of the model."
  type        = number
  default     = 2
}
