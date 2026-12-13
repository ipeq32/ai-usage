"""One login read on this computer and through a router is one card with a badge for each place,
not two cards with the same numbers."""

import os
import tempfile
import time
import unittest
from pathlib import Path

from ai_usage.model import Account, Report, Window
from ai_usage.service import account_json, combine, hidden, icon_value

NOW = 1_800_000_000


def login(key, source, seen=NOW - 30, identity='same', remaining=25.0, origin='', **extra):
    windows = [Window('5 saat', 300, remaining, NOW + 3000), Window('Haftalık', 10080, 88.0, NOW + 500_000)]
    return Account(key, 'Codex', 'kisi@example.com', 'Plus', source, seen, windows, identity=identity,
                   agent='codex', plan='Plus', origin=origin, max_age=5400, **extra)


def local(**extra):
    return login('local-key', 'Yerel · /home/kisi/.codex', **extra)


def omni(**extra):
    return login('omni-key', 'OmniRoute · tnh', origin='router', **{'seen': NOW - 900, **extra})


def texts(item):
    for child in item.childItems():
        yield child
        yield from texts(child)


class Combine(unittest.TestCase):
    def test_twins_become_one_card_with_both_places(self):
        cards = combine([omni(), local()])
        self.assertEqual(len(cards), 1)
        card = account_json(cards[0], NOW)
        self.assertEqual(card['key'], 'local-key')              # the local copy's key and place
        self.assertEqual(card['origin'], 'local')
        self.assertEqual(card['origins'], ['local', 'router'])
        self.assertEqual(card['keys'], ['local-key', 'omni-key'])
        self.assertEqual([s['shown'] for s in card['sources']], [True, False])   # the newer local numbers
        self.assertTrue(card['included'])

    def test_accounts_without_identity_never_merge(self):
        cards = combine([local(identity=''), omni(identity=''), login('api', 'Z.ai', identity='', origin='api')])
        self.assertEqual([card.key for card in cards], ['local-key', 'omni-key', 'api'])
        self.assertEqual(account_json(cards[0], NOW)['sources'],
                         [{'origin': 'local', 'source': 'Yerel · /home/kisi/.codex', 'shown': True}])

    def test_different_logins_stay_apart(self):
        self.assertEqual(len(combine([local(), omni(identity='other')])), 2)

    def test_a_failing_copy_gives_way_but_the_card_keeps_its_key(self):
        for broken in ({'error': 'codex_expired'}, {'stale': True}):
            card = combine([local(remaining=60.0, **broken), omni(remaining=25.0)])[0]
            self.assertEqual(card.key, 'local-key', broken)
            self.assertEqual(card.source, 'Yerel · /home/kisi/.codex')
            self.assertEqual(card.windows[0].remaining, 25.0, broken)            # OmniRoute's numbers, whole
            self.assertEqual(card.error, '')
            self.assertEqual([s['shown'] for s in card.sources], [False, True])

    def test_the_local_copy_wins_while_it_is_healthy(self):
        # even when the router measured later: the card keeps one shape while this computer's reading works
        self.assertEqual(combine([omni(seen=NOW, remaining=10.0), local(seen=NOW - 600)])[0].windows[0].remaining, 25.0)

    def test_an_inactive_router_copy_is_not_healthy(self):
        # OmniRoute gives an inactive connection no time: its numbers never replace a failing local copy
        card = combine([local(error='codex_expired'), omni(seen=None, remaining=10.0)])[0]
        self.assertEqual(card.error, 'codex_expired')
        self.assertEqual([s['shown'] for s in card.sources], [True, False])

    def test_leaving_any_copy_out_of_the_icon_leaves_the_card_out(self):
        cards = combine([local(remaining=60.0), omni(remaining=5.0)])
        for excluded in ({'omni-key'}, {'local-key'}):
            self.assertFalse(account_json(cards[0], NOW, excluded)['included'])
            self.assertIsNone(icon_value(cards, NOW, excluded=hidden(cards, excluded)))
        self.assertEqual(icon_value(cards, NOW, excluded=hidden(cards, set())), 60)


class Window_(unittest.TestCase):
    """The real backend and QML: one card, two badges, the filter and 'İkona kat'."""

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
        fresh = {'seen': now - 30}
        backend._apply_limits('local', Report(accounts=[local(**fresh)]), None)
        backend._apply_limits('omni', Report(accounts=[omni(seen=now - 600),
                                                       login('team', 'OmniRoute · team', identity='team', origin='router',
                                                             seen=now - 600)]), None)
        self.backend = backend
        self.view = quick(backend, True)
        self.view.resize(QSize(440, 900))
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

    def cards(self):
        """Badges of each account card on screen."""
        out = []
        for item in texts(self.view.rootObject()):
            if item.objectName() == 'sourceBadges' and item.isVisible():
                out.append([pill.property('text') for pill in item.childItems() if pill.property('text')])
        return out

    def test_one_card_with_both_badges_under_either_filter(self):
        self.assertEqual(len(self.backend.accounts), 2)
        self.assertEqual(sorted(self.cards()), [['OmniRoute'], ['Yerel', 'OmniRoute']])
        self.backend.setOption('limits_origin', 'local')
        self.spin(0.2)
        self.assertEqual(self.cards(), [['Yerel', 'OmniRoute']])
        self.backend.setOption('limits_origin', 'router')
        self.spin(0.2)
        self.assertEqual(sorted(self.cards()), [['OmniRoute'], ['Yerel', 'OmniRoute']])

    def test_the_toggle_turns_every_copy_off_and_on(self):
        self.backend.setIncluded('local-key', False)
        self.assertEqual(set(self.backend.cfg['excluded']), {'local-key', 'omni-key'})
        self.assertFalse(next(a for a in self.backend.accounts if a['key'] == 'local-key')['included'])
        self.backend.setIncluded('local-key', True)
        self.assertEqual(self.backend.cfg['excluded'], [])

    def test_a_card_left_out_through_one_copy_never_alerts_through_the_other(self):
        alerts = []
        self.backend.on_notify = lambda *args: alerts.append(args)
        self.backend.cfg['notify'] = True
        self.backend.cfg['excluded'] = ['local-key']
        late = omni(seen=int(time.time()) - 60, remaining=5.0)
        self.backend._apply_limits('omni', Report(accounts=[late]), None)
        self.assertEqual(alerts, [])
        # the same reading does alert once the card is back in and no other copy speaks for it
        self.backend.cfg['excluded'] = []
        self.backend.parts.pop('local')
        self.backend._apply_limits('omni', Report(accounts=[late]), None)
        self.assertEqual(len(alerts), 1)

    def test_the_tray_lists_the_login_once(self):
        self.assertEqual(len(self.backend.icon['lines']), 2)


if __name__ == '__main__':
    unittest.main()
