import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

SOURCE = Path(__file__).resolve().parents[1] / 'lib/signage.py'
spec = importlib.util.spec_from_file_location('signage', SOURCE)
signage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(signage)


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        self.patches = [patch.object(signage, key, self.home / rel) for key, rel in {
            'HOME': '.', 'CONFIG': '.config/signage', 'DATA': '.local/share/signage',
            'BIN': '.local/bin', 'LOGS': '.local/share/signage/logs',
            'APP': '.local/share/signage/app/signage.py'}.items()]
        for p in self.patches: p.start()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.close_logs)
        for p in reversed(self.patches): self.addCleanup(p.stop)

    def close_logs(self):
        import logging
        for name in ('events', 'browser', 'display', 'cursor'):
            log = logging.getLogger('signage.' + name)
            for handler in list(log.handlers): handler.close(); log.removeHandler(handler)

    def test_url_validation(self):
        self.assertEqual(signage.validate_url('https://example.invalid/sign?a=1&b=2'),
                         'https://example.invalid/sign?a=1&b=2')
        for value in ('file:///etc/passwd', 'https://bad host/', 'https://host:bad/', 'https://host/\nx'):
            with self.assertRaises(ValueError): signage.validate_url(value)

    def test_migrate_both_legacy_delays_and_default_kanshi(self):
        old = '''panel &
/usr/bin/kanshi &
(sleep 5; "$HOME/.local/bin/signage-rotate") &
(sleep 30; "$HOME/.local/bin/signage-rotate") &
"$HOME/.local/bin/signage-kiosk" &
swayidle -w timeout 3 'wtype F12' &
'''
        result = signage.migrate_autostart(old)
        self.assertIn('panel &', result)
        self.assertNotIn('/usr/bin/kanshi', result)
        self.assertNotIn('signage-rotate', result)
        self.assertNotIn('swayidle', result)
        self.assertEqual(signage.migrate_autostart(result), result)
        self.assertEqual(result.count('.local/bin/signage-session'), 1)

    def test_preserve_existing_url_rotation_xml_and_backup(self):
        signage.CONFIG.mkdir(parents=True)
        (signage.CONFIG / 'url').write_text('https://example.invalid/screen\n')
        (signage.CONFIG / 'rotation').write_text('270\n')
        folder = self.home / '.config/labwc'; folder.mkdir(parents=True)
        (folder / 'autostart').write_text('panel &\n/usr/bin/kanshi &\n(sleep 30; "$HOME/.local/bin/signage-rotate") &\n')
        (folder / 'rc.xml').write_text('<labwc_config xmlns="urn:test"><keyboard><keybind key="A-a"><action name="Execute"/></keybind></keyboard></labwc_config>')
        (folder / 'shutdown').write_text('echo custom-shutdown\n')
        with patch('builtins.input', side_effect=AssertionError('Migration must not prompt')), contextlib.redirect_stdout(io.StringIO()):
            signage.configure()
            self.close_logs()
            signage.configure()
        self.assertEqual((signage.CONFIG / 'rotation').read_text(), '270\n')
        self.assertEqual((signage.CONFIG / 'url').read_text(), 'https://example.invalid/screen\n')
        self.assertIn('output * enable transform 270', (self.home / '.config/kanshi/config').read_text())
        startup = (folder / 'autostart').read_text()
        self.assertEqual(startup.count('signage-session'), 1)
        self.assertIn('panel &', startup)
        self.assertNotIn('sleep 30', startup)
        self.assertEqual((folder / 'shutdown').read_text().count('systemctl --user stop signage.service'), 1)
        root = ET.parse(folder / 'rc.xml').getroot()
        self.assertIsNotNone(root.find("{urn:test}keyboard/{urn:test}keybind[@key='A-a']"))
        self.assertEqual(len(root.findall("{urn:test}keyboard/{urn:test}keybind[@key='W-A-F12']")), 1)
        backups = list(signage.CONFIG.glob('backup-*'))
        self.assertTrue(any((b / '.config/labwc/autostart').exists() for b in backups))
        self.assertEqual((signage.CONFIG / 'url').stat().st_mode & 0o777, 0o600)
        self.assertIn('KillMode=control-group', (self.home / '.config/systemd/user/signage.service').read_text())

    def test_fresh_install_prompts_url_and_rotation(self):
        with patch('builtins.input', side_effect=['https://example.invalid/display', '90']), contextlib.redirect_stdout(io.StringIO()):
            signage.configure()
        self.assertEqual((signage.CONFIG / 'rotation').read_text(), '90\n')
        self.assertIn('transform 90', (self.home / '.config/kanshi/config').read_text())

    def test_legacy_fixed_rotation_recovery(self):
        signage.BIN.mkdir(parents=True)
        (signage.BIN / 'signage-rotate').write_text('command = ["wlr-randr", "--output", output["name"], "--transform", "270"]\n')
        self.assertEqual(signage.saved_angle(), '270')

    def test_url_change_private_backup_and_service_signal(self):
        signage.CONFIG.mkdir(parents=True)
        (signage.CONFIG / 'url').write_text('https://example.invalid/old\n')
        with patch('builtins.input', return_value='https://example.invalid/new'), patch.object(signage, 'signal_service', return_value=True) as notify, contextlib.redirect_stdout(io.StringIO()):
            signage.set_url()
        notify.assert_called_once_with('SIGUSR1')
        self.assertEqual((signage.CONFIG / 'url.previous').read_text(), 'https://example.invalid/old\n')
        self.assertEqual((signage.CONFIG / 'url.previous').stat().st_mode & 0o777, 0o600)
        self.assertNotIn('example.invalid', (signage.LOGS / 'events.log').read_text())

    def test_rotation_uses_same_profile_and_reload(self):
        signage.CONFIG.mkdir(parents=True)
        (signage.CONFIG / 'rotation').write_text('90\n')
        with patch('builtins.input', return_value='270'), patch.object(signage, 'signal_service', return_value=True) as notify, contextlib.redirect_stdout(io.StringIO()):
            signage.set_rotation()
        notify.assert_called_once_with('SIGUSR2')
        self.assertEqual((signage.CONFIG / 'rotation.previous').read_text(), '90\n')
        self.assertIn('transform 270', (self.home / '.config/kanshi/config').read_text())

    def test_bounded_logs(self):
        log = signage.logger('small-test', size=1024, backups=2)
        for _ in range(100): log.info('x' * 100)
        paths = list(signage.LOGS.glob('small-test.log*'))
        self.assertLessEqual(len(paths), 3)
        self.assertLess(sum(p.stat().st_size for p in paths), 4000)
        for handler in list(log.handlers): handler.close(); log.removeHandler(handler)


class RuntimeTests(unittest.TestCase):
    @unittest.skipIf(os.geteuid() == 0, 'Runtime is intentionally refused for root')
    def test_supervision_rotation_repair_url_reload_and_shutdown(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            config = home / '.config/signage'; config.mkdir(parents=True)
            (config / 'url').write_text('https://example.invalid/first\n')
            (config / 'rotation').write_text('270\n')
            kanshi = home / '.config/kanshi'; kanshi.mkdir(parents=True)
            (kanshi / 'config').write_text('profile signage {\n output * enable transform 270\n}\n')
            state = home / 'state.json'
            state.write_text(json.dumps([{'name':'HDMI-A-1', 'enabled':True, 'transform':'270', 'modes':[]}]))
            commands = home / 'commands'; commands.mkdir()
            code = '''#!/usr/bin/env python3
import json, os, re, signal, sys, time
from pathlib import Path
home = Path.home()
name = Path(sys.argv[0]).name
if name == 'wlr-randr':
    print((home / 'state.json').read_text()); sys.exit(0)
if name == 'kanshi':
    def apply(*_):
        text = (home / '.config/kanshi/config').read_text()
        transform = re.search(r'transform (\\w+)', text).group(1)
        path = home / 'state.json'
        state = json.loads(path.read_text()); state[0]['transform'] = transform
        path.write_text(json.dumps(state))
        print('mock profile applied', flush=True)
    signal.signal(signal.SIGHUP, apply); apply()
if name == 'chromium':
    with (home / 'browser-launches').open('a') as stream: stream.write(sys.argv[-1] + '\\n')
print('mock ' + name + ' ready', flush=True)
while True: time.sleep(1)
'''
            for name in ('chromium', 'kanshi', 'wlr-randr', 'swayidle', 'udevadm'):
                path = commands / name; path.write_text(code); path.chmod(0o755)
            env = dict(os.environ, HOME=str(home), PATH=str(commands) + ':' + os.environ['PATH'],
                       WAYLAND_DISPLAY='signage-test-socket')
            process = subprocess.Popen([sys.executable, str(SOURCE), 'run'], env=env,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            def wait_for(predicate, timeout=25):
                end = time.monotonic() + timeout
                while time.monotonic() < end:
                    if predicate(): return
                    if process.poll() is not None: self.fail('Runtime exited unexpectedly')
                    time.sleep(.1)
                self.fail('Timed out waiting for runtime condition')
            def read(path):
                try: return path.read_text()
                except OSError: return ''
            try:
                events = home / '.local/share/signage/logs/events.log'
                wait_for(lambda: 'Display state changed' in read(events))
                wait_for(lambda: 'first' in read(home / 'browser-launches'))
                # Simulate another tool overwriting both the live transform and Kanshi profile.
                # The saved signage angle must remain authoritative.
                (kanshi / 'config').write_text('profile signage {\n output * enable transform normal\n}\n')
                outputs = json.loads(state.read_text()); outputs[0]['transform'] = 'normal'
                state.write_text(json.dumps(outputs))
                wait_for(lambda: 'Rotation mismatch' in read(events))
                wait_for(lambda: json.loads(state.read_text())[0]['transform'] == '270')
                # A normal URL change must restart only the browser, not the service.
                (config / 'url').write_text('https://example.invalid/second\n')
                os.kill(process.pid, signal.SIGUSR1)
                wait_for(lambda: 'second' in read(home / 'browser-launches'))
                # Exercise rotation changes through a Kanshi reload.
                (kanshi / 'config').write_text('profile signage {\n output * enable transform 90\n}\n')
                (config / 'rotation').write_text('90\n')
                os.kill(process.pid, signal.SIGUSR2)
                wait_for(lambda: json.loads(state.read_text())[0]['transform'] == '90')
                self.assertEqual(process.poll(), None)
            finally:
                process.terminate()
                process.wait(timeout=20)
            self.assertEqual(process.returncode, 0)
            self.assertIn('Signage session stopping', events.read_text())


if __name__ == '__main__':
    unittest.main(verbosity=2)
