"""The tray icon must read on the bar it sits on: a template the macOS menu bar tints itself, and
on Windows the taskbar's own light or dark mode, which can differ from the apps'."""

import os
import sys
import types
import unittest
from unittest.mock import patch


class TrayIconTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        from ai_usage import gui
        cls.gui = gui

    def inked(self, icon):
        """The opaque pixels in the middle of the 32 px icon (the number), as (r, g, b)."""
        image = icon.pixmap(32, 32).toImage()
        pixels = []
        for y in range(10, 22):
            for x in range(9, 23):
                colour = image.pixelColor(x, y)
                if colour.alpha() > 200:
                    pixels.append((colour.red(), colour.green(), colour.blue()))
        self.assertTrue(pixels, 'no number drawn')
        return pixels

    def test_template_is_a_black_mask(self):
        icon = self.gui.ring_icon(42, True, True)
        self.assertTrue(icon.isMask())
        image = icon.pixmap(32, 32).toImage()
        for y in range(image.height()):
            for x in range(image.width()):
                colour = image.pixelColor(x, y)
                if colour.alpha():
                    self.assertEqual((colour.red(), colour.green(), colour.blue()), (0, 0, 0), (x, y))

    def test_light_bar_gets_a_dark_number_and_dark_bar_a_light_one(self):
        light_bar = self.inked(self.gui.ring_icon(42, False))
        dark_bar = self.inked(self.gui.ring_icon(42, True))
        self.assertTrue(all(max(p) < 80 for p in light_bar), light_bar[:5])
        self.assertTrue(all(min(p) > 180 for p in dark_bar), dark_bar[:5])
        self.assertFalse(self.gui.ring_icon(42, False).isMask())

    def windows(self, light=None):
        """tray_dark on Windows, the taskbar's SystemUsesLightTheme being `light` (None: missing)."""
        class Key:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def query(key, name):
            if light is None or name != 'SystemUsesLightTheme':
                raise FileNotFoundError(name)
            return light, 4

        winreg = types.SimpleNamespace(HKEY_CURRENT_USER=object(), OpenKey=lambda root, path: Key(),
                                       QueryValueEx=query)
        with patch.dict(sys.modules, {'winreg': winreg}), patch.object(self.gui.sys, 'platform', 'win32'):
            return self.gui.tray_dark(self.app)

    def test_windows_follows_the_taskbar_not_the_apps(self):
        with patch.object(self.gui, 'system_dark', return_value=False):    # light apps
            self.assertTrue(self.windows(light=0))                          # dark taskbar
        with patch.object(self.gui, 'system_dark', return_value=True):     # dark apps
            self.assertFalse(self.windows(light=1))                         # light taskbar

    def test_windows_without_the_setting_falls_back_to_the_apps_mode(self):
        with patch.object(self.gui, 'system_dark', return_value=False):
            self.assertFalse(self.windows(light=None))

    def test_other_systems_follow_the_apps_mode(self):
        with patch.object(self.gui.sys, 'platform', 'linux'):
            with patch.object(self.gui, 'system_dark', return_value=True):
                self.assertTrue(self.gui.tray_dark(self.app))
            with patch.object(self.gui, 'system_dark', return_value=False):
                self.assertFalse(self.gui.tray_dark(self.app))


if __name__ == '__main__':
    unittest.main()
