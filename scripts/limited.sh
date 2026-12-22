#!/usr/bin/env bash
# Run a command in its own memory-limited systemd scope, so one hog gets stopped
# instead of freezing the desktop (or being killed together with the IDE).
# Usage: scripts/limited.sh <name> <max-GB> <command...>
#   scripts/limited.sh myproj 4 npm run dev
# Hard limit only (kernel kills the group at max). NO soft limit (MemoryHigh): throttling creates memory
# pressure that systemd-oomd blames on the whole login session, and it then kills the IDE (seen 2026-12-21).
# No swap for the group by default (SWAPMAX=... to change).
set -euo pipefail
[ $# -ge 3 ] || { sed -n '2,7p' "$0"; exit 2; }
name=$1; max=$2; shift 2
[[ $max =~ ^[0-9]+$ ]] || { echo "max-GB must be a whole number" >&2; exit 2; }
exec systemd-run --user --scope --quiet --collect \
  --unit="vibeos-${name}-$$" \
  -p MemoryMax="${max}G" \
  -p MemorySwapMax="${SWAPMAX:-0}" \
  "$@"
