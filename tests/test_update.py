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
        with patch.dict(os.environ, {'AI_USAGE_UPDATE_FEED': 'http://127.0.0.1:9/update.json'}), \
                patch.object(update, 'RETRY', (0, 0)):
            with self.assertRaises(update.UpdateError) as caught:
                update.check(timeout=3)
            self.assertEqual(caught.exception.code, 'net')

    def test_a_name_lookup_that_fails_for_a_moment_is_tried_again(self):
        """1.4.3 gave up on the first failed lookup ([Errno -5], a DNS blip) of a check the user asked for."""
        import socket
        import urllib.error
        feed = Feed()
        self.addCleanup(feed.close)
        real, calls = update.opener, []

        class Down:
            def open(self, *args, **kwargs):
                raise urllib.error.URLError(socket.gaierror(-5, 'No address associated with hostname'))

        def flaky(*args, **kwargs):
            calls.append(1)
            return Down() if len(calls) < 3 else real(*args, **kwargs)
        with patch.dict(os.environ, {'AI_USAGE_UPDATE_FEED': feed.url}), patch.object(update, 'RETRY', (0, 0)), \
                patch.object(update, 'opener', flaky):
            self.assertEqual(update.check()['version'], '9.9.9')
            self.assertEqual(len(calls), 3)
            calls.clear()
            with patch.object(update, 'opener', lambda *args, **kwargs: (calls.append(1), Down())[1]), \
                    self.assertRaises(update.UpdateError) as caught:
                update.check()
            self.assertEqual((caught.exception.code, len(calls)), ('net', 3))     # three tries, then it says so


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


class SourceInstall(unittest.TestCase):
    """A source install (install.sh): found by its venv, the release's source archive unpacked
    safely, and the helper that runs install.sh --update once the app has ended."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def archive(self, name, files, extra=None):
        import io
        import tarfile
        path = self.root / name
        with tarfile.open(path, 'w:gz') as tar:
            for member, body in files.items():
                data = body.encode()
                info = tarfile.TarInfo(member)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            for info in extra or []:
                tar.addfile(info)
        return path

    def test_only_an_install_sh_venv_counts(self):
        venv = self.root / 'share/ai-usage-app/venv'
        with patch.object(sys, 'prefix', str(venv)):
            self.assertEqual(update.script_install(), venv.parent)
            self.assertEqual(update.asset('source'), 'source')
        with patch.object(sys, 'prefix', str(self.root / 'checkout/.venv')):
            self.assertIsNone(update.script_install())
            self.assertIsNone(update.asset('source'))   # a checkout: only the release page
        with patch.object(update.autostart, 'frozen', lambda: True), patch.object(sys, 'prefix', str(venv)):
            self.assertIsNone(update.script_install())

    def test_the_archive_is_unpacked_inside_its_folder(self):
        import tarfile
        link = tarfile.TarInfo('ai-usage-9.9.9/link')
        link.type, link.linkname = tarfile.SYMTYPE, '/etc/passwd'
        good = self.archive('good.tar.gz', {'ai-usage-9.9.9/install.sh': 'echo hi', 'ai-usage-9.9.9/ai_usage/__init__.py': ''}, [link])
        src = update.extract_source(good, self.root / 'out')
        self.assertEqual(src, self.root / 'out/ai-usage-9.9.9')
        self.assertTrue((src / 'install.sh').is_file())
        self.assertFalse((src / 'link').exists() or (src / 'link').is_symlink())   # not a plain file: left out
        bad = self.archive('bad.tar.gz', {'ai-usage-9.9.9/install.sh': '', '../evil': 'x'})
        with self.assertRaises(update.UpdateError):
            update.extract_source(bad, self.root / 'out2')
        self.assertFalse((self.root / 'evil').exists())
        empty = self.archive('empty.tar.gz', {'ai-usage-9.9.9/README.md': ''})
        with self.assertRaises(update.UpdateError):
            update.extract_source(empty, self.root / 'out3')

    def test_the_helper_gets_no_venv_path_on_its_command_line(self):
        venv = self.root / 'share/ai-usage-app/venv'
        work = self.root / 'ai-usage-update-x'
        work.mkdir()
        archive = self.archive('ai-usage-update-x/AI-Usage-9.9.9-source.tar.gz',
                               {'ai-usage-9.9.9/install.sh': '', 'ai-usage-9.9.9/ai_usage/__init__.py': ''})
        calls = []
        with patch.object(sys, 'prefix', str(venv)), patch.object(update.autostart, 'enabled', lambda: False), \
                patch.object(update, '_detached_posix', lambda *a: calls.append(a)), \
                patch.object(update, 'log_file', lambda: self.root / 'data/update.log'), \
                patch.object(update, 'result_file', lambda: self.root / 'data/update-result'):
            update.install(update.kind(), archive, {'name': archive.name})
        script, args, env = calls[0]
        self.assertEqual(args, [os.getpid(), '--update', '--no-autostart'])   # the login item stays off
        self.assertNotIn(str(venv), script + ' '.join(map(str, args)))
        self.assertEqual(env['AIU_SRC'], str(work / 'src/ai-usage-9.9.9'))
        self.assertEqual((env['AIU_WORK'], env['AIU_VERSION']), (str(work), '9.9.9'))
        if sys.platform != 'darwin':
            self.assertEqual(env['XDG_DATA_HOME'], str(venv.parent.parent))

    def run_helper(self, install_sh):
        """SOURCE_HELPER for real, with a stand-in install.sh, after a process that has ended."""
        work = self.root / 'work'
        src = work / 'src/ai-usage-9.9.9'
        src.mkdir(parents=True)
        (src / 'install.sh').write_text(install_sh)
        gone = subprocess.Popen(['true'])
        gone.wait()
        env = {**os.environ, 'AIU_SRC': str(src), 'AIU_WORK': str(work), 'AIU_LOG': str(self.root / 'update.log'),
               'AIU_RESULT': str(self.root / 'update-result'), 'AIU_VERSION': '9.9.9'}
        subprocess.run(['/bin/sh', '-c', update.SOURCE_HELPER, 'sh', str(gone.pid), '--update'], env=env, timeout=60, check=True)
        return work

    @unittest.skipIf(os.name == 'nt', 'install.sh and its helper are for Linux and macOS')
    def test_the_helper_runs_install_sh_and_leaves_the_result(self):
        work = self.run_helper('echo "args: $*"; exit 0\n')
        self.assertEqual((self.root / 'update-result').read_text().split(), ['ok', '9.9.9'])
        self.assertIn('args: --update', (self.root / 'update.log').read_text())
        self.assertFalse(work.exists())
        with patch.object(update, 'result_file', lambda: self.root / 'update-result'):
            self.assertEqual(update.take_result(), ('ok', '9.9.9'))
            self.assertIsNone(update.take_result())     # once

    @unittest.skipIf(os.name == 'nt', 'install.sh and its helper are for Linux and macOS')
    def test_a_failed_install_sh_is_reported(self):
        self.run_helper('echo "pip failed" >&2; exit 1\n')
        self.assertEqual((self.root / 'update-result').read_text().split(), ['failed', '9.9.9', '1'])
        self.assertIn('pip failed', (self.root / 'update.log').read_text())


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

    def test_a_check_that_cannot_reach_github_says_so_and_looks_again(self):
        from ai_usage import backend as module
        from ai_usage.demo import DemoService
        feed = Feed(version=module.__version__)
        self.addCleanup(feed.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.dict(os.environ, {'AI_USAGE_UPDATE_FEED': feed.url}):
            b = module.Backend(DemoService(Path(tmp.name)), demo=False)
            b.timer.stop()
            b.update_first.stop()
            self.addCleanup(b.update_timer.stop)
            self.addCleanup(b.update_retry.stop)
            b.update_state['kind'] = 'source'
            b.check_update(manual=True)
            self.spin(lambda: b.update_state['status'] == 'none')
            self.assertIs(b.update_state['newer'], False)
        with patch.dict(os.environ, {'AI_USAGE_UPDATE_FEED': 'http://127.0.0.1:9/update.json'}), \
                patch.object(update, 'RETRY', (0, 0)):
            b.check_update(manual=True)
            self.spin(lambda: b.update_state['status'] == 'error')
        self.assertEqual(b.update_state['error'], 'offline')
        self.assertIs(b.update_state['newer'], False)              # no button for the version that runs
        self.assertTrue(b.update_retry.isActive())
        with patch.dict(os.environ, {'AI_USAGE_UPDATE_FEED': feed.url}):
            b.update_retry.stop()
            b.update_retry.timeout.emit()                          # the quiet look a minute later
            self.spin(lambda: b.update_state['status'] == 'none')
        self.assertEqual(b.update_state['status'], 'none')

    def test_a_failed_source_update_is_reported_once(self):
        from ai_usage import backend as module
        from ai_usage.demo import DemoService
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        b = module.Backend(DemoService(Path(tmp.name)), demo=False)
        b.timer.stop()
        b.update_first.stop()
        told = []
        b.on_notify = lambda title, text, critical: told.append(text)
        with patch.object(update, 'take_result', lambda: ('failed', '9.9.9', '1')):
            b.report_update()
        self.assertEqual((b.update_state['status'], b.update_state['error']), ('error', 'rolledback'))
        self.assertEqual(b._update_failed, '9.9.9')
        self.assertIn('9.9.9', told[0])
        with patch.object(update, 'take_result', lambda: ('ok', module.__version__)):
            b.report_update()
        self.assertIn(module.__version__, told[1])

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
