#!/usr/bin/env bash
# Start the local model server for vibeOS.
# Usage: scripts/start-llm.sh          (reasoning off: fast)
#        REASONING=on scripts/start-llm.sh
set -euo pipefail
exec "$HOME/llama.cpp/build/bin/llama-server" \
  -hf nvidia/NVIDIA-Nemotron-3-Nano-4B-GGUF:Q4_K_M \
  -c 4096 --jinja --host 127.0.0.1 --port 8080 \
  --reasoning "${REASONING:-off}"
