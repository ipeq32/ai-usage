"""The icon follows what can still be used: a used-up account is skipped while another one can be
used. OmniRoute failures say what kind they are, and one failed read never drops the cards."""

import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from ai_usage import omni, service
from ai_usage.local import SourceError
from ai_usage.model import Account, Report, Window
from ai_usage.service import icon_value, tightest

NOW = 1_800_000_000


def acct(key, session=None, weekly=None, session_reset=NOW + 3600, weekly_reset=NOW + 400_000, seen=NOW - 30, **extra):
    windows = []
    if session is not None:
        windows.append(Window('5 saat', 300, session, session_reset))
    if weekly is not None:
        windows.append(Window('Haftalık', 10080, weekly, weekly_reset))
    return Account(key, 'Codex', key, 'Team', 'OmniRoute · x', seen, windows, max_age=5400, **extra)


class Icon(unittest.TestCase):
    def test_a_used_up_account_gives_way_to_the_usable_ones(self):
        accounts = [acct('full', session=0, weekly=70), acct('a', session=60, weekly=90), acct('b', session=85, weekly=40)]
        self.assertEqual(icon_value(accounts, NOW), 40)
        chosen = tightest(accounts, NOW)
        self.assertEqual((chosen['account'].key, chosen['skipped'], chosen['opens'], chosen['all_used']),
                         ('b', 1, NOW + 3600, False))

    def test_the_whole_account_is_skipped_not_just_its_empty_window(self):
        # session 0 with weekly 50 left: the 50 cannot be used now, so it must not drive the icon
        self.assertEqual(icon_value([acct('full', session=0, weekly=50), acct('a', session=80, weekly=90)], NOW), 80)

    def test_a_full_weekly_limit_blocks_even_when_the_icon_shows_only_sessions(self):
        accounts = [acct('full', session=100, weekly=0), acct('a', session=55, weekly=90)]
        self.assertEqual(icon_value(accounts, NOW, windows='session'), 55)
        self.assertEqual(tightest(accounts, NOW, windows='session')['opens'], NOW + 400_000)

    def test_with_every_account_used_up_the_first_to_open_shows_zero(self):
        accounts = [acct('late', session=0, weekly=0, session_reset=NOW + 900), acct('soon', session=0, weekly=30)]
        chosen = tightest(accounts, NOW)
        self.assertEqual(icon_value(accounts, NOW), 0)
        # 'late' has a session reset sooner, but its weekly limit is also used up
        self.assertEqual((chosen['account'].key, chosen['all_used'], chosen['opens']), ('soon', True, NOW + 3600))

    def test_an_icon_on_one_kind_reads_zero_when_everything_is_used_up(self):
        for windows, accounts, minutes in (
                ('session', [acct('a', session=100, weekly=0), acct('b', session=80, weekly=0)], 10080),
                ('weekly', [acct('a', session=0, weekly=80)], 300)):
            chosen = tightest(accounts, NOW, windows=windows)
            self.assertEqual(icon_value(accounts, NOW, windows=windows), 0, windows)
            self.assertEqual((chosen['all_used'], chosen['window'].minutes), (True, minutes), windows)

    def test_left_out_and_stale_accounts_are_not_counted_as_skipped(self):
        accounts = [acct('full', session=0, weekly=80), acct('old', session=0, weekly=80, stale=True), acct('a', session=70)]
        self.assertEqual(tightest(accounts, NOW, excluded={'full'})['skipped'], 0)
        self.assertEqual(tightest(accounts, NOW)['skipped'], 1)

    def test_average_mode_still_counts_a_used_up_account(self):
        accounts = [acct('full', session=0), acct('a', session=60)]
        self.assertEqual(icon_value(accounts, NOW, mode='average'), 30)


class OmniFailures(unittest.TestCase):
    """The three ways a read fails read differently: down, frozen, or not JSON."""

    def serve(self, handler):
        server = socket.socket()
        server.bind(('127.0.0.1', 0))
        server.listen(4)
        port = server.getsockname()[1]

        def run():
            try:
                connection, _ = server.accept()
                handler(connection)
            except OSError:
                pass
        threading.Thread(target=run, daemon=True).start()
        self.addCleanup(server.close)
        return f'http://127.0.0.1:{port}'

    def message(self, address, timeout=0.5):
        with self.assertRaises(SourceError) as caught:
            omni.OmniClient(address, timeout=timeout).get('/api/providers')
        return str(caught.exception)

    def test_refused(self):
        probe = socket.socket()
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
        probe.close()
        self.assertIn('bağlantı reddedildi', self.message(f'http://127.0.0.1:{port}'))

    def test_frozen(self):
        held = []
        address = self.serve(lambda connection: held.append(connection))     # accepts, never answers
        self.addCleanup(lambda: [connection.close() for connection in held])
        self.assertIn('0.5 saniye içinde yanıt vermedi', self.message(address))

    def test_not_json(self):
        def answer(connection):
            connection.recv(4096)
            connection.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 6\r\n\r\n<html>')
            connection.close()
        self.assertEqual(self.message(self.serve(answer)), 'OmniRoute geçerli JSON göndermedi.')


class OmniCardsStay(unittest.TestCase):
    def setUp(self):
        service._omni_last.clear()
        self.addCleanup(service._omni_last.clear)

    def test_a_failed_read_keeps_the_last_cards_marked_stale(self):
        good = Report(accounts=[acct('team', session=50)])
        with mock.patch.object(service, 'read_omni', return_value=good):
            self.assertEqual(service.omni_job('http://127.0.0.1:20128', 't').accounts[0].stale, False)
        with mock.patch.object(service, 'read_omni', side_effect=omni.Unreachable('OmniRoute 8 saniye içinde yanıt vermedi')):
            kept = service.omni_job('http://127.0.0.1:20128', 't').accounts
        self.assertEqual([(a.key, a.stale, a.windows[0].remaining) for a in kept], [('team', True, 50)])
        self.assertIn('yanıt vermedi', kept[0].note)
        self.assertFalse(good.accounts[0].stale)          # the remembered copy is not touched

    def test_with_nothing_read_yet_the_failure_is_reported(self):
        with mock.patch.object(service, 'read_omni', side_effect=omni.Unreachable('kapalı')):
            with self.assertRaises(SourceError):
                service.omni_job('http://127.0.0.1:20128', 't')

    def test_a_refused_key_or_a_long_outage_drops_the_cards(self):
        address = 'http://127.0.0.1:20128'
        with mock.patch.object(service, 'read_omni', return_value=Report(accounts=[acct('team', session=50)])):
            service.omni_job(address, 't', now=NOW)
        with mock.patch.object(service, 'read_omni', side_effect=SourceError('HTTP 401', status=401)):
            with self.assertRaises(SourceError):
                service.omni_job(address, 't', now=NOW + 60)
        with mock.patch.object(service, 'read_omni', side_effect=omni.Unreachable('kapalı')):
            self.assertEqual(len(service.omni_job(address, 't', now=NOW + 5400).accounts), 1)
            with self.assertRaises(SourceError):
                service.omni_job(address, 't', now=NOW + 5401)


class Screen(unittest.TestCase):
    """The real backend and QML: the ring follows the usable account and says what it left out."""

    def setUp(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtCore import QSize
        from PySide6.QtQuickControls2 import QQuickStyle
        from PySide6.QtWidgets import QApplication
        QQuickStyle.setStyle('Basic')
        self.app = QApplication.instance() or QApplication([])
        from ai_usage.backend import Backend
        from ai_usage.demo import DemoService
        from ai_usage.gui import quick
        self.tmp = tempfile.TemporaryDirectory()
        backend = Backend(DemoService(Path(self.tmp.name)), demo=True)
        backend.timer.stop()
        backend.parts = {}
        now = int(time.time())
        fresh = {'seen': now - 30, 'session_reset': now + 5400, 'weekly_reset': now + 400_000}
        backend._apply_limits('omni', Report(accounts=[acct('full', session=0, weekly=70, **fresh),
                                                       acct('usable', session=64, weekly=90, **fresh)]), None)
        self.backend = backend
        self.view = quick(backend, True)
        self.view.resize(QSize(440, 700))
        self.view.show()
        backend.publish()
        backend.showTab.emit('limits')
        self.spin(0.3)

    def tearDown(self):
        self.view.close()
        self.view.deleteLater()
        self.spin(0.05)
        self.tmp.cleanup()

    def spin(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def find(self, name):
        from PySide6.QtCore import QObject
        return self.view.rootObject().findChild(QObject, name)

    def test_the_ring_and_the_icon_skip_the_used_up_account(self):
        self.assertEqual(self.backend.icon['value'], 64)
        self.assertEqual(self.backend.icon['tightest']['key'], 'usable')
        line = self.find('skippedLine')
        self.assertTrue(line.isVisible())
        self.assertTrue(line.property('text').startswith('1 hesap dolu, burada sayılmıyor · ilki 1 sa'), line.property('text'))
        self.assertIn('1 hesap dolu', self.backend.icon['lines'][-1])

    def test_the_tray_line_about_skipped_accounts_is_for_the_min_mode_only(self):
        self.backend.cfg['icon'] = 'average'
        self.backend.update_icon()
        self.assertFalse(any('hesap dolu' in line for line in self.backend.icon['lines']))
        self.assertEqual(self.backend.icon['value'], 32)

    def test_one_missed_traffic_read_keeps_the_traffic_quietly(self):
        self.backend._apply_omni({'traffic': {'total': 1}})
        self.backend._apply_omni({'error': 'OmniRoute 6 saniye içinde yanıt vermedi'})
        self.assertEqual(self.backend.omni, {'traffic': {'total': 1}})
        self.backend._apply_omni({'error': 'OmniRoute 6 saniye içinde yanıt vermedi'})
        self.assertEqual(self.backend.omni['error'], 'OmniRoute 6 saniye içinde yanıt vermedi')
        self.assertEqual(self.backend.omni['traffic'], {'total': 1})
        self.backend._apply_omni({'traffic': {'total': 2}})
        self.assertEqual(self.backend.omni, {'traffic': {'total': 2}})


if __name__ == '__main__':
    unittest.main()
