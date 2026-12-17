"""The anonymous usage count (ai_usage/usage_count.py): what one ping carries, when a copy may send
at all, and the Backend sending once a day and nothing with the switch off. The Worker that takes
the ping lives in the pofuduk-site repository (src/worker/index.js)."""

import http.server
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_usage import __version__, usage_count


class Sink:
    """A local server that records the bodies POSTed to it and answers `status`."""

    def __init__(self, status=204):
        self.bodies = []
        sink = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                sink.bodies.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(status)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}/api/ping'

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Ping(unittest.TestCase):
    def test_payload_is_exactly_the_five_fields(self):
        p = usage_count.payload('0e9a3c4f-1b2d-4e5f-8a6b-7c8d9e0f1a2b')
        self.assertEqual(sorted(p), ['app', 'arch', 'id', 'os', 'v'])
        self.assertEqual((p['app'], p['v']), ('ai-usage', __version__))
        self.assertIn(p['os'], ('linux', 'win32', 'darwin'))
        self.assertIn(p['arch'], ('x64', 'arm64', 'ia32', 'arm', 'other'))
        self.assertRegex(p['v'], r'^\d{1,3}\.\d{1,3}\.\d{1,4}$')   # what the Worker accepts

    def test_arch_names(self):
        for machine, arch in (('x86_64', 'x64'), ('AMD64', 'x64'), ('arm64', 'arm64'), ('aarch64', 'arm64'),
                              ('i686', 'ia32'), ('riscv64', 'other')):
            with patch('platform.machine', return_value=machine):
                self.assertEqual(usage_count.payload('x')['arch'], arch)

    def test_new_id_is_a_v4_uuid(self):
        self.assertRegex(usage_count.new_id(), r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')

    def test_who_may_send(self):
        clean = {k: v for k, v in os.environ.items() if k not in ('CI', 'AI_USAGE_PING_URL')}
        with patch.dict(os.environ, clean, clear=True):
            self.assertFalse(usage_count.allowed(demo=False))                  # this checkout
            with patch('ai_usage.autostart.frozen', return_value=True):
                self.assertTrue(usage_count.allowed(demo=False))               # a packaged build
                self.assertFalse(usage_count.allowed(demo=True))               # sample data
                with patch('ai_usage.autostart.package_family', return_value='TunahanPEK.AIUsage_x'):
                    self.assertFalse(usage_count.allowed(demo=False))          # the Store build
                with patch.dict(os.environ, {'CI': 'true'}):
                    self.assertFalse(usage_count.allowed(demo=False))          # a workflow
            with patch('ai_usage.update.script_install', return_value=Path('/x/ai-usage-app')):
                self.assertTrue(usage_count.allowed(demo=False))               # an install.sh install
            with patch.dict(os.environ, {'AI_USAGE_PING_URL': 'http://127.0.0.1:1/'}):
                self.assertTrue(usage_count.allowed(demo=False))               # a test server

    def test_send(self):
        ok, bad = Sink(204), Sink(400)
        self.addCleanup(ok.close)
        self.addCleanup(bad.close)
        with patch.dict(os.environ, {'AI_USAGE_PING_URL': ok.url}):
            self.assertTrue(usage_count.send('id-1'))
        self.assertEqual(ok.bodies, [usage_count.payload('id-1')])
        with patch.dict(os.environ, {'AI_USAGE_PING_URL': bad.url}):
            self.assertFalse(usage_count.send('id-1'))
        with patch.dict(os.environ, {'AI_USAGE_PING_URL': 'http://127.0.0.1:9/api/ping'}):
            self.assertFalse(usage_count.send('id-1', timeout=2))                # nothing listening


class BackendCount(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])

    def spin(self, until, seconds=10):
        end = time.time() + seconds
        while time.time() < end and not until():
            self.app.processEvents()
            time.sleep(0.02)

    def test_once_a_day_and_nothing_when_off(self):
        from ai_usage import backend as module
        from ai_usage.demo import DemoService
        sink = Sink()
        self.addCleanup(sink.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.dict(os.environ, {'AI_USAGE_PING_URL': sink.url}):
            b = module.Backend(DemoService(Path(tmp.name)), demo=False)
            b.timer.stop()
            b.update_first.stop()
            self.addCleanup(b.usage_timer.stop)
            self.spin(lambda: b.cfg.get('usage_day'))                  # the first ping, 3 s after start
            self.assertEqual(len(sink.bodies), 1)
            self.assertEqual(sink.bodies[0]['id'], b.cfg['usage_id'])
            self.assertEqual(b.cfg['usage_day'], time.strftime('%Y-%m-%d', time.gmtime()))
            b.count_usage()                                             # the same day: nothing
            time.sleep(0.5)
            self.app.processEvents()
            self.assertEqual(len(sink.bodies), 1)
            b.setOption('usage_count', False)                           # off, even on a new day
            b.cfg['usage_day'] = ''
            b.count_usage()
            time.sleep(0.5)
            self.app.processEvents()
            self.assertEqual(len(sink.bodies), 1)
            self.assertFalse(json.loads(b.state_text())['settings']['usage_count'])

    def test_sample_data_sends_nothing(self):
        from ai_usage import backend as module
        from ai_usage.demo import DemoService
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'AI_USAGE_PING_URL': 'http://127.0.0.1:9/'}):
            b = module.Backend(DemoService(Path(tmp)), demo=True)
            b.timer.stop()
            self.assertFalse(b.usage_timer.isActive())
            b.count_usage()
            self.assertFalse(b.cfg.get('usage_id'))


if __name__ == '__main__':
    unittest.main()
