"""Someone who uses Claude only in the desktop app or on claude.ai gets a button that installs
Claude Code (when it is missing) and starts its sign-in in a terminal window."""

import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_usage import claude_setup


def items(item):
    for child in item.childItems():
        yield child
        yield from items(child)


@unittest.skipIf(os.name == 'nt', 'POSIX paths and shells')
class Commands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {'HOME': str(self.home), 'PATH': str(self.home / 'nothing')})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_finds_the_native_install_off_the_path(self):
        self.assertIsNone(claude_setup.find())
        program = self.home / '.local/bin/claude'
        program.parent.mkdir(parents=True)
        program.write_text('#!/bin/sh\n')
        program.chmod(program.stat().st_mode | stat.S_IXUSR)
        self.assertEqual(claude_setup.find(), str(program))

    def test_missing_claude_code_is_installed_with_the_official_command_then_started(self):
        script = claude_setup.script(None)
        self.assertIn('curl -fsSL https://claude.ai/install.sh | bash && "$HOME/.local/bin/claude"', script)
        self.assertTrue(script.rstrip().endswith('read -r _'), 'the window must stay open to read errors')
        self.assertEqual(claude_setup.shown_command(None), 'curl -fsSL https://claude.ai/install.sh | bash\nclaude')

    def test_installed_claude_code_is_only_started(self):
        script = claude_setup.script('/opt/my tools/claude')
        self.assertNotIn('install.sh', script)
        self.assertIn("'/opt/my tools/claude'", script)
        self.assertEqual(claude_setup.shown_command('/x/claude'), 'claude')

    def test_terminal_follows_the_desktop(self):
        have = {'konsole', 'gnome-terminal', 'xterm'}
        which = lambda name: f'/usr/bin/{name}' if name in have else None  # noqa: E731
        with patch.object(claude_setup.sys, 'platform', 'linux'):
            kde = claude_setup.terminal_argv('echo hi', {'XDG_CURRENT_DESKTOP': 'KDE'}, which)
            gnome = claude_setup.terminal_argv('echo hi', {'XDG_CURRENT_DESKTOP': 'GNOME'}, which)
            other = claude_setup.terminal_argv('echo hi', {'XDG_CURRENT_DESKTOP': 'Sway'}, lambda n: '/usr/bin/xterm' if n == 'xterm' else None)
            none = claude_setup.terminal_argv('echo hi', {}, lambda n: None)
        self.assertEqual(kde, ['/usr/bin/konsole', '-e', 'bash', '-c', 'echo hi'])
        self.assertEqual(gnome, ['/usr/bin/gnome-terminal', '--', 'bash', '-c', 'echo hi'])
        self.assertEqual(other, ['/usr/bin/xterm', '-e', 'bash', '-c', 'echo hi'])
        self.assertIsNone(none)

    def test_a_packaged_build_does_not_hand_its_qt_to_the_terminal(self):
        with patch.dict(os.environ, {'LD_LIBRARY_PATH': '/opt/ai-usage/_internal', 'LD_LIBRARY_PATH_ORIG': '/usr/local/lib',
                                     'QML2_IMPORT_PATH': '/opt/ai-usage/_internal/qml'}), \
                patch.object(claude_setup.sys, 'frozen', True, create=True):
            env = claude_setup.child_env()
        self.assertEqual(env['LD_LIBRARY_PATH'], '/usr/local/lib')
        self.assertNotIn('QML2_IMPORT_PATH', env)
        self.assertNotIn('LD_LIBRARY_PATH_ORIG', env)

    def test_the_terminal_gets_the_sessions_qt_settings_back(self):
        with patch.dict(os.environ, {'QT_QPA_PLATFORM': 'xcb;wayland', 'QT_QUICK_BACKEND': 'software'}), \
                patch.dict('ai_usage.START_ENV', {'QT_QPA_PLATFORM': 'wayland', 'QT_QUICK_BACKEND': None}):
            env = claude_setup.child_env()
        self.assertEqual(env['QT_QPA_PLATFORM'], 'wayland')
        self.assertNotIn('QT_QUICK_BACKEND', env)

    def test_the_script_runs_in_bash(self):
        # the command line is valid shell: run it with a stand-in claude and no network
        program = self.home / 'claude'
        program.write_text('#!/bin/sh\necho started-claude\n')
        program.chmod(0o755)
        import subprocess
        import shutil
        bash = shutil.which('bash', path='/usr/bin:/bin')
        out = subprocess.run([bash, '-c', claude_setup.script(str(program))], input='\n', capture_output=True,
                             text=True, timeout=10)
        self.assertIn('started-claude', out.stdout)
        self.assertIn(claude_setup.KEEP_OPEN, out.stdout)


class WindowsCommands(unittest.TestCase):
    def test_powershell_installs_then_starts_the_installed_program(self):
        with patch.object(claude_setup.os, 'name', 'nt'):
            fresh = claude_setup.script(None)
            ready = claude_setup.script("C:\\Users\\o'brien\\.local\\bin\\claude.exe")
            shown = claude_setup.shown_command(None)
        self.assertEqual(fresh, 'irm https://claude.ai/install.ps1 | iex; & "$env:USERPROFILE\\.local\\bin\\claude.exe"')
        self.assertEqual(ready, "& 'C:\\Users\\o''brien\\.local\\bin\\claude.exe'")
        self.assertEqual(shown, 'irm https://claude.ai/install.ps1 | iex\nclaude')
        import base64
        argv = claude_setup.powershell_argv(fresh)
        self.assertEqual(argv[:2], ['powershell.exe', '-NoProfile'])
        self.assertEqual(base64.b64decode(argv[-1]).decode('utf-16-le'), fresh)


class SetupInTheWindow(unittest.TestCase):
    """The button shows where Claude has no limits to show, and it opens the terminal."""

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
        self.backend = Backend(DemoService(Path(self.tmp.name)), demo=True)
        self.backend.timer.stop()
        self.backend.demo = False          # the slot does nothing in demo mode; open_terminal is patched below
        self.view = quick(self.backend, True)
        self.view.resize(QSize(440, 660))
        self.view.show()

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

    def setups(self):
        from PySide6.QtCore import QObject
        root = self.view.rootObject()
        return [item for item in items(root) if item.objectName().startswith('claudeSetup') and item.isVisible()], QObject

    def show(self, accounts, installed):
        self.backend._claude_seen = (time.monotonic() + 3600, '/usr/bin/claude' if installed else None)
        self.backend.status['busy'] = False
        self.backend.accounts = accounts
        self.backend.publish()
        self.spin(0.3)

    def test_empty_limits_offer_install_and_sign_in(self):
        self.show([], installed=False)
        shown, _ = self.setups()
        self.assertEqual([item.objectName() for item in shown], ['claudeSetupEmpty'])
        texts = [item.property('text') for item in items(shown[0]) if item.property('text')]
        self.assertIn(claude_setup.shown_command(None), texts)
        self.assertTrue(any('Claude Code’u kur' in text or 'Install Claude Code' in text for text in texts), texts)
        with patch.object(claude_setup, 'open_terminal', return_value=True) as opened:
            self.backend.setupClaude()
        opened.assert_called_once()

    def test_a_claude_card_without_sign_in_offers_sign_in(self):
        account = {'key': 'k', 'provider': 'claude', 'agent': 'claude', 'name': 'Claude Code', 'source': 'Yerel',
                   'error': 'claude_no_login', 'windows': [], 'extras': {}}
        self.show([account], installed=True)
        shown, _ = self.setups()
        self.assertEqual([item.objectName() for item in shown], ['claudeSetupCard'])
        texts = [item.property('text') for item in items(shown[0]) if item.property('text')]
        self.assertIn('claude', texts)
        self.assertTrue(any('giriş yap' in text or 'Sign in' in text for text in texts), texts)

    def visible(self, name):
        return [item for item in items(self.view.rootObject()) if item.objectName() == name and item.isVisible()]

    def press(self, name):
        from PySide6.QtCore import QMetaObject
        [button] = [item for item in items(self.view.rootObject()) if item.objectName() == name]
        QMetaObject.invokeMethod(button, 'clicked')
        self.spin(0.3)

    CODEX = {'key': 'c', 'provider': 'Codex', 'agent': 'codex', 'name': 'Codex', 'source': 'Yerel', 'origin': 'local',
             'error': '', 'windows': [], 'extras': {}}

    def test_other_accounts_without_claude_still_offer_it(self):
        # no ~/.claude on this computer, a Codex account fills the list: a short offer, setup on demand
        self.show([self.CODEX], installed=False)
        self.assertTrue(self.visible('claudeHint'))
        self.assertFalse(self.visible('claudeSetupHint'), 'the commands show only once asked for')
        self.press('claudeHintOpen')
        self.assertTrue(self.visible('claudeSetupHint'))
        # put away: stays away, and the Claude Code card in Settings keeps the setup
        self.press('claudeHintHide')
        self.assertFalse(self.backend.cfg['claude_hint'])
        self.assertFalse(self.visible('claudeHint'))
        self.backend.showTab.emit('settings')
        self.spin(0.3)
        settings = [item for item in items(self.view.rootObject()) if item.objectName() == 'settingsView'][0]
        settings.setProperty('page', 'accounts')
        self.spin(0.3)
        self.assertTrue(self.visible('claudeSetupSettings'))

    def test_offer_stays_through_a_refresh(self):
        # a refresh runs every minute and a real fetch takes seconds: the offer, opened or not,
        # must not blink away meanwhile; only the very first check hides it
        self.show([self.CODEX], installed=False)
        self.press('claudeHintOpen')
        self.backend.status.update(busy=True, updated=1_700_000_000)
        self.backend.publish(); self.spin(0.3)
        self.assertTrue(self.visible('claudeHint'))
        self.assertTrue(self.visible('claudeSetupHint'))
        self.backend.status.update(busy=True, updated=None)
        self.backend.publish(); self.spin(0.3)
        self.assertFalse(self.visible('claudeHint'))
        self.show([], installed=False)
        self.backend.status.update(busy=True, updated=1_700_000_000)
        self.backend.publish(); self.spin(0.3)
        self.assertTrue(self.visible('claudeSetupEmpty'))

    def test_no_offer_once_claude_shows_or_is_turned_off(self):
        claude = {**self.CODEX, 'key': 'k', 'provider': 'Claude', 'agent': 'claude', 'name': 'Claude Code'}
        self.show([self.CODEX, claude], installed=True)
        self.assertFalse(self.visible('claudeHint'))
        self.assertFalse(self.backend.claude_setup_info()['missing'])
        self.backend.cfg['claude'] = False
        self.show([self.CODEX], installed=False)
        self.assertFalse(self.visible('claudeHint'))

    def test_no_terminal_says_so(self):
        with patch.object(claude_setup, 'open_terminal', return_value=False):
            self.backend.setupClaude()
        self.assertTrue(self.backend.claude_setup_info()['failed'])


if __name__ == '__main__':
    unittest.main()
