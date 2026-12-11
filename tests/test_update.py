"""New versions (ai_usage/update.py): update.json from a local server, the download checked by
size and SHA-256, the AppImage put in place, the environment a relaunched copy gets, and the
Backend's check → notice → install flow. Installing for real (Windows, macOS, .deb, a mounted
AppImage) is tested on build machines: .github/workflows/guncelleme-denemesi.yml."""

import functools
import hashlib
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_usage import update

ROOT = Path(__file__).resolve().parents[1]


class Feed:
    """A folder served on 127.0.0.1 with update.json for `version` and one package file."""

    def __init__(self, version='9.9.9', body=b'new app' * 1000, sha=None):
        self.dir = tempfile.TemporaryDirectory()
        self.name = f'AI-Usage-{version}-linux-x86_64.AppImage'
        (Path(self.dir.name) / self.name).write_bytes(body)
        info = {'version': version, 'files': {'appimage': {
            'name': self.name, 'size': len(body), 'sha256': sha or hashlib.sha256(body).hexdigest()}}}
        (Path(self.dir.name) / 'update.json').write_text(json.dumps(info))
        handler = functools.partial(Quiet, directory=self.dir.name)
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}/update.json'

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.dir.cleanup()


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class Versions(unittest.TestCase):
    def test_numbers_not_text(self):
        self.assertTrue(update.newer('1.10.0', '1.9.9'))
        self.assertTrue(update.newer('1.4.1', '1.4.0'))
        self.assertFalse(update.newer('1.4.0', '1.4.0'))
        self.assertFalse(update.newer('1.3.9', '1.4.0'))

    def test_a_file_name_must_be_a_plain_name(self):
        info = {'files': {'appimage': {'name': '../../etc/passwd', 'size': 1, 'sha256': 'x'}}}
        self.assertIsNone(update.entry(info, 'appimage'))
        info['files']['appimage']['name'] = 'AI-Usage-2.0.0-linux-x86_64.AppImage'
        self.assertEqual(update.entry(info, 'appimage')['name'], 'AI-Usage-2.0.0-linux-x86_64.AppImage')
        self.assertIsNone(update.entry(info, 'manual'))
        self.assertIsNone(update.entry(info, 'deb'))      # not in this release

    def test_from_source_it_only_tells(self):
        self.assertEqual(update.kind(), 'source')


class CheckAndDownload(unittest.TestCase):
    def test_check_and_download(self):
        feed = Feed()
        self.addCleanup(feed.close)
        with patch.dict(os.environ, {'AI_USAGE_UPDATE_FEED': feed.url}), tempfile.TemporaryDirectory() as out:
            info = update.check()
            self.assertEqual(info['version'], '9.9.9')
            seen = []
            path = update.download(update.entry(info, 'appimage'), out, lambda done, size: seen.append((done, size)))
            self.assertEqual(path.read_bytes(), b'new app' * 1000)
            self.assertEqual(seen[-1], (7000, 7000))
            self.assertEqual(sorted(os.listdir(out)), [feed.name])

    def test_a_file_that_does_not_match_is_thrown_away(self):
        feed = Feed(sha='0' * 64)
        self.addCleanup(feed.close)
        with patch.dict(os.environ, {'AI_USAGE_UPDATE_FEED': feed.url}), tempfile.TemporaryDirectory() as out:
            info = update.check()
            with self.assertRaises(update.UpdateError) as caught:
                update.download(update.entry(info, 'appimage'), out)
            self.assertEqual(caught.exception.code, 'checksum')
            self.assertEqual(os.listdir(out), [])

    def test_no_feed_and_no_network(self):
        feed = Feed()
        missing = feed.url.replace('update.json', 'nothing.json')
        self.addCleanup(feed.close)
        with patch.dict(os.environ, {'AI_USAGE_UPDATE_FEED': missing}):
            with self.assertRaises(update.UpdateError) as caught:
                update.check()
            self.assertEqual(caught.exception.code, 'missing')
        with patch.dict(os.environ, {'AI_USAGE_UPDATE_FEED': 'http://127.0.0.1:9/update.json'}):
            with self.assertRaises(update.UpdateError) as caught:
                update.check(timeout=3)
            self.assertEqual(caught.exception.code, 'net')


class UpdateJson(unittest.TestCase):
    def test_lists_only_the_packages_that_are_there(self):
        with tempfile.TemporaryDirectory() as out:
            for name in ('AI-Usage-1.4.1-win-x64.exe', 'AI-Usage-1.4.1-linux-amd64.deb', 'AI-Usage-1.4.0-linux-amd64.deb',
                         'AI-Usage-1.4.1-mac-arm64.dmg', 'notes.txt'):
                (Path(out) / name).write_bytes(name.encode())
            subprocess.run([sys.executable, str(ROOT / 'packaging/update_json.py'), out, '1.4.1'], check=True,
                           capture_output=True)
            info = json.loads((Path(out) / 'update.json').read_text())
            self.assertEqual(info['version'], '1.4.1')
            self.assertEqual(sorted(info['files']), ['deb', 'mac-arm64', 'windows'])
            self.assertEqual(info['files']['deb']['name'], 'AI-Usage-1.4.1-linux-amd64.deb')
            self.assertEqual(info['files']['windows']['sha256'], hashlib.sha256(b'AI-Usage-1.4.1-win-x64.exe').hexdigest())


@unittest.skipUnless(sys.platform.startswith('linux'), 'AppImage and sh: Linux')
class AppImage(unittest.TestCase):
    def place(self, old_name):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(folder, ignore_errors=True))
        old = folder / old_name
        old.write_bytes(b'old')
        new = folder / '.download'
        new.write_bytes(b'new')
        started = []
        with patch.dict(os.environ, {'APPIMAGE': str(old)}), patch.object(update, 'relaunch_posix', started.append):
            update.install_appimage(new, {'name': 'AI-Usage-1.4.1-linux-x86_64.AppImage'})
        return folder, started

    def test_a_versioned_name_follows_the_version(self):
        folder, started = self.place('AI-Usage-1.4.0-linux-x86_64.AppImage')
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ['AI-Usage-1.4.1-linux-x86_64.AppImage'])
        new = folder / 'AI-Usage-1.4.1-linux-x86_64.AppImage'
        self.assertEqual(new.read_bytes(), b'new')
        self.assertTrue(os.access(new, os.X_OK))
        self.assertEqual(started, [[new, '--tray']])

    def test_a_plain_name_is_kept(self):
        folder, started = self.place('AI-Usage.AppImage')
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ['AI-Usage.AppImage'])
        self.assertEqual((folder / 'AI-Usage.AppImage').read_bytes(), b'new')
        self.assertEqual(started, [[folder / 'AI-Usage.AppImage', '--tray']])

    def test_the_new_copy_starts_after_the_old_process_ends(self):
        with tempfile.TemporaryDirectory() as out:
            marker = Path(out) / 'started'
            old = subprocess.Popen(['sleep', '1.5'])
            begun = time.time()
            update._detached_posix(update.WAIT + 'exec "$@"', [old.pid, 'sh', '-c', f'date +%s.%N > "{marker}"'])
            old.wait()
            for _ in range(50):
                if marker.exists() and marker.read_text().strip():
                    break
                time.sleep(0.1)
            self.assertGreaterEqual(float(marker.read_text()), begun + 1.4)


class Environment(unittest.TestCase):
    def test_what_a_started_program_gets(self):
        base = {'LD_LIBRARY_PATH': '/opt/ai-usage/_internal', 'LD_LIBRARY_PATH_ORIG': '/usr/local/lib',
                '_PYI_APPLICATION_HOME_DIR': '/opt/ai-usage/_internal', 'APPIMAGE': '/home/a/AI.AppImage',
                'QT_QPA_PLATFORM': 'xcb;wayland', 'HOME': '/home/a'}
        with patch.dict(os.environ, base, clear=True), patch.dict(update.START_ENV, {'QT_QPA_PLATFORM': None}):
            env = update.clean_env()
            self.assertEqual(env['LD_LIBRARY_PATH'], '/usr/local/lib')
            self.assertNotIn('LD_LIBRARY_PATH_ORIG', env)
            self.assertNotIn('_PYI_APPLICATION_HOME_DIR', env)
            self.assertNotIn('QT_QPA_PLATFORM', env)            # the session had none
            self.assertEqual(env['APPIMAGE'], '/home/a/AI.AppImage')
            again = update.clean_env(relaunch=True)
            self.assertEqual(again['PYINSTALLER_RESET_ENVIRONMENT'], '1')
            self.assertNotIn('APPIMAGE', again)
            self.assertEqual(again['HOME'], '/home/a')
        with patch.dict(os.environ, {'LD_LIBRARY_PATH': '/opt/ai-usage/_internal'}, clear=True):
            self.assertNotIn('LD_LIBRARY_PATH', update.clean_env())


class EveryFrontEnd(unittest.TestCase):
    """The views call backend.X(); three front ends must answer: the Backend itself, the window
    client (RemoteBackend, over D-Bus) and the Plasma widget's shim (Backend.qml, over D-Bus)."""

    def test_every_call_the_views_make_reaches_the_service(self):
        import re
        from ai_usage import bus
        from ai_usage.backend import Backend
        from ai_usage.remote import RemoteBackend
        used = set()
        for qml in (ROOT / 'ai_usage/qml').glob('*.qml'):
            used |= set(re.findall(r'\bbackend\.([a-zA-Z]+)\(', qml.read_text(encoding='utf-8')))
        shim = set(re.findall(r'function ([a-zA-Z]+)\(', (ROOT / 'plasmoid/contents/ui/Backend.qml').read_text(encoding='utf-8')))
        for name in sorted(used):
            self.assertTrue(hasattr(Backend, name), name)
            self.assertTrue(hasattr(RemoteBackend, name), f'window client: {name}')
            self.assertIn(name, shim, f'Plasma widget: {name}')
        for name in ('checkUpdate', 'installUpdate'):
            self.assertIn(name, used)
            self.assertIn(name, bus.CALLS)

    def test_the_bus_runs_the_update_calls(self):
        from ai_usage import bus
        calls = []
        fake = type('B', (), {'checkUpdate': lambda self: calls.append('check'),
                              'installUpdate': lambda self: calls.append('install')})()
        self.assertEqual(bus.dispatch(fake, 'checkUpdate', '[]'), 'ok')
        self.assertEqual(bus.dispatch(fake, 'installUpdate', '[]'), 'ok')
        self.assertEqual(calls, ['check', 'install'])


class BackendFlow(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])

    def spin(self, until, seconds=10):
        end = time.time() + seconds
        while time.time() < end and not until():
            self.app.processEvents()
            time.sleep(0.02)

    def test_check_tell_once_and_install(self):
        from ai_usage import backend as module
        from ai_usage.demo import DemoService
        feed = Feed(version='9.9.9')
        self.addCleanup(feed.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.dict(os.environ, {'AI_USAGE_UPDATE_FEED': feed.url}):
            b = module.Backend(DemoService(Path(tmp.name)), demo=False)
            b.timer.stop()
            b.update_first.stop()
            self.addCleanup(b.update_timer.stop)
            told = []
            b.on_notify = lambda title, text, critical: told.append(text)
            b.update_state['kind'] = 'appimage'
            b.check_update(manual=True)
            self.spin(lambda: b.update_state['status'] not in ('idle', 'checking'))
            state = json.loads(b.state_text())['settings']['update']
            self.assertEqual((state['status'], state['version'], state['installable']), ('available', '9.9.9', True))
            self.assertEqual(len(told), 1)
            self.assertIn('9.9.9', told[0])
            self.assertEqual(b.cfg['update_announced'], '9.9.9')
            b.check_update(manual=True)          # the same version again: no second notice
            self.spin(lambda: b.update_state['status'] == 'available' and b.update_state.get('checkedAt'))
            time.sleep(0.2)
            self.app.processEvents()
            self.assertEqual(len(told), 1)

            folder = Path(tmp.name) / 'apps'
            folder.mkdir()
            image = folder / 'AI-Usage-1.4.0-linux-x86_64.AppImage'
            image.write_bytes(b'old')
            started, quits = [], []
            fake_app = type('App', (), {'quit': lambda self: quits.append(1)})()
            with patch.dict(os.environ, {'APPIMAGE': str(image)}), \
                    patch.object(update, 'relaunch_posix', started.append), \
                    patch.object(module.QCoreApplication, 'instance', lambda: fake_app):
                b.installUpdate()
                self.spin(lambda: quits)
            self.assertEqual(quits, [1])
            self.assertEqual(sorted(p.name for p in folder.iterdir()), [feed.name])
            self.assertEqual((folder / feed.name).read_bytes(), b'new app' * 1000)
            self.assertEqual(started, [[folder / feed.name, '--tray']])

    def test_a_refused_install_says_why_and_keeps_running(self):
        from ai_usage import backend as module
        from ai_usage.demo import DemoService
        feed = Feed(version='9.9.9')
        self.addCleanup(feed.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.dict(os.environ, {'AI_USAGE_UPDATE_FEED': feed.url}):
            b = module.Backend(DemoService(Path(tmp.name)), demo=False)
            b.timer.stop()
            b.update_first.stop()
            self.addCleanup(b.update_timer.stop)
            b.update_state['kind'] = 'appimage'
            b.check_update(manual=True)
            self.spin(lambda: b.update_state['status'] == 'available')

            def refuse(*args):
                raise update.UpdateError('auth', 'pkexec exited with code 126')
            with patch.dict(os.environ, {'APPIMAGE': str(Path(tmp.name) / 'AI.AppImage')}), \
                    patch.object(update, 'install', refuse):
                b.installUpdate()
                self.spin(lambda: b.update_state['status'] == 'error')
            self.assertEqual((b.update_state['error'], b.update_state['detail']), ('auth', 'pkexec exited with code 126'))

    def test_a_source_install_opens_the_download_page(self):
        from ai_usage import backend as module
        from ai_usage.demo import DemoService
        feed = Feed(version='9.9.9')
        self.addCleanup(feed.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.dict(os.environ, {'AI_USAGE_UPDATE_FEED': feed.url}):
            b = module.Backend(DemoService(Path(tmp.name)), demo=False)
            b.timer.stop()
            b.update_first.stop()
            self.addCleanup(b.update_timer.stop)
            b.service_mode = True                 # the Plasma widget's service, on a source install
            opened = []
            b.on_open_url = opened.append
            b.check_update(manual=True)
            self.spin(lambda: b.update_state['status'] == 'available')
            self.assertEqual((b.update_state['kind'], b.update_state['installable']), ('source', False))
            with patch.object(update, 'download', side_effect=AssertionError):
                b.installUpdate()
            self.assertEqual(opened, [update.PAGE])

    def test_sample_data_never_checks(self):
        from ai_usage.backend import Backend
        from ai_usage.demo import DemoService
        with tempfile.TemporaryDirectory() as tmp, patch.object(update, 'check', side_effect=AssertionError):
            b = Backend(DemoService(Path(tmp)), demo=True)
            b.timer.stop()
            b.check_update(manual=True)
            self.assertEqual(b.update_state['status'], 'idle')


if __name__ == '__main__':
    unittest.main()
