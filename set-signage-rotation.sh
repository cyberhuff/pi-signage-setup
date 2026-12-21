#!/usr/bin/env bash
set -euo pipefail
[[ $EUID -ne 0 ]] || { echo 'Run as your normal kiosk user, without sudo.'; exit 1; }
runtime="$HOME/.local/share/signage/app/signage.py"
[[ -f "$runtime" ]] || { echo 'Run the updated setup-signage.sh and reboot first.'; exit 1; }
exec python3 "$runtime" set-rotation
