#!/usr/bin/env bash
# Collect a local report. Review before sharing: component logs may contain webpage details.
set -euo pipefail
[[ $EUID -ne 0 ]] || { echo 'Run as the normal kiosk user, without sudo.'; exit 1; }
sudo -v
umask 077
report=$(mktemp "$HOME/signage-diagnostics-$(date +%Y%m%d-%H%M%S)-XXXXXX.txt")
{
  date --iso-8601=seconds
  hostname
  uptime
  echo '--- Saved rotation ---'
  cat "$HOME/.config/signage/rotation" 2>/dev/null || true
  echo '--- Service state ---'
  systemctl --user show signage.service -p ActiveState -p SubState -p MainPID -p NRestarts || true
  echo '--- Software versions ---'
  dpkg-query -W chromium kanshi labwc wlr-randr 2>/dev/null || true
  echo '--- Boot history ---'
  sudo journalctl --list-boots --no-pager || true
  echo '--- Application logs (including retained rotations) ---'
  for name in events display browser cursor; do
    for suffix in .3 .2 .1 ''; do
      file="$HOME/.local/share/signage/logs/$name.log$suffix"
      if [[ -f "$file" ]]; then echo "--- $name.log$suffix (last 150 lines) ---"; tail -n 150 "$file"; fi
    done
  done
  echo '--- Desktop compositor/session stderr ---'
  for file in "$HOME/.xsession-errors.old" "$HOME/.xsession-errors"; do
    if [[ -f "$file" ]]; then echo "--- ${file##*/} (last 200 lines) ---"; tail -n 200 "$file"; fi
  done
  echo '--- Signage service journal (last 200 entries) ---' 
  journalctl --user -u signage.service -n 200 --no-pager || true
  echo '--- Setup journal (last 100 entries) ---'
  sudo journalctl -t signage-setup -n 100 --no-pager || true
  echo '--- Kernel history (last 300 entries, including previous boots) ---'
  sudo journalctl _TRANSPORT=kernel -n 300 --no-pager || true
  echo '--- Display/login manager history (last 100 entries) ---'
  sudo journalctl -u lightdm.service -n 100 --no-pager || true
} > "$report" 2>&1
printf 'Diagnostic report saved to: %s\nReview it before sharing; logs can contain private webpage details.\n' "$report"
