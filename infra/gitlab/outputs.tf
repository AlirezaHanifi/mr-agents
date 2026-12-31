# Holds the runner's token, and the state holds the agents' token too: protect both like a
# password.
output "runner_config" {
  description = "Content of config.toml of the GitLab Runner."
  sensitive   = true
  value = templatefile("${path.module}/runner.toml.tftpl", {
    token      = gitlab_user_runner.agents.token
    gitlab_url = var.job_gitlab_url
    network    = var.job_network
    image      = var.job_image
    concurrent = var.concurrent_jobs
  })
}
