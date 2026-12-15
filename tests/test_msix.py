"""The Microsoft Store build (MSIX): what the package declares, and how the app behaves inside it.
Windows itself is not needed: the package is found through autostart.package_family()."""

import importlib.util
import os
import sys
import tempfile
import unittest
import xml.dom.minidom
from pathlib import Path
from unittest.mock import patch

from ai_usage import autostart, storage, update

ROOT = Path(__file__).resolve().parent.parent


def load_msix():
    spec = importlib.util.spec_from_file_location('msix_recipe', ROOT / 'packaging/msix.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Recipe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.msix = load_msix()

    def test_version_has_four_numbers_and_ends_in_zero(self):
        self.assertEqual(self.msix.msix_version('1.4.10'), '1.4.10.0')
        with self.assertRaises(ValueError):
            self.msix.msix_version('1.4')

    def test_manifest_carries_the_identity_and_escapes_the_names(self):
        text = self.msix.manifest('12345ipeq32.AIUsage', 'CN=ABCD-1234', 'Tunahan İPEK & <co>', '1.4.10')
        doc = xml.dom.minidom.parseString(text.encode('utf-8'))
        identity = doc.getElementsByTagName('Identity')[0]
        self.assertEqual(identity.getAttribute('Name'), '12345ipeq32.AIUsage')
        self.assertEqual(identity.getAttribute('Publisher'), 'CN=ABCD-1234')
        self.assertEqual(identity.getAttribute('Version'), '1.4.10.0')
        self.assertEqual(doc.getElementsByTagName('PublisherDisplayName')[0].firstChild.data, 'Tunahan İPEK & <co>')
        # the StartupTask starts the tray copy, the alias the console twin
        startup = next(e for e in doc.getElementsByTagName('desktop:Extension')
                   if e.getAttribute('Category') == 'windows.startupTask')
        self.assertEqual(Path(startup.getAttribute('Executable')).stem, autostart.TRAY_PROGRAM)
        alias = next(e for e in doc.getElementsByTagName('uap3:Extension')
                 if e.getAttribute('Category') == 'windows.appExecutionAlias')
        self.assertEqual(alias.getAttribute('Executable'), 'ai-usage-cli.exe')

    def test_the_reserved_name_is_shown(self):
        text = self.msix.manifest('TunahanPEK.AIUsage', 'CN=ABCD', 'Tunahan İPEK', '1.4.10', display='AIUsage')
        doc = xml.dom.minidom.parseString(text.encode('utf-8'))
        self.assertEqual(doc.getElementsByTagName('DisplayName')[0].firstChild.data, 'AIUsage')
        self.assertEqual(doc.getElementsByTagName('uap:VisualElements')[0].getAttribute('DisplayName'), 'AIUsage')
        self.assertNotIn('"AI Usage"', text)

    def test_identity_values_are_checked(self):
        with self.assertRaises(ValueError):
            self.msix.manifest('bad name', 'CN=x', 'x', '1.0.0')
        with self.assertRaises(ValueError):
            self.msix.manifest('Good.Name', 'O=x', 'x', '1.0.0')

    def test_layout_copies_the_build_and_draws_every_icon(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist, out = Path(tmp, 'dist'), Path(tmp, 'msix')
            (dist / '_internal').mkdir(parents=True)
            for name in ('ai-usage.exe', 'ai-usage-cli.exe'):
                (dist / name).write_bytes(b'MZ' + name.encode())
            self.msix.layout('AIUsage.Test', 'CN=Test', 'Test', '1.4.10', dist=dist, out=out)
            self.assertEqual((out / 'ai-usage-tray.exe').read_bytes(), b'MZai-usage.exe')
            text = (out / 'AppxManifest.xml').read_text(encoding='utf-8')
            names = {path.name for path in (out / 'Assets').iterdir()}
            for logo in ('Square44x44Logo', 'Square150x150Logo', 'StoreLogo'):
                self.assertIn(f'Assets\\{logo}.png', text)
                self.assertIn(f'{logo}.scale-100.png', names)
            self.assertIn('Square44x44Logo.targetsize-16_altform-unplated.png', names)


class InsideThePackage(unittest.TestCase):
    def test_not_packaged_here(self):
        if os.name != 'nt':
            self.assertIsNone(autostart.package_family())

    def test_library_search_is_left_alone_outside_a_package(self):
        self.assertFalse(autostart.package_dll_search())
        with patch.object(autostart, 'package_family', return_value=None), \
                patch.object(autostart, 'frozen', return_value=True):
            self.assertFalse(autostart.package_dll_search())

    def test_the_store_updates_it(self):
        with patch.object(autostart, 'package_family', return_value='AIUsage_abc'), \
                patch.object(autostart, 'frozen', return_value=True):
            self.assertEqual(update.kind(), 'store')
            self.assertIsNone(update.asset('store'))

    def test_the_tray_copy_starts_in_the_tray(self):
        with patch.multiple(sys, frozen=True, executable='C:/x/ai-usage-tray.exe', create=True):
            self.assertTrue(autostart.tray_program())
        with patch.multiple(sys, frozen=True, executable='C:/x/ai-usage.exe', create=True):
            self.assertFalse(autostart.tray_program())
        self.assertFalse(autostart.tray_program())   # from source

    def test_data_folder_shown_is_the_package_copy(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            root = Path(tmp, 'ai-usage')
            self.assertEqual(storage.shown_dir(root, None), root)
            self.assertEqual(storage.shown_dir(root, 'AIUsage_abc'), root)   # nothing written there yet
            private = Path(tmp, 'Packages/AIUsage_abc/LocalCache/Local/ai-usage')
            private.mkdir(parents=True)
            self.assertEqual(storage.shown_dir(root, 'AIUsage_abc'), private)
            elsewhere = Path(tmp).parent / 'ai-usage-home'
            self.assertEqual(storage.shown_dir(elsewhere, 'AIUsage_abc'), elsewhere)


if __name__ == '__main__':
    unittest.main()
