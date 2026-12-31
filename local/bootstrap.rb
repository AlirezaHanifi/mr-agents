# Run inside the GitLab container: gitlab-rails runner /opt/mr-agents/bootstrap.rb
# Creates (or renews) a root access token whose value comes from .env, so the demo
# can be set up without anyone clicking in the UI. Safe to run again.
value = ENV.fetch("GITLAB_ADMIN_TOKEN")
abort "GITLAB_ADMIN_TOKEN is shorter than 20 characters" if value.length < 20

root = User.find_by_username!("root")
existing = PersonalAccessToken.find_by_token(value)

if existing&.active? && existing.user_id == root.id
  puts "admin token is already valid"
else
  root.personal_access_tokens.where(name: "mr-agents-bootstrap").find_each(&:destroy!)
  token = root.personal_access_tokens.build(
    name: "mr-agents-bootstrap", scopes: [:api], expires_at: 7.days.from_now
  )
  token.organization_id = root.organization_id if token.respond_to?(:organization_id=)
  token.set_token(value)
  token.save!
  puts "admin token created"
end

# Nobody but you should be able to create an account on the demo instance.
settings = ApplicationSetting.current
settings.signup_enabled = false
settings.save!
