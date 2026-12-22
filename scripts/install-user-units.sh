#!/usr/bin/env bash
# Copy the vibeOS systemd USER units into ~/.config/systemd/user and reload systemd (no sudo).
# It does NOT start or enable anything. Afterwards, if you want them at every login:
#   systemctl --user enable --now vibeos-llm vibeosd
# Note: stop a model server you started by hand first (only one model at a time, port 8080).
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
dest="$HOME/.config/systemd/user"
mkdir -p "$dest"
cp -v "$here/deploy/vibeos-llm.service" "$here/deploy/vibeosd.service" "$dest/"
systemctl --user daemon-reload
echo "Installed. Start:  systemctl --user start vibeos-llm vibeosd   Logs: journalctl --user -u vibeosd -f"
