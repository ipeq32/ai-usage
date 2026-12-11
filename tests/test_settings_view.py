"""Settings are four pages, each holding the cards of one place in the app, and a credential reader
that is on never hides in the folded "not found" list."""

import os
import tempfile
import time
import unittest
from pathlib import Path


def items(item):
    for child in item.childItems():
        yield child
        yield from items(child)


class SettingsPages(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtCore import QObject, QSize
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
        backend.catalog = {
            'routers': [{'kind': 'omniroute', 'name': 'OmniRoute', 'port': 20128, 'verified': True},
                        {'kind': 'litellm', 'name': 'LiteLLM', 'port': 4000, 'verified': False}],
            'keys': [{'id': 'zai', 'name': 'Z.ai', 'hint': '', 'verified': False, 'options': []}],
            'local': [{'id': 'cursor', 'name': 'Cursor', 'hint': '', 'verified': False},
                      {'id': 'copilot', 'name': 'GitHub Copilot', 'hint': '', 'verified': False},
                      {'id': 'kiro', 'name': 'Kiro', 'hint': '', 'verified': False}],
            'agents': [{'id': 'pi', 'name': 'Pi', 'verified': True}, {'id': 'goose', 'name': 'Goose', 'verified': False}]}
        backend.detected = {'local': {'cursor': True}, 'agents': {'pi': True}}
        backend.cfg['local_quota'] = ['copilot']           # on, but its login is gone from this computer
        self.backend = backend
        self.view = quick(backend, True)
        self.view.resize(QSize(440, 660))
        self.view.show()
        backend.publish()
        backend.showTab.emit('settings')
        self.spin(0.3)
        self.settings = self.view.rootObject().findChild(QObject, 'settingsView')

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
        """Titles of the settings cards on screen."""
        return [card.property('title') for card in items(self.settings)
                if card.property('badgeTone') is not None and card.isVisible()]

    def test_each_page_holds_its_own_cards(self):
        expected = {'general': 4, 'accounts': 4, 'tokens': 2, 'routers': 2}
        seen = {}
        for page, count in expected.items():
            self.settings.setProperty('page', page)
            self.spin(0.1)
            seen[page] = self.cards()
            self.assertEqual(len(seen[page]), count, (page, seen[page]))
        self.assertIn('Claude Code', seen['accounts'])
        self.assertIn('OmniRoute', seen['routers'])
        # no card is on two pages
        every = [title for titles in seen.values() for title in titles]
        self.assertEqual(len(every), len(set(every)))

    def test_a_reader_that_is_on_stays_a_row_even_when_its_login_is_gone(self):
        shown = [item['id'] for item in self.settings.property('localShown').toVariant()]
        folded = [item['id'] for item in self.settings.property('localMissing').toVariant()]
        self.assertEqual(shown, ['cursor', 'copilot'])
        self.assertEqual(folded, ['kiro'])
        agents = [item['id'] for item in self.settings.property('agentsMissing').toVariant()]
        self.assertEqual(agents, ['goose'])

    def test_the_alias_link_opens_the_tokens_page(self):
        from PySide6.QtCore import QMetaObject, QObject
        tokens = self.view.rootObject().findChild(QObject, 'tokensView')
        self.settings.setProperty('page', 'general')
        self.backend.showTab.emit('tokens')
        self.spin(0.1)
        QMetaObject.invokeMethod(tokens, 'openSettings')
        self.spin(0.2)
        self.assertEqual(self.view.rootObject().property('tab'), 'settings')
        self.assertEqual(self.settings.property('page'), 'tokens')

    def test_controls_still_change_the_settings(self):
        """Drive the real controls: the theme drop-down (through the Choice wrapper) and the Codex
        switch inside its account card must write the setting."""
        from PySide6.QtCore import Q_ARG, QMetaObject
        self.backend.cfg['theme'] = 'dark'
        self.backend.cfg['codex'] = True
        self.backend.publish()
        self.settings.setProperty('page', 'general')
        self.spin(0.1)
        theme = next(item for item in items(self.settings)
                     if item.property('valueRole') == 'key' and item.isVisible() and item.property('value') == 'dark')
        light = [entry['key'] for entry in theme.property('model')].index('light')
        QMetaObject.invokeMethod(theme, 'activated', Q_ARG(int, light))
        self.spin(0.2)
        self.assertEqual(self.backend.cfg['theme'], 'light')
        state = self.view.rootObject().property('st')
        state = state.toVariant() if hasattr(state, 'toVariant') else state
        self.assertIs(state['dark'], False)               # the view really turned light

        self.settings.setProperty('page', 'accounts')
        self.spin(0.1)
        codex = next(item for item in items(self.settings)
                     if item.property('tags') is not None and item.isVisible() and 'Codex' in item.property('text'))
        QMetaObject.invokeMethod(codex, 'toggled', Q_ARG(bool, False))
        self.spin(0.2)
        self.assertIs(self.backend.cfg['codex'], False)

    def test_a_hosted_address_never_follows_the_key_to_another_kind(self):
        """Picking Helicone fills its fixed address; picking LiteLLM next must not keep it, or the
        LiteLLM key would go to Helicone. An address the user typed is never replaced."""
        from PySide6.QtCore import Q_ARG, QMetaObject
        self.backend.catalog['routers'] = [
            {'kind': 'omniroute', 'name': 'OmniRoute', 'port': 20128, 'verified': True},
            {'kind': 'helicone', 'name': 'Helicone', 'port': 443, 'verified': False,
             'placeholder': 'https://api.helicone.ai'},
            {'kind': 'litellm', 'name': 'LiteLLM', 'port': 4000, 'verified': False, 'placeholder': ''}]
        self.backend.publish()
        self.settings.setProperty('page', 'routers')
        self.spin(0.1)
        card = next(item for item in items(self.settings) if item.objectName() == 'routersCard')
        card.setProperty('adding', True)
        self.spin(0.1)
        choice = next(item for item in items(card) if item.objectName() == 'routerKindChoice')
        url = next(item for item in items(card) if item.objectName() == 'routerUrl')
        select = next(item for item in items(choice) if item.property('valueRole') == 'key')
        kinds = [entry['key'] for entry in select.property('model')]

        def pick(kind):
            QMetaObject.invokeMethod(select, 'activated', Q_ARG(int, kinds.index(kind)))
            self.spin(0.1)

        pick('helicone')
        self.assertEqual(url.property('text'), 'https://api.helicone.ai')
        pick('litellm')
        self.assertEqual(url.property('text'), '')
        url.setProperty('text', 'https://llm.example.org')
        pick('helicone')
        self.assertEqual(url.property('text'), 'https://llm.example.org')

    def test_the_update_button_needs_a_newer_version(self):
        """A failed check keeps the last version seen. 1.4.3 then offered the download page for the
        version already running, with the system's error text ([Errno -5] …) in the line above."""
        from ai_usage import __version__
        self.backend.status['demo'] = False                  # the update card is hidden with sample data
        self.settings.setProperty('page', 'general')
        labels = (self.backend.t('upd.page'), self.backend.t('upd.install'))

        def show(**state):
            self.backend.update_state = {'status': 'idle', 'current': __version__, 'kind': 'source', 'page': '', **state}
            self.backend.publish()
            self.spin(0.1)
            buttons = [item for item in items(self.settings)
                       if item.property('icon') == 'download' and item.property('text') in labels and item.isVisible()]
            lines = [item.property('text') for item in items(self.settings)
                     if item.isVisible() and str(item.property('text') or '').startswith(self.backend.t('upd.err.offline')[:20])]
            return buttons, lines

        buttons, lines = show(status='error', error='offline', detail='[Errno -5] No address', version=__version__, newer=False)
        self.assertEqual(buttons, [])
        self.assertEqual(lines, [self.backend.t('upd.err.offline')])
        buttons, _ = show(status='error', error='auth', detail='pkexec', version='9.9.9', newer=True, installable=True)
        self.assertEqual(len(buttons), 1)
        buttons, _ = show(status='available', version='9.9.9', newer=True, installable=False)
        self.assertEqual(len(buttons), 1)

    def test_no_qml_errors(self):
        self.assertEqual([error.toString() for error in self.view.errors()], [])


if __name__ == '__main__':
    unittest.main()
