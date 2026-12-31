# Shared by demo.sh and llm.sh. Works with macOS bash 3.2.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

say() { printf '\n==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

# setting KEY DEFAULT: the environment wins over .env, like in Compose.
setting() {
  local value
  eval "value=\${$1:-}"
  if [ -z "$value" ] && [ -f .env ]; then
    value="$(sed -n "s/^$1=//p" .env | tail -n 1)"
    value="${value%\"}"; value="${value#\"}"
  fi
  printf '%s' "${value:-$2}"
}

# The LLM address as seen from the host (containers call the host host.docker.internal).
llm_host_url() {
  local upstream
  upstream="$(setting LLM_UPSTREAM host.docker.internal:8000)"
  printf 'http://%s/v1' "${upstream/host.docker.internal/127.0.0.1}"
}

llm_models() {
  local key
  key="$(setting LLM_API_KEY '')"
  printf 'header = "Authorization: Bearer %s"\n' "$key" |
    curl -fsS --max-time 5 --noproxy '*' -K - "$(llm_host_url)/models" 2>/dev/null
}
