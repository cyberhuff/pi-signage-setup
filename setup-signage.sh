#!/usr/bin/env bash
# Raspberry Pi OS Desktop 64-bit, labwc/Wayland. Run as the kiosk user.
set -euo pipefail
[[ $EUID -ne 0 ]] || { echo 'Run as your normal kiosk user, without sudo.'; exit 1; }
command -v raspi-config >/dev/null || { echo 'Raspberry Pi OS Desktop with raspi-config is required.'; exit 1; }
command -v labwc >/dev/null || { echo 'Install Raspberry Pi OS Desktop (labwc) first.'; exit 1; }
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
[[ -f "$script_dir/lib/signage.py" ]] || { echo 'Run from a complete clone of pi-signage-setup.'; exit 1; }
trap 'result=$?; if (( result != 0 )); then logger -t signage-setup "Setup failed: status=$result line=$LINENO; rerun setup after correcting the error"; fi' EXIT
sudo -v
logger -t signage-setup 'Starting signage installation/update'
sudo apt-get update
sudo apt-get install -y chromium kanshi wlr-randr wtype swayidle python3 util-linux lightdm
# Persistent boot/kernel/display-session history, with bounded disk usage.
sudo install -d -m 755 /etc/systemd/journald.conf.d
if sudo test -f /etc/systemd/journald.conf.d/70-signage.conf; then
  sudo cp -p /etc/systemd/journald.conf.d/70-signage.conf /etc/systemd/journald.conf.d/70-signage.conf.previous
fi
sudo tee /etc/systemd/journald.conf.d/70-signage.conf >/dev/null <<'JOURNAL'
[Journal]
Storage=persistent
SystemMaxUse=128M
SystemMaxFileSize=8M
RuntimeMaxUse=16M
MaxRetentionSec=14day
Compress=yes
SyncIntervalSec=5min
JOURNAL
sudo systemctl restart systemd-journald
sudo journalctl --flush
# Back up user files before raspi-config modifies blanking/autostart entries.
backup="$HOME/.config/signage/pre-setup-$(date +%Y%m%d-%H%M%S)-$$"
mkdir -p "$backup"
chmod 700 "$backup"
for item in .config/labwc/autostart .config/labwc/rc.xml; do
  if [[ -f "$HOME/$item" ]]; then
    mkdir -p "$backup/$(dirname "$item")"
    cp -p "$HOME/$item" "$backup/$item"
  fi
done
sudo raspi-config nonint do_boot_behaviour B4
sudo raspi-config nonint do_blanking 1
sudo systemctl enable lightdm
python3 "$script_dir/lib/signage.py" configure
# This service is started by labwc after its Wayland environment exists, not at SSH login.
systemctl --user daemon-reload
# Replace a separately enabled, conventional user Kanshi service if one exists.
if systemctl --user cat kanshi.service >/dev/null 2>&1; then
  systemctl --user disable --now kanshi.service
fi
logger -t signage-setup 'Installation/update complete; reboot required to migrate the desktop session'
echo
echo 'Setup complete. URL and existing rotation were preserved; new installs were prompted.'
echo 'Kanshi and bounded logging will start with the desktop after reboot.'
echo 'Logs: ~/.local/share/signage/logs/ (about 15 MiB maximum for new application logs)'
echo 'System journal: 128 MiB target; up to 14 days, subject to available space.'
echo 'Reboot is required to replace the old running browser/rotation setup cleanly.'
read -r -p 'Reboot now? [y/N] ' answer || answer=n
if [[ "$answer" =~ ^[Yy]$ ]]; then sudo reboot; fi
