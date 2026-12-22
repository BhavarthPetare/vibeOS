#!/usr/bin/env bash
# Run a vibeOS script against NVIDIA's cloud model instead of the local server.
# Needs ~/.config/vibeos/nvidia.env containing:  NVIDIA_API_KEY=nvapi-...
# Usage: scripts/cloud.sh .venv/bin/python -m vibeos "question"
# WARNING: this sends the WHOLE conversation (including tool output) to the cloud with no
# consent gate or redaction. Prefer Phase 4 escalation: python -m vibeos --cloud on
set -euo pipefail
echo "[cloud.sh] WARNING: whole conversation goes to the cloud unredacted. Ctrl+C to stop." >&2
source "$HOME/.config/vibeos/nvidia.env"
export VIBEOS_LLM_URL="https://integrate.api.nvidia.com/v1/chat/completions"
export VIBEOS_LLM_KEY="$NVIDIA_API_KEY"
export VIBEOS_LLM_MODEL="${VIBEOS_LLM_MODEL:-nvidia/nemotron-3.5-super-vl-120b-a12b}"
exec "$@"
