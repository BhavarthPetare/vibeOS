#!/usr/bin/env bash
# Start the local model server for vibeOS, in its own memory-limited scope (6 GB hard cap),
# so systemd-oomd / the kernel can stop it alone instead of killing the IDE with it.
# Usage: scripts/start-llm.sh          (reasoning off: fast)
#        REASONING=on scripts/start-llm.sh
#        Under systemd (deploy/vibeos-llm.service) the unit already sets MemoryMax, so no extra scope.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
wrap=("$here/limited.sh" llm "${LLM_MAX_GB:-6}")
[ "${VIBEOS_NO_SCOPE:-0}" = 1 ] && wrap=()   # set by deploy/vibeos-llm.service (unit has its own MemoryMax)
exec "${wrap[@]}" \
  "$HOME/llama.cpp/build/bin/llama-server" \
  -hf nvidia/NVIDIA-Nemotron-3-Nano-4B-GGUF:Q4_K_M \
  -c 4096 --jinja --host 127.0.0.1 --port 8080 \
  --reasoning "${REASONING:-off}"
