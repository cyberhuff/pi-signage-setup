#!/usr/bin/env python3
"""Local configuration and supervised runtime for a dedicated labwc signage account."""
import argparse
import ast
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import tempfile
import time
from datetime import datetime
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

HOME = Path.home()
CONFIG = HOME / '.config/signage'
DATA = HOME / '.local/share/signage'
BIN = HOME / '.local/bin'
LOGS = DATA / 'logs'
APP = DATA / 'app/signage.py'
VALID_ANGLES = ('0', '90', '180', '270')
STOP = threading.Event()
RELOAD_URL = threading.Event()
RELOAD_DISPLAY = threading.Event()


def logger(name, size=1024 * 1024, backups=3, console=False):
    LOGS.mkdir(parents=True, exist_ok=True, mode=0o700)
    LOGS.chmod(0o700)
    log = logging.getLogger('signage.' + name)
    log.setLevel(logging.INFO)
    log.propagate = False
    if not log.handlers:
        handler = RotatingFileHandler(LOGS / (name + '.log'), maxBytes=size,
                                      backupCount=backups, encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        log.addHandler(handler)
        if console:
            stream = logging.StreamHandler()
            stream.setFormatter(logging.Formatter('%(levelname)s %(message)s'))
            log.addHandler(stream)
    return log


def atomic_write(path, text, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.new')
    temporary.write_text(text)
    temporary.chmod(mode)
    temporary.replace(path)


def validate_url(value):
    value = value.strip()
    try:
        parsed = urlsplit(value)
        valid = parsed.scheme in ('http', 'https') and bool(parsed.hostname)
        _ = parsed.port
    except ValueError:
        valid = False
    if not valid or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError('Enter a complete http:// or https:// URL without spaces.')
    return value


def saved_angle():
    path = CONFIG / 'rotation'
    if path.exists():
        angle = path.read_text().strip()
        if angle not in VALID_ANGLES:
            raise ValueError('Saved rotation is invalid. Correct ~/.config/signage/rotation first.')
        return angle
    # Recover the original fixed-angle helper used before rotation had its own file.
    legacy = BIN / 'signage-rotate'
    if legacy.exists():
        try:
            tree = ast.parse(legacy.read_text())
            for node in ast.walk(tree):
                if isinstance(node, (ast.List, ast.Tuple)):
                    values = [x.value if isinstance(x, ast.Constant) else None for x in node.elts]
                    if '--transform' in values:
                        value = values[values.index('--transform') + 1]
                        if value == 'normal': return '0'
                        if value in VALID_ANGLES: return value
        except (SyntaxError, OSError, IndexError):
            pass
    return None


def prompt_angle(default):
    print('0 = landscape; 90 / 270 = the two portrait directions; 180 = inverted.')
    value = input('Rotation [' + default + ']: ').strip() or default
    if value not in VALID_ANGLES:
        raise ValueError('Choose 0, 90, 180, or 270.')
    return value


def write_profile(angle):
    if angle not in VALID_ANGLES:
        raise ValueError('Invalid rotation.')
    transform = 'normal' if angle == '0' else angle
    atomic_write(HOME / '.config/kanshi/config',
                 '# Managed by pi-signage-setup. Change with set-signage-rotation.sh.\n'
                 'profile signage {\n'
                 '    output * enable transform ' + transform + '\n}\n')


def migrate_autostart(text):
    text = re.sub(r'(?ms)^# BEGIN [A-Z]+ SIGNAGE\n.*?^# END [A-Z]+ SIGNAGE\n?', '', text)
    lines = []
    for line in text.splitlines():
        if line.lstrip().startswith('#'):
            if line.strip() != '# signage-cursor-hide': lines.append(line)
            continue
        if any(x in line for x in ('.local/bin/signage-kiosk', '.local/bin/signage-rotate',
                                   '.local/bin/signage-session')):
            continue
        if 'swayidle' in line and 'wtype' in line and 'F12' in line:
            continue
        # Remove ordinary distro Kanshi launches, including lwrespawn wrappers.
        try:
            words = shlex.split(line, comments=True)
        except ValueError:
            words = []
        commands = [word for word in words if word not in ('&', '>/dev/null', '2>&1')]
        if commands and Path(commands[0]).name == 'lwrespawn': commands = commands[1:]
        if commands and Path(commands[0]).name == 'kanshi':
            if any(token in words for token in (';', '&&', '||')):
                raise ValueError('Split the combined Kanshi command in labwc/autostart before setup.')
            continue
        lines.append(line)
    return '\n'.join(lines).rstrip() + '\n\n# BEGIN PI SIGNAGE\n"$HOME/.local/bin/signage-session"\n# END PI SIGNAGE\n'


def configure():
    CONFIG.mkdir(parents=True, exist_ok=True, mode=0o700)
    url_path = CONFIG / 'url'
    url = validate_url(url_path.read_text()) if url_path.exists() else validate_url(input('Initial signage URL (https://...): '))
    angle = saved_angle()
    if angle is None: angle = prompt_angle('0')
    folder = HOME / '.config/labwc'
    autostart = folder / 'autostart'
    source = autostart if autostart.exists() else Path('/etc/xdg/labwc/autostart')
    text = source.read_text() if source.exists() else ''
    migrated = migrate_autostart(text)
    rc = folder / 'rc.xml'
    source_rc = rc if rc.exists() else Path('/etc/xdg/labwc/rc.xml')
    tree = ET.parse(source_rc) if source_rc.exists() else ET.ElementTree(ET.Element('labwc_config'))
    root = tree.getroot()
    namespace = root.tag.split('}')[0][1:] if root.tag.startswith('{') else ''
    if namespace: ET.register_namespace('', namespace)
    def tag(name): return '{' + namespace + '}' + name if namespace else name
    keyboard = root.find(tag('keyboard'))
    if keyboard is None: keyboard = ET.SubElement(root, tag('keyboard'))
    for bind in list(keyboard):
        if bind.tag == tag('keybind') and bind.get('key') == 'W-A-F12': keyboard.remove(bind)
    bind = ET.SubElement(keyboard, tag('keybind'), {'key': 'W-A-F12'})
    ET.SubElement(bind, tag('action'), {'name': 'HideCursor'})
    backup = Path(tempfile.mkdtemp(prefix='backup-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '-', dir=CONFIG))
    items = ['.config/labwc/autostart', '.config/labwc/rc.xml', '.config/labwc/shutdown',
             '.config/signage/url', '.config/signage/rotation', '.config/kanshi/config',
             '.local/bin/signage-kiosk', '.local/bin/signage-rotate', '.local/bin/signage-session',
             '.config/systemd/user/signage.service', '.local/share/signage/app/signage.py']
    for item in items:
        path = HOME / item
        if path.is_file():
            target = backup / item
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
    atomic_write(url_path, url + '\n')
    atomic_write(CONFIG / 'rotation', angle + '\n')
    write_profile(angle)
    atomic_write(autostart, migrated, 0o700)
    folder.mkdir(parents=True, exist_ok=True)
    ET.indent(tree, space='  ')
    tree.write(rc, encoding='UTF-8', xml_declaration=True)
    shutdown = folder / 'shutdown'
    shutdown_text = shutdown.read_text() if shutdown.exists() else ''
    shutdown_text = re.sub(r'(?ms)^# BEGIN PI SIGNAGE\n.*?^# END PI SIGNAGE\n?', '', shutdown_text)
    atomic_write(shutdown, shutdown_text.rstrip() + '\n# BEGIN PI SIGNAGE\nsystemctl --user stop signage.service\n# END PI SIGNAGE\n', 0o700)
    # Suppress any conventional XDG-autostart Kanshi entry for this dedicated user.
    for directory in (Path('/etc/xdg/autostart'), HOME / '.config/autostart'):
        for entry in directory.glob('*.desktop'):
            if re.search(r'(?m)^Exec=(?:/usr/bin/)?kanshi(?:\s|$)', entry.read_text(errors='replace')):
                destination = HOME / '.config/autostart' / entry.name
                if destination.exists():
                    saved = backup / '.config/autostart' / entry.name
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(destination, saved)
                atomic_write(destination, '[Desktop Entry]\nType=Application\nName=Kanshi (managed by signage)\nHidden=true\n')
    APP.parent.mkdir(parents=True, exist_ok=True)
    if Path(__file__).resolve() != APP.resolve(): shutil.copy2(__file__, APP)
    BIN.mkdir(parents=True, exist_ok=True)
    session = '''#!/usr/bin/env bash
set -euo pipefail
# Import the actual desktop socket, rather than assuming wayland-0 over SSH.
systemctl --user import-environment WAYLAND_DISPLAY XDG_RUNTIME_DIR
for name in DISPLAY XDG_SESSION_TYPE; do
  if [[ -v "$name" ]]; then systemctl --user import-environment "$name"; fi
done
systemctl --user restart signage.service
'''
    atomic_write(BIN / 'signage-session', session, 0o700)
    # Keep earlier helper paths usable; signage-rotate remains a Python program.
    atomic_write(BIN / 'signage-kiosk', '#!/usr/bin/env bash\nexec "$HOME/.local/bin/signage-session"\n', 0o700)
    atomic_write(BIN / 'signage-rotate',
                 '#!/usr/bin/env python3\nimport os, sys\n'
                 'os.execv(sys.executable, [sys.executable, os.path.expanduser("~/.local/share/signage/app/signage.py"), "apply-rotation"])\n', 0o700)
    unit = '''[Unit]
Description=Signage browser, display configuration and event logging
PartOf=graphical-session.target
StartLimitIntervalSec=60
StartLimitBurst=6

[Service]
Type=simple
ExecStart=/usr/bin/python3 %h/.local/share/signage/app/signage.py run
Restart=on-failure
RestartSec=10
KillMode=control-group
TimeoutStopSec=15
UMask=0077
StandardOutput=journal
StandardError=journal
SyslogIdentifier=signage
'''
    atomic_write(HOME / '.config/systemd/user/signage.service', unit)
    log = logger('events', console=True)
    log.info('Setup configured; saved rotation=%s; backup=%s; reboot required for migration', angle, backup)
    print('Configuration backup:', backup)
    print('Rotation preserved/set to:', angle)


def signal_service(sig):
    result = subprocess.run(['systemctl', '--user', 'kill', '--kill-whom=main',
                             '--signal=' + sig, 'signage.service'], capture_output=True, text=True)
    return result.returncode == 0


def set_rotation():
    previous = saved_angle() or '0'
    angle = prompt_angle(previous)
    path = CONFIG / 'rotation'
    if path.exists(): shutil.copy2(path, CONFIG / 'rotation.previous')
    atomic_write(path, angle + '\n')
    write_profile(angle)
    logger('events', console=True).info('Rotation setting changed: %s -> %s', previous, angle)
    apply_rotation()


def apply_rotation():
    write_profile(saved_angle() or '0')
    if signal_service('SIGUSR2'):
        print('Saved; Kanshi reload requested. Display verification runs within 15 seconds.')
    else:
        print('Saved. Reboot to activate the managed display session.')


def set_url():
    value = validate_url(input('New signage URL (https://...): '))
    path = CONFIG / 'url'
    if path.exists():
        atomic_write(CONFIG / 'url.previous', path.read_text())
    atomic_write(path, value + '\n')
    logger('events', console=True).info('Signage URL updated (value omitted from event log)')
    if signal_service('SIGUSR1'):
        print('URL saved; kiosk browser restart requested.')
    else:
        print('URL saved. Reboot to start the updated kiosk session.')


def read_outputs():
    result = subprocess.run(['wlr-randr', '--json'], capture_output=True, text=True, timeout=5, check=True)
    outputs = json.loads(result.stdout)
    state = []
    for output in outputs:
        mode = output.get('current_mode')
        if mode is None:
            mode = next((m for m in output.get('modes', []) if m.get('current')), None)
        state.append({key: output.get(key) for key in ('name', 'description', 'enabled', 'transform', 'scale')})
        state[-1]['mode'] = mode
    return sorted(state, key=lambda x: x['name'])


class Child:
    def __init__(self, name, command, log, events, restart_delay=5):
        self.name, self.command, self.log, self.events = name, command, log, events
        self.process = None
        self.next_start = 0
        self.restart_delay = restart_delay

    def drain(self, pipe):
        # Bound line size and message rate even if a faulty component floods stderr.
        started, count, dropped = time.monotonic(), 0, 0
        try:
            while True:
                raw = pipe.readline(8192)
                if not raw: break
                if time.monotonic() - started >= 10:
                    if dropped: self.log.warning('Suppressed %s excess output lines in 10s', dropped)
                    started, count, dropped = time.monotonic(), 0, 0
                count += 1
                if count <= 100: self.log.info('%s', raw.decode('utf-8', errors='replace').rstrip())
                else: dropped += 1
            if dropped: self.log.warning('Suppressed %s excess output lines', dropped)
        finally:
            pipe.close()

    def tick(self):
        if self.process is not None and self.process.poll() is not None:
            self.events.warning('%s exited: status=%s; retry in %ss', self.name,
                                self.process.returncode, self.restart_delay)
            self.process = None
            self.next_start = time.monotonic() + self.restart_delay
        if self.process is None and time.monotonic() >= self.next_start:
            try:
                # Never log the browser command: it contains the local URL.
                self.process = subprocess.Popen(self.command(), stdout=subprocess.PIPE,
                                                stderr=subprocess.STDOUT, start_new_session=True)
                threading.Thread(target=self.drain, args=(self.process.stdout,), daemon=True).start()
                self.events.info('%s started pid=%s', self.name, self.process.pid)
            except (OSError, ValueError) as exc:
                self.events.error('%s failed to start (%s)', self.name, type(exc).__name__)
                self.next_start = time.monotonic() + self.restart_delay

    def stop(self):
        if self.process is not None:
            try: os.killpg(self.process.pid, signal.SIGTERM)
            except ProcessLookupError: pass
            try: self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try: os.killpg(self.process.pid, signal.SIGKILL)
                except ProcessLookupError: pass
                self.process.wait(timeout=3)
            self.process = None
        self.next_start = 0

    def hup(self):
        if self.process is not None and self.process.poll() is None:
            self.process.send_signal(signal.SIGHUP)


def stop_existing_kanshi(events):
    # Only replace Kanshi belonging to this user and this same Wayland session.
    for path in Path('/proc').iterdir():
        if not path.name.isdigit(): continue
        try:
            if path.stat().st_uid != os.getuid(): continue
            if (path / 'comm').read_text().strip() != 'kanshi': continue
            env = (path / 'environ').read_bytes().split(b'\0')
            expected = ('WAYLAND_DISPLAY=' + os.environ['WAYLAND_DISPLAY']).encode()
            if expected in env:
                os.kill(int(path.name), signal.SIGTERM)
                events.info('Stopped prior Kanshi instance pid=%s in this desktop session', path.name)
        except (OSError, KeyError): pass


def run():
    if not os.environ.get('WAYLAND_DISPLAY'):
        raise ValueError('Start the kiosk from labwc using signage-session, then reboot if needed.')
    events = logger('events', console=True)
    try: boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    except OSError: boot = 'unknown'
    events.info('Signage session starting: boot_id=%s wayland=%s', boot, os.environ['WAYLAND_DISPLAY'])
    for sig in (signal.SIGTERM, signal.SIGINT): signal.signal(sig, lambda *_: STOP.set())
    signal.signal(signal.SIGUSR1, lambda *_: RELOAD_URL.set())
    signal.signal(signal.SIGUSR2, lambda *_: RELOAD_DISPLAY.set())
    stop_existing_kanshi(events)
    def browser_command():
        value = validate_url((CONFIG / 'url').read_text())
        return ['chromium', '--ozone-platform=wayland', '--password-store=basic',
                '--user-data-dir=' + str(DATA / 'chromium'), '--kiosk', '--no-first-run',
                '--no-default-browser-check', '--noerrdialogs', value]
    browser = Child('browser', browser_command, logger('browser', 2 * 1024 * 1024, 2), events)
    kanshi = Child('kanshi', lambda: ['kanshi', '-c', str(HOME / '.config/kanshi/config')],
                   logger('display'), events)
    cursor = Child('cursor', lambda: ['swayidle', '-w', 'timeout', '3',
                   'wtype -M logo -M alt -P F12 -p F12 -m alt -m logo'], logger('cursor', 256 * 1024, 1), events)
    children = [kanshi, browser, cursor]
    if shutil.which('udevadm'):
        children.append(Child('drm-events', lambda: ['udevadm', 'monitor', '--kernel', '--subsystem-match=drm'],
                              logger('display'), events, restart_delay=30))
    previous, previous_error = None, None
    next_check, heartbeat, last_repair = 0, 0, -60
    try:
        while not STOP.is_set():
            if RELOAD_URL.is_set():
                RELOAD_URL.clear()
                events.info('Browser restart requested for URL change')
                browser.stop()
            if RELOAD_DISPLAY.is_set():
                RELOAD_DISPLAY.clear()
                events.info('Kanshi reload requested for rotation change')
                kanshi.hup()
                next_check = 0
            for child in children: child.tick()
            now = time.monotonic()
            if now >= next_check:
                next_check = now + 15
                try:
                    outputs = read_outputs()
                    if outputs != previous:
                        events.info('Display state changed: %s', json.dumps(outputs, sort_keys=True))
                        previous = outputs
                    if previous_error:
                        events.info('Display monitoring recovered')
                        previous_error = None
                    desired = saved_angle() or '0'
                    desired = 'normal' if desired == '0' else desired
                    wrong = [x['name'] for x in outputs if x.get('enabled') and x.get('transform') != desired]
                    if wrong and now - last_repair >= 60:
                        events.warning('Rotation mismatch: outputs=%s desired=%s; restoring managed profile and reloading Kanshi', wrong, desired)
                        write_profile(saved_angle() or '0')
                        kanshi.hup()
                        last_repair = now
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    error = type(exc).__name__
                    if error != previous_error:
                        events.warning('Display query failed (%s); retrying every 15s', error)
                        previous_error = error
            if now >= heartbeat:
                heartbeat = now + 900
                health = {}
                for key, path in [('uptime', '/proc/uptime'), ('cpu_millicelsius', '/sys/class/thermal/thermal_zone0/temp')]:
                    try: health[key] = Path(path).read_text().strip().split()[0]
                    except OSError: pass
                if shutil.which('vcgencmd'):
                    try:
                        result = subprocess.run(['vcgencmd', 'get_throttled'], capture_output=True, text=True, timeout=3)
                        if result.returncode == 0: health['throttled'] = result.stdout.strip()
                    except (OSError, subprocess.SubprocessError): pass
                events.info('Health heartbeat: %s', json.dumps(health, sort_keys=True))
            STOP.wait(1)
    finally:
        events.info('Signage session stopping')
        for child in reversed(children): child.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['configure', 'run', 'set-url', 'set-rotation', 'apply-rotation'])
    args = parser.parse_args()
    if os.geteuid() == 0: parser.error('Run as the normal kiosk user, without sudo.')
    os.umask(0o077)
    try:
        {'configure': configure, 'run': run, 'set-url': set_url,
         'set-rotation': set_rotation, 'apply-rotation': apply_rotation}[args.command]()
    except (ValueError, OSError, ET.ParseError, EOFError) as exc:
        print('Error:', exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
