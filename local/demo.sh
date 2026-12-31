#!/usr/bin/env bash
# Everything behind the Makefile targets. usage: local/demo.sh <target>
set -euo pipefail
. "$(dirname "$0")/common.sh"

# Containers write to .run/ as you, so the files stay yours.
DDA_UID="$(id -u)"
DDA_GID="$(id -g)"
export DDA_UID DDA_GID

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
random_hex() { od -An -tx1 -N"$1" /dev/urandom | tr -d ' \n'; }

need_docker() {
  command -v docker >/dev/null || die "docker is not installed (install Docker Desktop)."
  docker info >/dev/null 2>&1 || die "the Docker daemon is not running (start Docker Desktop)."
  docker compose version >/dev/null 2>&1 || die "Docker Compose v2 is missing."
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
  mkdir -p .run/secrets .run/data
  chmod 700 .run/secrets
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
    compose exec -T -e GITLAB_ADMIN_TOKEN gitlab gitlab-rails runner /opt/dda/bootstrap.rb
  admin_token_works || die "the admin token does not work after bootstrap."
}

demo() {
  local started=$SECONDS
  prerequisites
  create_env
  run_dirs
  ensure_llm
  say "building the agent image and starting GitLab"
  compose build --quiet gateway
  compose up -d --no-build gitlab gateway
  wait_for_gitlab
  bootstrap
  say "creating the demo project and merge requests"
  compose run --rm -T seed
  say "starting the agent"
  compose up -d --no-build --force-recreate agent
  say "waiting for the agent (the local model takes a while per merge request)"
  local result=0
  compose run --rm -T seed python /app/local/seed.py results 1800 || result=$?
  cat <<TEXT

GitLab:  http://localhost:$(port)/$(setting GITLAB_PROJECT platform/demo-cluster)/-/merge_requests
Log in:  user root, password = GITLAB_ROOT_PASSWORD in .env
Next:    make logs | make status | make offline-check | make down
Total:   $((SECONDS - started))s
TEXT
  [ "$result" -eq 0 ] || die "some merge requests were not handled. See: make logs"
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
  say "from inside the agent container"
  compose exec -T agent python -c "$PROBE" \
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
  mkdir -p .run/eval
  case " $* " in
    *" --baseline-only "*) ;;
    *) ensure_llm ;;
  esac
  compose build --quiet gateway
  compose up -d --no-build gateway
  compose run --rm -T --no-deps -v "$ROOT/.run/eval:/app/.run/eval" agent \
    python -m doc_drift_agent eval "$@"
}

status() {
  need_docker
  compose ps
  local/llm.sh status || true
  if [ -f .run/data/demo.json ] && [ -n "$(compose ps -q gitlab)" ]; then
    compose run --rm -T --no-deps seed python /app/local/seed.py results || true
  fi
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
  docker image rm doc-drift-agent:local >/dev/null 2>&1 || true
  rm -rf .run
  echo "removed this project's containers, volumes, image and .run (.env is kept)"
}

target="${1:-}"
[ $# -eq 0 ] || shift
case "$target" in
  demo) demo ;;
  test) run_tests ;;
  eval) run_eval "$@" ;;
  status) status ;;
  logs) need_docker; compose logs -f --tail 100 agent ;;
  offline-check) offline_check ;;
  down) down ;;
  clean) clean ;;
  *) die "usage: local/demo.sh demo|test|eval|status|logs|offline-check|down|clean" ;;
esac
