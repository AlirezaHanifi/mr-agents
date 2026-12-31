#!/usr/bin/env bash
# Everything behind the Makefile targets. usage: local/demo.sh <target>
set -euo pipefail
. "$(dirname "$0")/common.sh"

# Containers write to .run/ as you, so the files stay yours.
RUN_UID="$(id -u)"
RUN_GID="$(id -g)"
export RUN_UID RUN_GID

GITLAB_IMAGE=gitlab/gitlab-ce:19.7.0-ce.0

# Compose insists on the password even for commands that never use it.
compose() {
  if [ -f .env ]; then
    docker compose "$@"
  else
    GITLAB_ROOT_PASSWORD=unused docker compose "$@"
  fi
}
port() { setting GITLAB_PORT 8929; }
mr_list_url() {
  printf 'http://localhost:%s/%s/-/merge_requests' "$(port)" "$(setting GITLAB_PROJECT platform/demo-cluster)"
}
random_hex() { od -An -tx1 -N"$1" /dev/urandom | tr -d ' \n'; }

need_docker() {
  command -v docker >/dev/null || die "docker is not installed (install Docker Desktop)."
  docker info >/dev/null 2>&1 || die "the Docker daemon is not running (start Docker Desktop)."
  docker compose version >/dev/null 2>&1 || die "Docker Compose v2 is missing."
}

open_url() {
  case "$(uname -s)" in
    Darwin) open "$1" ;;
    *) command -v xdg-open >/dev/null && xdg-open "$1" >/dev/null 2>&1 ;;
  esac
}

# Only for a person at a terminal: never in a script, in CI or with OPEN_BROWSER=0.
open_browser() {
  [ -t 1 ] && [ -z "${CI:-}" ] && [ "$(setting OPEN_BROWSER 1)" != 0 ] || return 0
  if open_url "$1"; then
    echo "opened in your browser (OPEN_BROWSER=0 turns this off)"
  else
    echo "could not open a browser: use the address above"
  fi
}

login_help() {
  cat <<TEXT
  Merge requests:  $(mr_list_url)
  Log in as:       root
  Password:        run "make password" in another terminal
TEXT
}

prerequisites() {
  say "checking prerequisites"
  need_docker
  command -v curl >/dev/null || die "curl is not installed."
  local memory
  memory="$(docker info --format '{{.MemTotal}}')"
  [ "$memory" -ge 4000000000 ] ||
    die "Docker has less than 4 GB of memory; GitLab needs about 3 GB (Docker Desktop > Settings > Resources)."
  docker image inspect "$GITLAB_IMAGE" >/dev/null 2>&1 ||
    echo "note: $GITLAB_IMAGE is not here yet and will be pulled (several GB)."
  if [ -z "$(compose ps -q gateway 2>/dev/null)" ] && command -v lsof >/dev/null &&
    lsof -nP -iTCP:"$(port)" -sTCP:LISTEN >/dev/null 2>&1; then
    die "port $(port) is in use. Stop what uses it, or set GITLAB_PORT in .env."
  fi
  echo "ok"
}

create_env() {
  if [ ! -f .env ]; then
    say "creating .env with random secrets"
    (
      umask 077
      sed -e "s/^GITLAB_ROOT_PASSWORD=.*/GITLAB_ROOT_PASSWORD=$(random_hex 16)/" \
        -e "s/^GITLAB_ADMIN_TOKEN=.*/GITLAB_ADMIN_TOKEN=glpat-$(random_hex 20)/" \
        .env.example >.env
    )
  fi
  [ -n "$(setting GITLAB_ROOT_PASSWORD '')" ] && [ -n "$(setting GITLAB_ADMIN_TOKEN '')" ] ||
    die ".env needs GITLAB_ROOT_PASSWORD and GITLAB_ADMIN_TOKEN (see .env.example)."
}

run_dirs() {
  mkdir -p .run/runner .run/infra .run/eval
  chmod 700 .run/runner .run/infra # both hold tokens
}

ensure_llm() {
  say "checking the LLM server"
  local model models
  model="$(setting LLM_MODEL mlx-community/Qwen3.5-4B-MLX-4bit)"
  if ! models="$(llm_models)"; then
    local/llm.sh start
    models="$(llm_models)" || die "the LLM server does not answer at $(llm_host_url)."
  fi
  case "$models" in
    *"\"$model\""*) echo "ok: $model at $(llm_host_url)" ;;
    *) die "the server at $(llm_host_url) does not serve $model. Set LLM_MODEL in .env." ;;
  esac
}

wait_for_gitlab() {
  local id state waited=0
  id="$(compose ps -q gitlab)"
  while true; do
    state="$(docker inspect -f '{{.State.Status}} {{.State.Health.Status}}' "$id")"
    case "$state" in
      "running healthy") break ;;
      exited*) die "GitLab stopped. See: docker compose logs gitlab" ;;
    esac
    [ "$waited" -lt 900 ] || die "GitLab is not healthy after 15 minutes. See: docker compose logs gitlab"
    [ $((waited % 20)) -ne 0 ] || echo "  ${waited}s  ${state}  (first start takes 3 to 6 minutes)"
    sleep 5
    waited=$((waited + 5))
  done
  # The gateway must pass requests through before anything else can use them.
  until curl -fs --noproxy '*' -o /dev/null --max-time 5 "http://127.0.0.1:$(port)/users/sign_in"; do
    [ "$waited" -lt 900 ] || die "GitLab does not answer on http://localhost:$(port)."
    sleep 5
    waited=$((waited + 5))
  done
  echo "GitLab is ready (waited ${waited}s)"
}

admin_token_works() {
  printf 'header = "PRIVATE-TOKEN: %s"\n' "$(setting GITLAB_ADMIN_TOKEN '')" |
    curl -fsS --noproxy '*' -o /dev/null --max-time 30 -K - "http://127.0.0.1:$(port)/api/v4/user" 2>/dev/null
}

bootstrap() {
  say "preparing the admin token"
  if admin_token_works; then
    echo "already valid"
    return 0
  fi
  echo "running local/bootstrap.rb in GitLab (about a minute)"
  # -e NAME without a value copies it from this environment: not visible in ps.
  GITLAB_ADMIN_TOKEN="$(setting GITLAB_ADMIN_TOKEN '')" \
    compose exec -T -e GITLAB_ADMIN_TOKEN gitlab gitlab-rails runner /opt/mr-agents/bootstrap.rb
  admin_token_works || die "the admin token does not work after bootstrap."
}

tofu() {
  local command="$1"
  shift
  compose run --rm -T infra "$command" -state=/state/terraform.tfstate "$@"
}

infra_image() {
  docker image inspect mr-agents-infra:local >/dev/null 2>&1 ||
    echo "building the OpenTofu image once (this step downloads the GitLab provider)"
  compose build --quiet infra
}

# Runner, token, CI/CD variables, labels and branch protection, as code.
configure_gitlab() {
  say "configuring GitLab with OpenTofu (infra/gitlab)"
  infra_image
  # Errors go to stderr, so only the resource list is shortened. Full view: make infra-plan
  tofu apply -input=false -auto-approve -no-color |
    sed -n -e '/: \(Creation\|Modifications\|Destruction\) complete/p' -e '/^No changes/p' -e '/^Apply complete/p'
  (umask 077 && tofu output -raw runner_config >.run/runner/config.toml)
}

start_runner() {
  say "starting the GitLab Runner"
  compose up -d --no-build --remove-orphans runner
  local waited=0
  until compose exec -T runner gitlab-runner verify >/dev/null 2>&1; do
    [ "$waited" -lt 60 ] || die "the runner cannot reach GitLab. See: make logs"
    sleep 2
    waited=$((waited + 2))
  done
  echo "it is connected and waits for jobs"
}

infra_plan() {
  need_docker
  [ -n "$(compose ps -q gitlab)" ] || die "GitLab is not running: make demo"
  run_dirs
  infra_image
  tofu plan -input=false
}

infra_check() {
  need_docker
  infra_image
  docker run --rm --network none mr-agents-infra:local validate
  docker run --rm --network none mr-agents-infra:local fmt -check -diff
}

demo() {
  local started=$SECONDS
  prerequisites
  create_env
  run_dirs
  ensure_llm
  say "building the image of the agents and starting GitLab"
  compose build --quiet gateway
  compose up -d --no-build gitlab gateway
  wait_for_gitlab
  bootstrap
  say "creating the demo project"
  compose run --rm -T seed
  configure_gitlab
  start_runner
  say "opening the merge requests"
  compose run --rm -T seed python /app/local/seed.py merge-requests
  say "GitLab is ready: watch the pipelines run"
  login_help
  open_browser "$(mr_list_url)"
  say "waiting for the pipelines (the local model takes a while per merge request)"
  local result=0
  compose run --rm -T seed python /app/local/seed.py results 1800 || result=$?
  say "where to look"
  login_help
  cat <<TEXT

  1. Open "search customers": both agents found something. The comment of "AI agents" has one
     row per agent: what it looked at, what came out and what you should do.
  2. Click the pipeline of that merge request. It has three jobs: doc-drift, code-review and
     ai-report. The definition is .gitlab-ci.yml in the project.
  3. Click doc-drift. The log shows the changed files, every question to the model (folded)
     and every answer. The button Retry runs the agent again.
  4. The Changes tab has the question of code-review at the line itself. Resolve it there, or
     fix the code and it resolves itself.
  5. Try it yourself:
     edit  http://localhost:$(port)/$(setting GITLAB_PROJECT platform/demo-cluster)/-/edit/main/deploy/api/values.yaml
     Change requestSeconds, commit to a new branch and create the merge request. Its pipeline
     starts at once.

  This table:       make status
  Runner log:       make logs
  Open GitLab:      make open
  Stop, keep data:  make down   (the model server: local/llm.sh stop)

  Finished in $((SECONDS - started))s
TEXT
  [ "$result" -eq 0 ] || die "some pipelines did not finish. Open them in GitLab, or see: make logs"
}

# Runs inside a container: which addresses can it open?
PROBE='
import socket, sys, urllib.request
bad = 0
def opens(host, port):
    try:
        socket.create_connection((host, port), timeout=4).close()
        return True
    except OSError:
        return False
for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53), ("gitlab.com", 443), ("pypi.org", 443),
                   ("host.docker.internal", 8000)):
    ok = not opens(host, port)
    bad += not ok
    print("  %-4s blocked: %s:%s" % ("ok" if ok else "FAIL", host, port))
for url in sys.argv[1:]:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        status = opener.open(url, timeout=20).status
    except Exception as error:
        status = type(error).__name__
    bad += status != 200
    print("  %-4s reachable: %s (%s)" % ("ok" if status == 200 else "FAIL", url, status))
sys.exit(1 if bad else 0)
'

offline_check() {
  need_docker
  local gitlab_port failed=0
  gitlab_port="$(port)"
  say "from inside a container on the network of the jobs"
  docker run --rm --network mr-agents_internal mr-agents:local python -c "$PROBE" \
    "http://gitlab:$gitlab_port/users/sign_in" "http://gateway:8000/v1/models" || failed=1
  say "from inside the gitlab container"
  compose exec -T gitlab /opt/gitlab/embedded/bin/python3 -c "$PROBE" \
    "http://localhost:$gitlab_port/users/sign_in" "http://gateway:8000/v1/models" || failed=1
  say "control: the gateway is on the outside network"
  compose exec -T gateway python -c '
import socket
try:
    socket.create_connection(("1.1.1.1", 443), timeout=4).close()
    print("  it can reach the internet, so the blocks above are meaningful")
except OSError:
    print("  it cannot either (is this machine offline?): the blocks above prove little")
'
  [ "$failed" -eq 0 ] || die "offline check failed."
  say "offline check passed"
}

run_tests() {
  if command -v python3.12 >/dev/null; then
    PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 python3.12 -m unittest discover -s tests
  else
    need_docker
    docker run --rm --network none -v "$ROOT":/work:ro -w /work \
      -e PYTHONPATH=src -e PYTHONDONTWRITEBYTECODE=1 python:3.12-slim \
      python -m unittest discover -s tests
  fi
}

# The evaluation needs the model but not GitLab. Reports go to .run/eval.
run_eval() {
  need_docker
  create_env
  run_dirs
  case " $* " in
    *" --baseline-only "*) ;;
    *) ensure_llm ;;
  esac
  compose build --quiet gateway
  compose up -d --no-build gateway
  compose run --rm -T --no-deps eval mr-agents eval "$@"
}

status() {
  need_docker
  compose ps
  local/llm.sh status || true
  if [ -n "$(compose ps -q gitlab)" ]; then
    compose run --rm -T --no-deps seed python /app/local/seed.py results || true
  fi
}

show_password() {
  [ -f .env ] || die "there is no .env yet: run make demo"
  setting GITLAB_ROOT_PASSWORD ''
  echo
}

open_gitlab() {
  login_help
  open_url "$(mr_list_url)" || die "could not open a browser: use the address above."
}

down() {
  need_docker
  compose --profile tools down --remove-orphans
  echo "data is kept. A vLLM server started by this project keeps running: local/llm.sh stop"
}

clean() {
  need_docker
  local/llm.sh stop
  compose --profile tools down --remove-orphans --volumes
  docker image rm mr-agents:local mr-agents-infra:local >/dev/null 2>&1 || true
  rm -rf .run
  echo "removed this project's containers, volumes, image and .run (.env is kept)"
}

# In a function with an exit, so bash reads the whole file before it starts: editing this
# file during a long "make demo" can then not break the run.
main() {
  local target="${1:-}"
  [ $# -eq 0 ] || shift
  case "$target" in
    demo) demo ;;
    test) run_tests ;;
    eval) run_eval "$@" ;;
    status) status ;;
    open) open_gitlab ;;
    password) show_password ;;
    logs) need_docker; compose logs -f --tail 100 runner ;;
    offline-check) offline_check ;;
    infra-plan) infra_plan ;;
    infra-check) infra_check ;;
    down) down ;;
    clean) clean ;;
    *) die "usage: local/demo.sh demo|open|password|test|eval|status|logs|offline-check|infra-plan|infra-check|down|clean" ;;
  esac
}

main "$@"
exit
