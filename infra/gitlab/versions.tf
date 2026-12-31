terraform {
  required_version = ">= 1.11"

  required_providers {
    gitlab = {
      source  = "gitlabhq/gitlab"
      version = "~> 19.7"
    }
  }
}

# The address and the credentials come from GITLAB_BASE_URL and GITLAB_TOKEN, never from code.
provider "gitlab" {}
