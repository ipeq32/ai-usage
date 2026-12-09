import tempfile
import unittest
from pathlib import Path

from ai_usage.model import Account, Window, summary, identity
from ai_usage.local import codex_windows, claude_windows
from ai_usage.omni import omni_accounts, validate_url
from ai_usage.storage import Store


class QuotaTests(unittest.TestCase):
    def account(self, key, value, seen=10000, reset=12000, capacity=None, unit='', minutes=300):
        return Account(key, 'codex', key, 'Personal', 'Test', seen,
                       [Window('session', minutes, value, reset, capacity, unit)])

    def test_average_excludes_expired_stale_and_different_duration(self):
        accounts = [self.account('a', 80), self.account('b', 40), self.account('old', 0, 1),
                    self.account('reset', 0, reset=10000), self.account('week', 5, minutes=10080)]
        self.assertEqual(summary(accounts, 300, 10001), (60, 'Hesap ortalaması', 2))
        self.assertEqual(summary(accounts[2:4], 300, 10001)[0], None)

    def test_weight_requires_real_comparable_units(self):
        accounts = [self.account('a', 100, capacity=200, unit='requests'),
                    self.account('b', 0, capacity=100, unit='requests')]
        self.assertEqual(summary(accounts, 300, 10001)[0], 67)
        accounts[1].windows[0].unit = 'tokens'
        self.assertEqual(summary(accounts, 300, 10001)[0], 50)

    def test_same_workspace_not_counted_twice(self):
        first = self.account('local', 70)
        second = self.account('remote', 50, seen=9900)
        first.identity = second.identity = identity('codex', 'test@mail.invalid', 'org-a')
        other = self.account('business', 10)
        other.identity = identity('codex', 'test@mail.invalid', 'org-b')
        self.assertEqual(summary([second, first, other], 300, 10001), (40, 'Hesap ortalaması', 2))

    def test_provider_shapes_and_missing_values(self):
        windows = codex_windows({'rateLimits': {'primary': {'windowDurationMins': 300, 'usedPercent': 12}, 'secondary': None}})
        self.assertEqual([(item.minutes, item.remaining) for item in windows], [(300, 88)])
        self.assertFalse(claude_windows({'five_hour': {}}))
        self.assertEqual(claude_windows({'seven_day': {'used_percentage': 100}})[0].remaining, 0)

    def test_omni_retains_accounts_and_cache_clock(self):
        connections = [{'provider': 'codex', 'id': 'a', 'email': 'same'}, {'provider': 'codex', 'id': 'b', 'email': 'same'}, {'provider': 'new', 'id': 'c'}]
        caches = {'a': {'plan': 'plus', 'fetchedAt': '2026-01-01T00:00:00Z', 'quotas': {'Session (5h)': {'remainingPercentage': 25}, 'Weekly Sonnet (7d)': {'remainingPercentage': 99}}}}
        accounts = omni_accounts('http://localhost:20128', connections, caches)
        self.assertEqual(len({item.key for item in accounts}), 3)
        self.assertEqual(accounts[0].seen, 1767225600)
        self.assertEqual(accounts[0].windows[0].remaining, 25)
        self.assertFalse(accounts[-1].windows)
        self.assertIsNone(summary(accounts, 10080, 1767225600)[0])

    def test_remote_http_and_url_credentials_rejected(self):
        for address in ['http://example.org', 'https://name:secret@example.org', 'file:///tmp/data', 'https://example.org/?token=secret']:
            with self.assertRaises(ValueError):
                validate_url(address)

    def test_daily_upsert_preserves_missing_and_zero(self):
        with tempfile.TemporaryDirectory() as root:
            store = Store(Path(root))
            row = ('codex-a', 'tokens', '2026-12-01', 0)
            store.save_days([row, row, ('codex-a', 'tokens', '2026-12-03', 125)])
            self.assertEqual(store.points('codex-a', 'tokens', '2026-12-01', '2026-12-03'), [('2026-12-01', 0), ('2026-12-03', 125)])
