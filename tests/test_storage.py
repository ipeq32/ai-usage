"""The JSON files of the data folder after a power cut: a file that comes back empty or cut short must
not keep the app from starting."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_usage import storage
from ai_usage.service import LimitCache, Pacer, Service, load_secrets, load_settings, save_settings

DAMAGED = {'empty': b'', 'zeros': b'\0' * 64, 'cut short': b'{"a": {"b": 1', 'not text': b'\xff\xfe\x00{'}


class DamagedFiles(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_damaged_caches_start_empty_and_are_written_again(self):
        for name, content in DAMAGED.items():
            with self.subTest(name):
                for file in ('limits-cache.json', 'pacing.json'):
                    (self.root / file).write_bytes(content)
                cache, pacer = LimitCache(self.root / 'limits-cache.json'), Pacer(self.root / 'pacing.json')
                self.assertEqual((cache.data, pacer.data), ({}, {}))
                cache.save()
                self.assertEqual(json.loads((self.root / 'limits-cache.json').read_text()), {})
        self.assertEqual(list(self.root.glob('*.broken')), [])      # a cache is not worth keeping

    def test_service_starts_with_every_json_file_empty(self):
        for file in ('limits-cache.json', 'pacing.json', 'settings.json', 'secrets.json'):
            (self.root / file).touch()
        service = Service(self.root)
        self.assertTrue(service.cfg['claude'])

    def test_damaged_settings_and_secrets_are_kept_beside_the_new_file(self):
        (self.root / 'settings.json').write_text('{"theme": "dark",')      # a slip while editing by hand
        (self.root / 'secrets.json').write_text('{"omni_token": "oma_secret"')
        os.chmod(self.root / 'secrets.json', 0o600)
        with patch.dict(os.environ, {'AI_USAGE_OMNI_TOKEN': ''}):
            self.assertEqual(load_secrets(self.root), {})
        cfg = load_settings(self.root)
        self.assertEqual(cfg['theme'], 'system')
        save_settings(self.root, cfg)
        self.assertEqual((self.root / 'settings.json.broken').read_text(), '{"theme": "dark",')
        kept = self.root / 'secrets.json.broken'
        self.assertEqual(kept.read_text(), '{"omni_token": "oma_secret"')
        if os.name == 'posix':
            self.assertEqual(kept.stat().st_mode & 0o777, 0o600)

    def test_lost_settings_do_not_turn_the_usage_count_back_on(self):
        self.assertTrue(load_settings(self.root)['usage_count'])      # a new install
        (self.root / 'settings.json').touch()
        for _ in range(2):      # the second reader finds no settings.json, only what was set aside
            self.assertFalse(load_settings(self.root)['usage_count'])
        save_settings(self.root, {**load_settings(self.root), 'usage_count': True})
        self.assertTrue(load_settings(self.root)['usage_count'])      # the user's own choice counts again


class Writing(unittest.TestCase):
    def test_content_is_on_disk_before_the_file_takes_its_place(self):
        steps, fsync, swap = [], os.fsync, os.replace
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'limits-cache.json'

            def synced(handle):
                steps.append(('fsync', os.fstat(handle).st_size))
                fsync(handle)

            def swapped(source, target):
                steps.append(('replace', Path(source).stat().st_size))
                swap(source, target)

            with patch.object(storage.os, 'fsync', synced), patch.object(storage.os, 'replace', swapped):
                storage.write_json(path, {'a': 1})
            size = path.stat().st_size
            self.assertEqual(steps, [('fsync', size), ('replace', size)])
            self.assertEqual([item.name for item in Path(tmp).iterdir()], ['limits-cache.json'])


if __name__ == '__main__':
    unittest.main()
