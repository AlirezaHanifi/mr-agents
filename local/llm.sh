#!/usr/bin/env bash
# Start, stop or check a local vLLM server. Only ever stops the process it started.
# usage: local/llm.sh start|stop|status
set -euo pipefail
. "$(dirname "$0")/common.sh"

PID_FILE=.run/llm.pid
LOG_FILE=.run/llm.log
MODEL="$(setting LLM_MODEL mlx-community/Qwen3.5-4B-MLX-4bit)"

# True if the pid file names a live process that is still our vLLM server.
ours() {
  [ -f "$PID_FILE" ] || return 1
  local command
  command="$(ps -p "$(cat "$PID_FILE")" -o command= 2>/dev/null)" || return 1
  case "$command" in *vllm*serve*"$MODEL"*) return 0 ;; *) return 1 ;; esac
}

start() {
  if llm_models >/dev/null; then
    echo "LLM server already answers at $(llm_host_url)"
    return 0
  fi
  local upstream port
  upstream="$(setting LLM_UPSTREAM host.docker.internal:8000)"
  port="${upstream##*:}"
  [ "${upstream%:*}" = host.docker.internal ] ||
    die "no LLM server at $(llm_host_url). Start it, or fix LLM_UPSTREAM in .env."
  [ "$(uname -s)-$(uname -m)" = Darwin-arm64 ] ||
    die "this script only starts vLLM on Apple silicon. Run any OpenAI-compatible server and set LLM_UPSTREAM and LLM_MODEL in .env."
  command -v vllm >/dev/null ||
    die "vllm is not installed. Install vLLM, or set LLM_UPSTREAM and LLM_MODEL in .env."
  local cache="${HF_HOME:-$HOME/.cache/huggingface}/hub/models--${MODEL//\//--}"
  [ -d "$cache" ] ||
    echo "First run: $MODEL will be downloaded (about 3.1 GB for the default model)."

  mkdir -p .run
  if ! ours; then
    nohup vllm serve "$MODEL" --host 127.0.0.1 --port "$port" \
      --max-model-len 8192 --max-num-seqs 1 --gpu-memory-utilization 0.5 \
      --enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3 \
      >"$LOG_FILE" 2>&1 </dev/null &
    echo $! >"$PID_FILE"
  fi
  echo "starting vLLM (pid $(cat "$PID_FILE"), log $LOG_FILE)"
  local waited=0
  until llm_models >/dev/null; do
    if ! ours; then
      tail -n 20 "$LOG_FILE" >&2
      die "vLLM stopped while starting. See $LOG_FILE."
    fi
    sleep 5
    waited=$((waited + 5))
    if [ $((waited % 15)) -eq 0 ]; then
      printf '  %ss  %s\n' "$waited" "$(tail -n 1 "$LOG_FILE" | tr '\r' '\n' | tail -n 1 | cut -c1-110)"
    fi
    [ "$waited" -lt 1800 ] || die "vLLM is not ready after 30 minutes. See $LOG_FILE."
  done
  echo "LLM ready after ${waited}s"
}

stop() {
  if ours; then
    local pid
    pid="$(cat "$PID_FILE")"
    kill "$pid"
    echo "stopped vLLM (pid $pid)"
  else
    echo "no vLLM server started by this project"
  fi
  rm -f "$PID_FILE"
}

status() {
  if llm_models >/dev/null; then
    if ours; then
      echo "LLM: up at $(llm_host_url) (started by this project)"
    else
      echo "LLM: up at $(llm_host_url) (not started by this project)"
    fi
  else
    echo "LLM: not reachable at $(llm_host_url)"
    return 1
  fi
}

case "${1:-}" in
  start) start ;;
  stop) stop ;;
  status) status ;;
  *) die "usage: local/llm.sh start|stop|status" ;;
esac
