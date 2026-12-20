#!/usr/bin/env bash
# Run a vibeOS script against NVIDIA's cloud model instead of the local server.
# Needs ~/.config/vibeos/nvidia.env containing:  NVIDIA_API_KEY=nvapi-...
# Usage: scripts/cloud.sh .venv/bin/python tools_demo.py "question"
set -euo pipefail
source "$HOME/.config/vibeos/nvidia.env"
export VIBEOS_LLM_URL="https://integrate.api.nvidia.com/v1/chat/completions"
export VIBEOS_LLM_KEY="$NVIDIA_API_KEY"
export VIBEOS_LLM_MODEL="${VIBEOS_LLM_MODEL:-nvidia/nemotron-3.5-super-vl-120b-a12b}"
exec "$@"
