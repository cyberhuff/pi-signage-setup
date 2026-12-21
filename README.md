# Pi Signage Setup

Chromium web signage for Raspberry Pi OS Desktop 64-bit with labwc/Wayland (Pi 5 / Compute Module 5). Setup asks for your URL and, on a fresh install, the screen rotation. No deployment URL or organization-specific settings are included.

## New installation

SSH into the Pi as the normal desktop/kiosk user:

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/cyberhuff/pi-signage-setup.git
cd pi-signage-setup
bash setup-signage.sh
```

Enter a full HTTP/HTTPS URL and choose the orientation: `0` for landscape, `90` or `270` for the two portrait directions, or `180` for inverted. Values are absolute Wayland transforms; they are not additional turns from the current orientation. If portrait faces the wrong direction, use the other portrait value.

Setup enables desktop auto-login, disables screen blanking, suppresses the Chromium keyring prompt, and configures a supervised browser, Kanshi display management, cursor hiding, and bounded logging. Reboot when prompted. Do not run `sudo bash setup-signage.sh`; the script requests sudo internally. It requires Raspberry Pi OS Desktop with raspi-config, labwc, LightDM, Python 3, and a working systemd user session. It does not install the OS or convert Ubuntu Server into a desktop.

## Update an existing Pi

This command saves any tracked local script edits in Git's local stash, pulls the new version, and runs setup:

```bash
cd ~/pi-signage-setup &&
git -c user.name="Signage backup" -c user.email="signage@localhost" stash push -m "Before signage update" &&
git pull --ff-only &&
bash setup-signage.sh
```

Reboot when prompted. The saved URL and rotation are preserved. Setup also recognizes the original fixed-angle Python helper if a rotation file was never created. If neither contains a rotation, it asks rather than guessing.

The temporary Git identity is used only to create the local backup stash, so no Git account configuration is required on the Pi. Local changes (such as changing the old sleep timer) remain recoverable with `git stash list` / `git stash show -p`. Do not automatically pop that stash: it would reintroduce obsolete rotation code. Untracked files are left alone; Git stops safely if they block an update. If pulling reports a diverged branch or conflict, stop and review it rather than using a force reset.

Setup backs up desktop configuration, previous Kanshi settings, and installed helpers under `~/.config/signage/backup-*`; `pre-setup-*` backups preserve files before raspi-config changes blanking settings. The old 5-second or 30-second rotation launch, legacy kiosk launch, cursor-hiding launch, and conventional standalone Kanshi startup are migrated to one managed session. A separately enabled standard user `kanshi.service`, if present, is disabled. Other desktop startup commands are preserved. Reboot is required for a clean migration from an already running legacy browser.

## Display management

Kanshi uses `~/.config/kanshi/config`, generated from the saved angle in `~/.config/signage/rotation`. Its profile enables connected outputs with that rotation, including after a disconnect/reconnect. This setup is for a dedicated signage account: it replaces that account's previous Kanshi profiles after backing them up, and applies the same angle to connected screens. It is not intended for independent multi-monitor layouts.

A systemd user service supervises one Kanshi instance, Chromium, the cursor-hiding process, and a DRM-event listener. Labwc starts the service after importing the real Wayland socket environment. It is not enabled to start from an SSH session or before the graphical desktop exists. Standard duplicate Kanshi startup entries are removed/suppressed. Any prior Kanshi process owned by the same user on that Wayland socket is replaced when the managed session starts. Custom display managers or nonstandard respawn scripts should be removed/reviewed separately if they conflict.

Every 15 seconds, the runtime queries the current display state. It logs only changes or query failures. If an enabled output's rotation differs from the saved angle, it logs the mismatch, restores the managed profile from the saved angle, and reloads Kanshi, with at most one repair request per minute. It does not repeatedly force a mode when the configuration is correct. This also provides a fallback when a rotation is overwritten without an obvious disconnect event. Brief changes between checks may only appear in the DRM events; this does not identify which process changed a rotation.

## Change the URL or rotation

```bash
bash ~/pi-signage-setup/set-signage-url.sh
```

Asks for a new URL, saves it outside the checkout, and requests a browser restart without restarting the display manager. Previous URL is saved privately in `~/.config/signage/url.previous`. Chromium uses a dedicated persistent profile, so browser data is retained.

```bash
bash ~/pi-signage-setup/set-signage-rotation.sh
```

Asks for an angle (defaults to the existing saved value), updates the same Kanshi profile, and requests a reload. Actual display verification runs within 15 seconds. If the managed service is not running, the setting is saved for the next graphical session; reboot to start it. No delayed wlr-randr startup command is recreated.

Run both scripts as the same normal user that ran setup. The compatibility helper `~/.local/bin/signage-rotate` also requests a Kanshi reload; it no longer competes by setting a separate live transform.

## Logging and resource limits

Application logs are private local files in `~/.local/share/signage/logs/`:

| File | Records | Maximum retained size, including rotations |
| --- | --- | --- |
| `events.log` | Setup/config changes, process starts/exits, output identity/resolution/rotation changes, drift detection, query errors, shutdown, 15-minute health heartbeat | 4 MiB |
| `browser.log` | Browser stdout/stderr, including errors across restarts | 6 MiB |
| `display.log` | Kanshi stdout/stderr and kernel DRM connector events | 4 MiB |
| `cursor.log` | Cursor-hiding process stdout/stderr | 0.5 MiB |

Application logs total about 15 MiB, rotate automatically by size, and persist across boots. Browser and other component output is limited to 100 lines per 10 seconds per stream, with excess lines counted and reported. Lines are limited to 8 KiB. Steady display checks do not write logs. A health heartbeat records uptime, CPU temperature when available, and the Pi throttling/undervoltage bitmask if `vcgencmd` is available. No debug browser tracing, page-traffic capture, or continuous temperature polling is enabled. Existing legacy `~/.local/share/signage/browser.log` is left untouched, but is no longer written.

The installer also enables the **system-wide** persistent journal with a 128 MiB target, 8 MiB journal files, a 16 MiB runtime-memory target, and up to 14 days' retention, subject to available space and size limits. Those settings are in `/etc/systemd/journald.conf.d/70-signage.conf`. This retains boot, kernel/power, LightDM, service, and existing network logs across reboots. Systemd may temporarily exceed its target due to active journal files; this is not a strict partition quota. Journal writes normally sync every five minutes; abrupt power loss can still lose recent messages. Setup start/failure/completion is tagged `signage-setup` in the journal. Full apt output remains in the normal apt logs.

This adds a small Python supervisor, Kanshi and an idle DRM listener, plus one short display query every 15 seconds. Resource usage has not been benchmarked on target hardware. Chromium remains the main application workload. Logging covers managed processes and display changes, not every action inside a webpage; an HDMI interruption may be logged without conclusively identifying its electrical cause.

View recent events or follow live:

```bash
tail -n 100 ~/.local/share/signage/logs/events.log
tail -f ~/.local/share/signage/logs/events.log
```

Check service state and journal:

```bash
systemctl --user is-active signage.service
journalctl --user -u signage.service -n 100 --no-pager
sudo journalctl --list-boots
```

## Collect a diagnostic report

```bash
bash ~/pi-signage-setup/collect-signage-logs.sh
```

Enter the sudo password when prompted. The report is saved privately as `~/signage-diagnostics-*.txt`. It includes retained application-log excerpts, service state, software versions, boot history, recent kernel/LightDM/setup logs, and available desktop session stderr. It deliberately omits the URL configuration and full browser command line, but browser/session logs can still contain private webpage details. Review the report before sharing; never commit deployment logs, profiles, backups, credentials, or settings to this public repository.

## Verify after migration

After reboot, confirm that the correct webpage fills the display, orientation is correct, and the cursor disappears after three idle seconds. Check that `signage.service` is active and `events.log` records the expected transform. Then power-cycle only the TV (leaving the Pi powered), and check that the saved orientation returns. If it does not, collect the report before another reboot. A browser that exits is restarted; a browser that is alive but frozen or a webpage that does not recover from a network outage is not automatically detected by this change.

## Validation

Run `python3 -m unittest discover -s tests -v` and `bash -n` on the shell scripts. Tests cover migration/idempotency, saved settings, fresh-install prompts, URL validation, log limits, and a supervised runtime with simulated display reset, Kanshi reload, URL change, and shutdown. These are not physical HDMI/TV tests; verify the target hardware as described above.
