"""A packaged (PyInstaller) build: menus and login items start the app's own program, and the
first start sets up what install.sh would have."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_usage import autostart


@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux paths')
class PackagedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {'XDG_DATA_HOME': str(home / 'share'), 'XDG_CONFIG_HOME': str(home / 'config')})
        self.env.start()
        os.environ.pop('APPIMAGE', None)
        self.root = home / 'data'
        self.exe = str(home / 'opt/ai-usage/ai-usage')

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def frozen(self, exe=None):
        return patch.multiple(sys, frozen=True, executable=exe or self.exe, create=True)

    def test_source_install_runs_the_interpreter(self):
        argv = autostart.launch_command(tray=True)
        self.assertEqual(argv[-1], '--tray')
        self.assertFalse(autostart.frozen())

    def test_frozen_build_starts_itself(self):
        with self.frozen():
            self.assertEqual(autostart.launch_command(tray=True), [self.exe, '--tray'])
            self.assertEqual(autostart.launch_command(flags=['--service']), [self.exe, '--service'])

    def test_appimage_starts_the_file_not_the_mount(self):
        with self.frozen('/tmp/.mount_AIUsabc/usr/lib/ai-usage/ai-usage'), \
                patch.dict(os.environ, {'APPIMAGE': '/home/u/Apps/AI-Usage.AppImage'}):
            self.assertEqual(autostart.launch_command(tray=False), ['/home/u/Apps/AI-Usage.AppImage'])

    def test_windows_console_twin_points_menus_at_the_window_program(self):
        with self.frozen('/x/AI Usage/ai-usage-cli.exe'):
            self.assertEqual(autostart.app_executable(), str(Path('/x/AI Usage/ai-usage.exe')))

    def test_first_start_turns_the_login_item_on_once(self):
        login = autostart._linux_paths()[1]
        with self.frozen():
            autostart.packaged_setup(self.root)
            text = login.read_text(encoding='utf-8')
            self.assertIn(f'Exec="{self.exe}" "--tray"', text)
            self.assertIn(f'Icon={autostart.APP_ID}\n', text)   # a stable name, not a path inside the package
            self.assertTrue((Path(os.environ['XDG_DATA_HOME']) / 'icons/hicolor/scalable/apps' / f'{autostart.APP_ID}.svg').exists())
            # the user turns it off in Settings: a later start keeps it off
            autostart.disable()
            autostart.packaged_setup(self.root)
            self.assertFalse(login.exists())

    def test_a_moved_app_rewrites_its_login_item(self):
        login = autostart._linux_paths()[1]
        with self.frozen():
            autostart.packaged_setup(self.root)
        with self.frozen('/elsewhere/ai-usage'):
            autostart.packaged_setup(self.root)
            self.assertIn('Exec="/elsewhere/ai-usage" "--tray"', login.read_text(encoding='utf-8'))

    def test_appimage_keeps_its_menu_entry(self):
        menu = autostart._linux_paths()[0]
        with self.frozen('/tmp/.mount_x/ai-usage'), patch.dict(os.environ, {'APPIMAGE': '/a/AI-Usage.AppImage'}):
            autostart.packaged_setup(self.root)
        self.assertIn('Exec="/a/AI-Usage.AppImage"\n', menu.read_text(encoding='utf-8'))

    def test_source_install_is_left_to_install_sh(self):
        autostart.packaged_setup(self.root)
        self.assertFalse(autostart._linux_paths()[1].exists())
        self.assertFalse((self.root / 'packaged-setup').exists())


if __name__ == '__main__':
    unittest.main()
