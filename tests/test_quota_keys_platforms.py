"""API-key readers for inference platforms and coding subscriptions in ai_usage.quota, against answers built
from the vendors' documented examples and schemas (or the open-source code each module cites).

No test reaches the network: request_json is patched in each module with a fake that enforces the same host pin
as the real one and records every call. HOME points at a temporary directory for the whole module.
"""

import dataclasses
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from urllib.parse import urlsplit

from ai_usage.limits import LimitError
from ai_usage.model import Report
from ai_usage.quota import MONTH, providers, request_json
from ai_usage.quota import (aihubmix, chutes, clinepass, deepinfra, devpass, featherless, hyperbolic,
                            nanogpt, novita, opencode_go, poe, requesty, synthetic, venice, zenmux)

SECRET = 'sk-SECRET-5d0c7e1b'
MODULES = (synthetic, poe, venice, deepinfra, chutes, opencode_go, clinepass, devpass, novita, hyperbolic,
           featherless, nanogpt, requesty, aihubmix, zenmux)
HOSTS = {
    'synthetic': {'api.synthetic.new'}, 'poe': {'api.poe.com'}, 'venice': {'api.venice.ai'},
    'deepinfra': {'api.deepinfra.com'}, 'chutes': {'api.chutes.ai'},
    'opencode_go': {'opencode.ai'}, 'clinepass': {'api.cline.bot'}, 'devpass': {'api.llmgateway.io'},
    'novita': {'api.novita.ai'}, 'hyperbolic': {'api.hyperbolic.ai'}, 'featherless': {'api.featherless.ai'},
    'nanogpt': {'api.nano-gpt.com'}, 'requesty': {'api-v2.requesty.ai'}, 'aihubmix': {'aihubmix.com'},
    'zenmux': {'zenmux.ai'},
}
NOW = time.time()
_HOME = tempfile.TemporaryDirectory()


def setUpModule():
    global _ENV
    _ENV = patch.dict(os.environ, {'HOME': _HOME.name, 'XDG_CONFIG_HOME': os.path.join(_HOME.name, '.config'),
                                   'XDG_DATA_HOME': os.path.join(_HOME.name, '.local', 'share')})
    _ENV.start()


def tearDownModule():
    _ENV.stop()
    _HOME.cleanup()


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat().replace('+00:00', 'Z')


class Fake:
    """Stands in for request_json: the same host pin, a record of every call, answers by URL ('*' for any)."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, provider, method, url, headers=None, body=None, **kwargs):
        parts = urlsplit(url)
        assert parts.scheme == 'https' and parts.hostname in provider.hosts, url
        assert method in ('GET', 'POST'), method
        self.calls.append({'method': method, 'url': url, 'headers': dict(headers or {}), 'body': body})
        if url not in self.routes and '*' not in self.routes:
            raise AssertionError('unexpected request ' + url)
        answer = self.routes.get(url, self.routes.get('*'))
        if isinstance(answer, Exception):
            raise answer
        return json.loads(json.dumps(answer))      # a fresh copy, as from the wire


def rejected(status):
    return LimitError('bad_credentials', str(status))


class PlatformKeyTests(unittest.TestCase):
    def run_read(self, module, routes, options=None, secret=SECRET):
        fake = Fake(routes)
        with patch.object(module, 'request_json', fake):
            report = module.read(secret, {'id': 'conn-1', **(options or {})})
        self.assertIsInstance(report, Report)
        self.assertNotIn(secret, json.dumps(dataclasses.asdict(report), default=str, ensure_ascii=False))
        for call in fake.calls:
            self.assertIn(urlsplit(call['url']).hostname, module.PROVIDER.hosts)
            self.assertNotIn(secret, call['url'])
            carried = [name for name, value in call['headers'].items() if secret in value]
            self.assertEqual(len(carried), 1, call)
            if module.PROVIDER.id != 'nanogpt':
                self.assertEqual(call['headers'].get('Authorization'), 'Bearer ' + secret)
        return report, fake

    def read_error(self, module, routes, options=None, secret=SECRET):
        fake = Fake(routes)
        with patch.object(module, 'request_json', fake), self.assertRaises(LimitError) as caught:
            module.read(secret, {'id': 'conn-1', **(options or {})})
        self.assertNotIn(secret, str(caught.exception.detail))
        self.assertNotIn(secret, str(caught.exception))
        return caught.exception, fake

    def window(self, report, minutes, label=None):
        found = [item for item in report.accounts[0].windows if item.minutes == minutes
                 and (label is None or item.label == label)]
        self.assertEqual(len(found), 1, report.accounts[0].windows)
        return found[0]

    def balances(self, report):
        return {(item['label'], item['unit']): item['amount'] for item in report.accounts[0].extras.get('balances', [])}

    # contract --------------------------------------------------------------------------

    def test_every_module_is_discovered_with_exact_hosts(self):
        found = providers()
        for module in MODULES:
            provider = module.PROVIDER
            self.assertIs(found.get(provider.id), provider)
            self.assertEqual(provider.kind, 'key')
            self.assertFalse(provider.verified)
            self.assertTrue(provider.key_hint and provider.notes)
            self.assertEqual(set(provider.hosts), HOSTS[provider.id])
        self.assertNotIn('_platforms', found)

    def test_real_request_json_refuses_other_hosts_and_plain_http(self):
        for module in MODULES:
            host = next(iter(module.PROVIDER.hosts))
            for url in ('https://evil.example/x', f'http://{host}/x', f'https://user:pw@{host}/x',
                        f'https://{host}.evil.example/x'):
                with self.subTest(module=module.PROVIDER.id, url=url), self.assertRaises(LimitError) as caught:
                    request_json(module.PROVIDER, 'GET', url, {'Authorization': 'Bearer ' + SECRET})
                self.assertEqual(caught.exception.code, 'unsupported')
                self.assertNotIn(SECRET, str(caught.exception.detail))

    def test_rejected_key_is_bad_credentials(self):
        for module in MODULES:
            with self.subTest(module=module.PROVIDER.id):
                error, fake = self.read_error(module, {'*': rejected(401)})
                self.assertEqual((error.code, error.detail), ('bad_credentials', '401'))
                self.assertEqual(len(fake.calls), 1)          # nothing more after a rejected key

    def test_invalid_key_characters_never_reach_the_network(self):
        for module in MODULES:
            with self.subTest(module=module.PROVIDER.id):
                error, fake = self.read_error(module, {'*': {}}, secret='bad key\nInjected: 1')
                self.assertEqual(error.code, 'bad_credentials')
                self.assertEqual(fake.calls, [])

    def test_unexpected_shapes_raise_limit_error_only(self):
        junk = [[], None, {}, 'text', 7, True, {'data': None}, {'data': []}, {'data': 'x'},
                {'usage': None}, {'usage': {'rolling': 'x'}}, {'success': True, 'data': {'limits': 'x'}},
                {'success': True, 'data': {'limits': [None]}}, {'data': {'balances': []}},
                {'subscription': 'yes'}, {'subscription': True, 'four_hour': {'usage': 'x', 'cap': 0}},
                {'balance': 'x'}, {'current_point_balance': 'lots'}, {'stripe_balance': 'x', 'recent': 1},
                {'availableBalance': 'abc'}, {'balanceCents': None}, {'credits': [], 'name': 5},
                {'usd_balance': 'x'}, {'monthly_spend': '1'}, {'success': True, 'data': {'quota': 'x'}},
                {'data': {'devPlan': 'pro', 'usage': '-1'}}, {'planWeeklyLimit': {'percentRemaining': 'x'}},
                {'subscription': {'limit': 0, 'requests': 5}}]
        for huge in (10**400, float('inf'), -float('inf')):
            junk += [
                {'subscription': {'limit': huge, 'requests': huge}, 'planWeeklyLimit': {'percentRemaining': huge},
                 'search': {'hourly': {'limit': huge, 'requests': 1}}},
                {'current_point_balance': huge, 'balance': huge, 'balanceCents': huge, 'maxOverdraftCents': huge,
                 'stripe_balance': huge, 'recent': huge, 'limit': huge, 'monthly_spend': huge, 'monthly_limit': huge,
                 'usd_balance': huge, 'availableBalance': huge, 'credits': huge},
                {'data': {'balances': {'USD': huge, 'DIEM': huge, 'BUNDLED_CREDITS': huge}, 'accessPermitted': True,
                          'limits': [{'type': 'five_hour', 'percentUsed': huge}], 'quota': huge, 'used_quota': huge,
                          'devPlan': 'pro', 'usage': '9' * 400, 'devPlanCreditsUsed': '1', 'devPlanCreditsLimit': '1e400',
                          'devPlanCreditsRemaining': '1', 'devPlanPremiumCreditsUsed': '1',
                          'devPlanPremiumWeeklyLimit': '1', 'devPlanPremiumWeekResetsAt': None},
                 'success': True},
                {'usage': {'rolling': {'percent': huge, 'resetsAt': 'x'}}},
                {'subscription': True, 'monthly_price': huge, 'four_hour': {'usage': huge, 'cap': huge,
                                                                          'reset_at': huge}}]
        for module in MODULES:
            for answer in junk:
                with self.subTest(module=module.PROVIDER.id, answer=str(answer)[:80]):
                    fake = Fake({'*': answer})
                    with patch.object(module, 'request_json', fake):
                        try:
                            report = module.read(SECRET, {'id': 'c'})
                        except LimitError as error:
                            self.assertNotIn(SECRET, str(error.detail))
                            if error.code == 'http':
                                self.assertIn(error.detail, ('unexpected response',))
                        else:
                            self.assertIsInstance(report, Report)
                            text = json.dumps(dataclasses.asdict(report), default=str)
                            self.assertNotIn(SECRET, text)
                            for item in report.accounts[0].extras.get('balances', []):
                                self.assertTrue(-1e300 < item['amount'] < 1e300)
                            for item in report.accounts[0].windows:
                                self.assertTrue(0 <= item.remaining <= 100)

    def test_junk_in_an_optional_call_keeps_the_main_answer(self):
        junk = ([], None, 'text', 7, {'data': None}, {'balance': 'x'}, {'months': 'x'}, [{'result': 5}],
                {'available_nano_usd': 'x'}, {'active': True, 'dailyInputTokens': 'x'},
                LimitError('http', '500'), LimitError('bad_credentials', '403'), LimitError('network', 'timeout'))
        cases = (
            (deepinfra, 'https://api.deepinfra.com/payment/usage?from=current',
             {'https://api.deepinfra.com/payment/checklist': {'stripe_balance': -5.0, 'recent': 1.0, 'limit': None}}),
            (chutes, 'https://api.chutes.ai/users/me',
             {'https://api.chutes.ai/users/me/subscription_usage': {'subscription': False}}),
            (featherless, 'https://api.featherless.ai/credits/balance',
             {'https://api.featherless.ai/v1/plan': {'name': 'Pay-As-You-Go', 'credits': '50.00'}}),
            (nanogpt, 'https://api.nano-gpt.com/api/subscription/v1/usage',
             {'https://api.nano-gpt.com/api/check-balance': {'usd_balance': '1.5', 'nano_balance': '0'}}),
            (requesty, 'https://api-v2.requesty.ai/v1/manage/org',
             {'https://api-v2.requesty.ai/v1/manage/apikey/self': {
                 'monthly_spend': 2, 'monthly_limit': 10, 'permissions': {'manage': 'read', 'completions': 'write'}}}),
        )
        for module, optional, routes in cases:
            for answer in junk:
                with self.subTest(module=module.PROVIDER.id, answer=answer):
                    report, fake = self.run_read(module, {**routes, optional: answer})
                    row = report.accounts[0]
                    self.assertTrue(row.windows or row.extras.get('balances') or row.note)
                    self.assertIn(optional, [call['url'] for call in fake.calls])

    def test_two_keys_of_one_provider_stay_apart(self):
        routes = {'https://api.poe.com/usage/current_balance': {'current_point_balance': 1}}
        first, _ = self.run_read(poe, routes, {'id': 'a'})
        second, _ = self.run_read(poe, routes, {'id': 'b'})
        self.assertNotEqual(first.accounts[0].key, second.accounts[0].key)

    # Synthetic ---------------------------------------------------------------------------

    SYNTHETIC = 'https://api.synthetic.new/v2/quotas'

    def test_synthetic_documented_subscription_counter(self):
        answer = {'subscription': {'limit': 135, 'requests': 27, 'renewsAt': '2025-09-21T14:36:14.288Z'}}
        report, fake = self.run_read(synthetic, {self.SYNTHETIC: answer})
        self.assertEqual([(call['method'], call['url']) for call in fake.calls], [('GET', self.SYNTHETIC)])
        item = self.window(report, None)
        self.assertAlmostEqual(item.remaining, 80)
        self.assertFalse(item.general)
        self.assertEqual(item.reset, int(datetime(2025, 9, 21, 14, 36, 14, tzinfo=timezone.utc).timestamp()))

    def test_synthetic_plan_weekly_limit_retires_the_old_counters(self):
        body = {'subscription': {'limit': 500, 'requests': 0, 'renewsAt': '2026-10-31T15:15:05.743Z'},
                'rollingFiveHourLimit': {'percentRemaining': 0.5},
                'search': {'hourly': {'limit': 250, 'requests': 5, 'renewsAt': '2026-10-31T11:15:05.743Z'}},
                'planWeeklyLimit': {'nextRegenAt': '2026-10-31T12:14:13.000Z',
                                    'percentRemaining': 99.47981765714286, 'nextRegenPercent': 2}}
        for answer in (body, {'data': body}):
            report, _ = self.run_read(synthetic, {self.SYNTHETIC: answer})
            weekly = self.window(report, 10080)
            self.assertTrue(weekly.general)
            self.assertEqual(weekly.kind, 'weekly')
            self.assertAlmostEqual(weekly.remaining, 99.47981765714286)
            self.assertIsNone(weekly.reset)                   # a regeneration tick is not a reset
            search = self.window(report, 60)
            self.assertFalse(search.general)
            self.assertAlmostEqual(search.remaining, 98)
            self.assertEqual(len(report.accounts[0].windows), 2)
            self.assertTrue(report.accounts[0].note)

    def test_synthetic_plan_weekly_percent_points_near_exhaustion(self):
        report, _ = self.run_read(synthetic, {self.SYNTHETIC: {'planWeeklyLimit': {'percentRemaining': 0.5}}})
        self.assertAlmostEqual(self.window(report, 10080).remaining, 0.5)

    def test_synthetic_legacy_limits_use_fractions_and_weekly_credit(self):
        answer = {'rollingFiveHourLimit': {'percentRemaining': 0.75, 'tickPercent': 0.02},
                  'weeklyTokenLimit': {'nextRegenAt': '2026-04-17T05:19:30.000Z', 'percentRemaining': 98.0,
                                       'maxCredits': '$36.00', 'remainingCredits': '$35.30',
                                       'nextRegenCredits': '$0.72'},
                  'search': {'hourly': {'limit': 250, 'requests': 2}},
                  'subscription': {'limit': 500, 'requests': 400}}
        report, _ = self.run_read(synthetic, {self.SYNTHETIC: answer})
        session = self.window(report, 300)
        self.assertTrue(session.general)
        self.assertAlmostEqual(session.remaining, 75)
        self.assertAlmostEqual(self.window(report, 10080).remaining, 98)
        self.assertEqual(self.balances(report), {('Haftalık kredi kalan', 'USD'): 35.3})
        self.assertFalse([item for item in report.accounts[0].windows if item.minutes is None])

    def test_synthetic_without_any_quota_is_an_error(self):
        error, _ = self.read_error(synthetic, {self.SYNTHETIC: {'quotas': [{'name': 'Daily', 'limit': 5, 'used': 1}]}})
        self.assertEqual((error.code, error.detail), ('http', 'unexpected response'))

    # Poe -------------------------------------------------------------------------------

    def test_poe_documented_balance(self):
        url = 'https://api.poe.com/usage/current_balance'
        report, fake = self.run_read(poe, {url: {'current_point_balance': 295932027}})
        self.assertEqual([call['url'] for call in fake.calls], [url])
        self.assertEqual(self.balances(report), {('Puan bakiyesi', 'credits'): 295932027})
        error, _ = self.read_error(poe, {url: {'current_point_balance': None}})
        self.assertEqual(error.detail, 'unexpected response')

    # Venice ----------------------------------------------------------------------------

    VENICE = 'https://api.venice.ai/api/v1/api_keys/rate_limits'

    def test_venice_balances_from_the_schema_example(self):
        answer = {'data': {'accessPermitted': True, 'apiTier': {'id': 'paid', 'isCharged': True},
                           'balances': {'USD': 50.23, 'DIEM': 100.023, 'BUNDLED_CREDITS': 25},
                           'keyExpiration': '2025-06-01T00:00:00.000Z', 'nextEpochBegins': '2025-05-07T00:00:00.000Z',
                           'rateLimits': [{'apiModelId': 'zai-org-glm-5-1',
                                           'rateLimits': [{'amount': 100, 'type': 'RPM'}]}]}}
        report, fake = self.run_read(venice, {self.VENICE: answer})
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(self.balances(report), {('USD bakiye', 'USD'): 50.23, ('DIEM bakiye', 'DIEM'): 100.023,
                                                 ('Paket kredisi', 'USD'): 25})
        self.assertEqual(report.accounts[0].plan, 'paid')
        self.assertFalse(report.accounts[0].windows)

    def test_venice_blocked_key_and_no_bundled_credit(self):
        answer = {'data': {'accessPermitted': False, 'balances': {'USD': 0, 'DIEM': 0, 'BUNDLED_CREDITS': 0}}}
        report, _ = self.run_read(venice, {self.VENICE: answer})
        self.assertNotIn(('Paket kredisi', 'USD'), self.balances(report))
        self.assertTrue(report.accounts[0].note)
        error, _ = self.read_error(venice, {self.VENICE: {'data': {'balances': {}, 'accessPermitted': 'yes'}}})
        self.assertEqual(error.detail, 'unexpected response')

    # DeepInfra -------------------------------------------------------------------------

    DEEPINFRA = 'https://api.deepinfra.com/payment/'

    def deepinfra_checklist(self, **overrides):
        answer = {'email': True, 'billing_email': 'billing@example.com', 'billing_address': True,
                  'billing_address_info': {'name': 'X', 'line1': 'Y', 'city': 'Z', 'country': 'US'},
                  'payment_method': True, 'payment_method_info': {'type': 'card'}, 'suspended': False,
                  'overdue_invoices': 0, 'last_checked': 0, 'stripe_balance': -12.5, 'recent': 2.25, 'limit': 20.0,
                  'suspend_reason': None, 'topup': False, 'topup_amount': 0, 'topup_threshold': 0,
                  'payment_method_required': True,
                  'scoped_credits': [{'name': 'promo', 'granted_cents': 1000, 'remaining_cents': 450,
                                      'granted_ts': 1, 'expires_ts': None, 'expired': False},
                                     {'name': 'old', 'granted_cents': 500, 'remaining_cents': 500, 'granted_ts': 1,
                                      'expired': True}]}
        answer.update(overrides)
        return answer

    def test_deepinfra_balance_cap_credits_and_month(self):
        usage = {'initial_month': '2025.01', 'months': [
            {'period': '2026.11', 'interval': {'fr': 0, 'to': 1}, 'items': [], 'total_cost': 1234},
            {'period': '2026.12', 'interval': {'fr': 0, 'to': 1}, 'items': [], 'total_cost': 731,
             'invoice_id': 'NOT_FINAL'}]}
        report, fake = self.run_read(deepinfra, {self.DEEPINFRA + 'checklist': self.deepinfra_checklist(),
                                                 self.DEEPINFRA + 'usage?from=current': usage})
        self.assertEqual([call['url'] for call in fake.calls],
                         [self.DEEPINFRA + 'checklist', self.DEEPINFRA + 'usage?from=current'])
        self.assertEqual(self.balances(report), {('Kullanılabilir bakiye', 'USD'): 10.25,
                                                 ('Promosyon kredisi', 'USD'): 4.5})
        cap = self.window(report, None)
        self.assertAlmostEqual(cap.remaining, 100 - 100 * 2.25 / 20)
        self.assertFalse(cap.general)
        self.assertEqual(report.accounts[0].extras['spend'], [{'label': 'Bu ay', 'amount': 7.31, 'unit': 'USD'}])
        text = json.dumps(dataclasses.asdict(report), default=str)
        self.assertNotIn('billing@example.com', text)

    def test_deepinfra_owed_and_suspended(self):
        checklist = self.deepinfra_checklist(stripe_balance=3.0, recent=1.0, limit=None, suspended=True,
                                             suspend_reason='overdue-invoices', scoped_credits=[])
        report, _ = self.run_read(deepinfra, {self.DEEPINFRA + 'checklist': checklist,
                                              self.DEEPINFRA + 'usage?from=current': {'months': []}})
        self.assertEqual(self.balances(report), {('Ödenecek tutar', 'USD'): 4.0})
        self.assertIn('askıya', report.accounts[0].note)
        self.assertFalse(report.accounts[0].windows)
        self.assertNotIn('spend', report.accounts[0].extras)

    # Chutes ----------------------------------------------------------------------------

    CHUTES = 'https://api.chutes.ai/users/me'

    def test_chutes_subscription_windows_and_balance(self):
        usage = {'subscription': True, 'custom': False, 'monthly_price': 10.0,
                 'anchor_date': '2026-11-20T08:00:00+00:00', 'effective_date': None, 'updated_at': None,
                 'four_hour': {'usage': 1.25, 'cap': 4.1666, 'remaining': 2.9166, 'reset_at': '2026-12-11T16:00:00+00:00'},
                 'monthly': {'usage': 12.5, 'cap': 50.0, 'remaining': 37.5, 'reset_at': '2026-12-20T08:00:00+00:00'}}
        me = {'username': 'someone', 'user_id': 'u1', 'hotkey': 'hk', 'coldkey': 'ck', 'payment_address': 'pa',
              'permissions_bitmask': 0, 'balance': 7.5, 'netuids': None}
        report, fake = self.run_read(chutes, {self.CHUTES + '/subscription_usage': usage, self.CHUTES: me})
        self.assertEqual([call['url'] for call in fake.calls], [self.CHUTES + '/subscription_usage', self.CHUTES])
        burst = self.window(report, 240)
        self.assertFalse(burst.general)
        self.assertAlmostEqual(burst.remaining, 100 - 100 * 1.25 / 4.1666)
        self.assertEqual(burst.reset, int(datetime(2026, 12, 11, 16, tzinfo=timezone.utc).timestamp()))
        monthly = self.window(report, MONTH)
        self.assertAlmostEqual(monthly.remaining, 75)
        self.assertEqual(self.balances(report), {('Bakiye', 'USD'): 7.5})
        self.assertEqual(report.accounts[0].plan, '10 USD/ay')
        text = json.dumps(dataclasses.asdict(report), default=str)
        for private in ('hk', 'ck', 'pa'):
            self.assertNotIn(f'"{private}"', text)

    def test_chutes_custom_plan_and_no_plan(self):
        custom = {'subscription': True, 'custom': True, 'monthly_price': 20.0,
                  'four_hour': {'usage': 0, 'cap': 8.33, 'remaining': 8.33, 'reset_at': '2026-12-11T16:00:00'},
                  'monthly': {'uncapped': True}}
        report, _ = self.run_read(chutes, {self.CHUTES + '/subscription_usage': custom, self.CHUTES: {'balance': 0}})
        self.assertEqual(len(report.accounts[0].windows), 1)
        self.assertEqual(self.window(report, 240).reset,           # no offset: read as UTC
                         int(datetime(2026, 12, 11, 16, tzinfo=timezone.utc).timestamp()))
        self.assertTrue(report.accounts[0].note)
        report, _ = self.run_read(chutes, {self.CHUTES + '/subscription_usage': {'subscription': False},
                                           self.CHUTES: {'balance': 1.5}})
        self.assertFalse(report.accounts[0].windows)
        self.assertEqual(self.balances(report), {('Bakiye', 'USD'): 1.5})

    # OpenCode Go -------------------------------------------------------------------------

    OPENCODE = 'https://opencode.ai/inference/go/v1/usage'

    def test_opencode_go_documented_example(self):
        answer = {'usage': {'rolling': {'status': 'ok', 'percent': 30, 'resetsAt': '2026-11-21T15:00:00.000Z'},
                            'weekly': {'status': 'rate-limited', 'percent': 100,
                                       'resetsAt': '2026-11-23T00:00:00.000Z'},
                            'monthly': {'status': 'ok', 'percent': 50, 'resetsAt': '2026-12-01T00:00:00.000Z'}}}
        report, fake = self.run_read(opencode_go, {self.OPENCODE: answer})
        self.assertEqual([call['url'] for call in fake.calls], [self.OPENCODE])
        session = self.window(report, 300)
        self.assertEqual((session.kind, session.general), ('session', True))
        self.assertAlmostEqual(session.remaining, 70)
        self.assertEqual(session.reset, int(datetime(2026, 11, 21, 15, tzinfo=timezone.utc).timestamp()))
        self.assertAlmostEqual(self.window(report, 10080).remaining, 0)
        monthly = self.window(report, MONTH)
        self.assertFalse(monthly.general)
        self.assertAlmostEqual(monthly.remaining, 50)
        self.assertIn('haftalık', report.accounts[0].note)

    def test_opencode_go_403_means_no_subscription_and_401_is_rejected(self):
        report, _ = self.run_read(opencode_go, {self.OPENCODE: rejected(403)})
        self.assertFalse(report.accounts[0].windows)
        self.assertIn('Go', report.accounts[0].note)
        error, _ = self.read_error(opencode_go, {self.OPENCODE: rejected(401)})
        self.assertEqual(error.code, 'bad_credentials')
        error, _ = self.read_error(opencode_go, {self.OPENCODE: {'usage': {'weekly': {'percent': 5}}}})
        self.assertEqual(error.detail, 'unexpected response')

    # ClinePass ---------------------------------------------------------------------------

    CLINE = 'https://api.cline.bot/api/v1/users/me/plan/usage-limits'

    def test_clinepass_windows(self):
        answer = {'success': True, 'data': {'limits': [
            {'type': 'five_hour', 'percentUsed': 12.5, 'resetsAt': '2026-07-16T10:20:30Z'},
            {'type': 'experimental_pool', 'percentUsed': 77, 'resetsAt': '2026-07-16T15:00:00Z'},
            {'type': 'weekly', 'percentUsed': 34, 'resetsAt': '2026-07-20T00:00:00Z'},
            {'type': 'monthly', 'percentUsed': 56.75, 'resetsAt': None}]}}
        report, fake = self.run_read(clinepass, {self.CLINE: answer})
        self.assertEqual([call['url'] for call in fake.calls], [self.CLINE])
        self.assertAlmostEqual(self.window(report, 300).remaining, 87.5)
        self.assertEqual(self.window(report, 10080).reset, int(datetime(2026, 7, 20, tzinfo=timezone.utc).timestamp()))
        monthly = self.window(report, MONTH)
        self.assertIsNone(monthly.reset)
        self.assertAlmostEqual(monthly.remaining, 43.25)
        self.assertEqual(len(report.accounts[0].windows), 3)

    def test_clinepass_strict_shapes(self):
        for answer in ({'success': False, 'data': {'limits': []}},
                       {'success': True, 'data': {'limits': [{'type': 'weekly', 'percentUsed': 'forty'}]}},
                       {'success': True, 'data': {'limits': [{'type': 'weekly', 'percentUsed': 4, 'resetsAt': 5}]}}):
            error, _ = self.read_error(clinepass, {self.CLINE: answer})
            self.assertEqual(error.detail, 'unexpected response')
        report, _ = self.run_read(clinepass, {self.CLINE: {'success': True, 'data': {'limits': []}}})
        self.assertTrue(report.accounts[0].note)

    # DevPass -----------------------------------------------------------------------------

    DEVPASS = 'https://api.llmgateway.io/v1/key'

    def devpass_answer(self, **overrides):
        data = {'label': 'Fixture key', 'usage': '31.42', 'limit': None, 'devPlan': 'pro',
                'devPlanCreditsUsed': '25', 'devPlanCreditsLimit': '237', 'devPlanCreditsRemaining': '212.00',
                'devPlanPremiumWeeklyLimit': '35.55', 'devPlanPremiumCreditsUsed': '5.00',
                'devPlanPremiumWeekResetsAt': '2026-10-01T12:00:00.000Z'}
        data.update(overrides)
        return {'data': data}

    def test_devpass_plan_credits_and_weekly_premium(self):
        report, fake = self.run_read(devpass, {self.DEVPASS: self.devpass_answer()})
        self.assertEqual([call['url'] for call in fake.calls], [self.DEVPASS])
        cycle = self.window(report, None)
        self.assertAlmostEqual(cycle.remaining, 100 - 100 * 25 / 237)
        premium = self.window(report, 10080)
        self.assertEqual((premium.general, premium.kind), (False, 'scoped'))
        self.assertAlmostEqual(premium.remaining, 100 - 100 * 5 / 35.55)
        self.assertEqual(premium.reset, int(datetime(2026, 10, 1, 12, tzinfo=timezone.utc).timestamp()))
        self.assertEqual(self.balances(report), {('Plan kredisi kalan', 'USD'): 212.0})
        self.assertEqual(report.accounts[0].plan, 'DevPass Pro')
        self.assertEqual(report.accounts[0].extras['spend'][0]['amount'], 31.42)

    def test_devpass_pay_as_you_go_and_bad_fields(self):
        report, _ = self.run_read(devpass, {self.DEVPASS: {'data': {'usage': '3.5', 'limit': '10', 'devPlan': 'none'}}})
        self.assertFalse(report.accounts[0].windows)
        self.assertEqual(self.balances(report), {('Anahtar limitinden kalan', 'USD'): 6.5})
        for bad in (self.devpass_answer(devPlan='ultra'), self.devpass_answer(devPlanCreditsUsed=25),
                    self.devpass_answer(devPlanPremiumWeekResetsAt='soon')):
            error, _ = self.read_error(devpass, {self.DEVPASS: bad})
            self.assertEqual(error.detail, 'unexpected response')

    # Novita ------------------------------------------------------------------------------

    def test_novita_documented_example_in_ten_thousandths(self):
        url = 'https://api.novita.ai/openapi/v1/billing/balance/detail'
        answer = {'availableBalance': '1000000', 'cashBalance': '800000', 'creditLimit': '200000',
                  'pendingCharges': '0', 'outstandingInvoices': '0'}
        report, fake = self.run_read(novita, {url: answer})
        self.assertEqual([call['url'] for call in fake.calls], [url])
        self.assertEqual(self.balances(report), {('Kullanılabilir bakiye', 'USD'): 100.0,
                                                 ('Yüklenen bakiye', 'USD'): 80.0, ('Kredi limiti', 'USD'): 20.0})
        error, _ = self.read_error(novita, {url: {'cashBalance': '1'}})
        self.assertEqual(error.detail, 'unexpected response')

    # Hyperbolic --------------------------------------------------------------------------

    def test_hyperbolic_cents(self):
        url = 'https://api.hyperbolic.ai/v2/customer/balance'
        report, fake = self.run_read(hyperbolic, {url: {'balanceCents': 4250, 'maxOverdraftCents': 0}})
        self.assertEqual([call['url'] for call in fake.calls], [url])
        self.assertEqual(self.balances(report), {('Kredi bakiyesi', 'USD'): 42.5})
        report, _ = self.run_read(hyperbolic, {url: {'balanceCents': -150, 'maxOverdraftCents': 500}})
        self.assertEqual(self.balances(report), {('Kredi bakiyesi', 'USD'): -1.5, ('Eksi bakiye sınırı', 'USD'): 5.0})
        self.assertTrue(report.accounts[0].note)

    # Featherless -------------------------------------------------------------------------

    FEATHERLESS = 'https://api.featherless.ai'

    def test_featherless_plan_credits_without_admin_key(self):
        plan = {'id': 'feather_request_pricing', 'name': 'Pay-As-You-Go', 'max_context_length': None,
                'max_model_size': None, 'concurrency': 100, 'api_access': True, 'credits': '50.00'}
        report, fake = self.run_read(featherless, {self.FEATHERLESS + '/v1/plan': plan,
                                                   self.FEATHERLESS + '/credits/balance': rejected(403)})
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(self.balances(report), {('Kredi', 'credits'): 50.0})
        self.assertEqual(report.accounts[0].plan, 'Pay-As-You-Go')

    def test_featherless_admin_balance_in_nano_usd(self):
        plan = {'id': 'feather_pro_plus', 'name': 'Feather Chat (formerly Premium)', 'credits': None}
        wallet = {'balance_nano_usd': '42500000000', 'balance_usd': '42.500000000', 'reserved_nano_usd': '12000000',
                  'reserved_usd': '0.012000000', 'available_nano_usd': '42488000000', 'available_usd': '42.488000000',
                  'currency': 'usd'}
        report, _ = self.run_read(featherless, {self.FEATHERLESS + '/v1/plan': plan,
                                                self.FEATHERLESS + '/credits/balance': wallet})
        self.assertEqual(self.balances(report), {('Kullanılabilir bakiye', 'USD'): 42.488,
                                                 ('Ayrılmış (işlemde)', 'USD'): 0.012})

    # NanoGPT -----------------------------------------------------------------------------

    NANO = 'https://api.nano-gpt.com/api'

    def test_nanogpt_balance_post_and_subscription(self):
        usage = {'active': True, 'state': 'active',
                 'limits': {'dailyInputTokens': 1000000, 'weeklyInputTokens': 6000000, 'dailyImages': 10},
                 'dailyInputTokens': {'used': 250000, 'remaining': 750000, 'percentUsed': 0.25,
                                      'resetAt': 1788652800000},
                 'weeklyInputTokens': {'used': 1500000, 'remaining': 4500000, 'percentUsed': 0.25,
                                       'resetAt': 1788739200000},
                 'dailyImages': {'used': 2, 'remaining': 8, 'percentUsed': 0.2, 'resetAt': 1788652800000},
                 'period': {'currentPeriodEnd': '2026-10-05T00:00:00.000Z'}}
        balance = {'usd_balance': '129.46956147', 'nano_balance': '26.71801147',
                   'nanoDepositAddress': 'nano_1gx385nnj7rw67hsksa3pyxwnfr48zu13t35ncjmtnqb9zdebtjhh7ahks34'}
        report, fake = self.run_read(nanogpt, {self.NANO + '/check-balance': balance,
                                               self.NANO + '/subscription/v1/usage': usage})
        self.assertEqual([(call['method'], call['url'], call['body']) for call in fake.calls],
                         [('POST', self.NANO + '/check-balance', None), ('GET', self.NANO + '/subscription/v1/usage', None)])
        self.assertEqual(fake.calls[0]['headers'], {'x-api-key': SECRET})
        self.assertEqual(fake.calls[1]['headers'], {'Authorization': 'Bearer ' + SECRET})
        self.assertEqual(self.balances(report), {('USD bakiye', 'USD'): 129.4696, ('Nano bakiye', 'Nano'): 26.718})
        weekly = self.window(report, 10080)
        self.assertEqual((weekly.general, weekly.kind), (True, 'weekly'))
        self.assertAlmostEqual(weekly.remaining, 75)
        self.assertEqual(weekly.reset, 1788739200)
        self.assertEqual(len([item for item in report.accounts[0].windows if item.minutes == 1440]), 2)
        self.assertNotIn('nano_1gx', json.dumps(dataclasses.asdict(report), default=str))

    def test_nanogpt_degraded_and_inactive_subscription(self):
        balance = {'usd_balance': '0', 'nano_balance': '0'}
        degraded = {'active': True, 'state': 'grace', 'limits': {}, 'dailyInputTokens': None,
                    'weeklyInputTokens': {'used': None, 'remaining': None, 'percentUsed': None, 'resetAt': None,
                                          'degraded': True},
                    'dailyImages': None, 'period': {}}
        report, _ = self.run_read(nanogpt, {self.NANO + '/check-balance': balance,
                                            self.NANO + '/subscription/v1/usage': degraded})
        self.assertFalse(report.accounts[0].windows)
        self.assertTrue(report.accounts[0].note)
        report, _ = self.run_read(nanogpt, {self.NANO + '/check-balance': balance,
                                            self.NANO + '/subscription/v1/usage': {'active': False, 'state': 'inactive'}})
        self.assertFalse(report.accounts[0].windows)
        self.assertEqual(report.accounts[0].plan, '')

    # Requesty ----------------------------------------------------------------------------

    REQUESTY = 'https://api-v2.requesty.ai/v1/manage'

    def test_requesty_key_spend_limit_and_org_balance(self):
        key = {'id': '2b7f2c3e-0000-4000-8000-000000000001', 'name': 'laptop', 'logging': False,
               'monthly_spend': 12.5, 'monthly_limit': 50, 'created_at': '2026-10-01T13:47:23Z',
               'permissions': {'manage': 'read', 'completions': 'write'}}
        report, fake = self.run_read(requesty, {self.REQUESTY + '/apikey/self': key,
                                                self.REQUESTY + '/org': {'name': 'Acme', 'balance': 88.1}})
        self.assertEqual([call['url'] for call in fake.calls], [self.REQUESTY + '/apikey/self', self.REQUESTY + '/org'])
        cap = self.window(report, MONTH)
        self.assertFalse(cap.general)
        self.assertAlmostEqual(cap.remaining, 75)
        self.assertEqual(self.balances(report), {('Anahtar limitinden kalan', 'USD'): 37.5,
                                                 ('Organizasyon bakiyesi', 'USD'): 88.1})

    def test_requesty_unlimited_key_without_manage_permission(self):
        key = {'id': 'x', 'name': 'n', 'logging': True, 'monthly_spend': 3, 'monthly_limit': 0,
               'permissions': {'manage': 'none', 'completions': 'write'}, 'created_at': '2026-10-01T13:47:23Z'}
        report, fake = self.run_read(requesty, {self.REQUESTY + '/apikey/self': key})
        self.assertEqual(len(fake.calls), 1)                  # no org call without manage permission
        self.assertFalse(report.accounts[0].windows)
        self.assertEqual(report.accounts[0].extras['spend'], [{'label': 'Bu ay', 'amount': 3.0, 'unit': 'USD'}])

    # AIHubMix ----------------------------------------------------------------------------

    def test_aihubmix_documented_example(self):
        url = 'https://aihubmix.com/api/user/self'
        answer = {'data': {'username': 'your_name', 'display_name': 'your_name', 'role': 1, 'status': 1,
                           'email': 'you@example.com', 'quota': 29071257, 'used_quota': 286403484,
                           'request_count': 614422, 'group': 'default', 'aff_code': 'XXXX', 'notify': True,
                           'quota_remind_threshold': 10000000, 'notify_email': 'you@example.com', 'ext': ''},
                  'message': '', 'success': True}
        report, fake = self.run_read(aihubmix, {url: answer})
        self.assertEqual([(call['method'], call['url']) for call in fake.calls], [('GET', url)])
        self.assertEqual(self.balances(report), {('Bakiye', 'USD'): 58.1425})
        self.assertEqual(report.accounts[0].extras['spend'][0]['amount'], 572.807)
        self.assertNotIn('you@example.com', json.dumps(dataclasses.asdict(report), default=str))
        error, _ = self.read_error(aihubmix, {url: {'success': False, 'message': 'token invalid', 'data': None}})
        self.assertEqual(error.detail, 'unexpected response')

    # ZenMux ------------------------------------------------------------------------------

    def test_zenmux_documented_sample(self):
        url = 'https://zenmux.ai/api/v1/management/subscription/detail'
        answer = {'success': True, 'data': {
            'plan': {'tier': 'ultra', 'amount_usd': 200, 'interval': 'month', 'expires_at': '2026-04-12T08:26:56.000Z'},
            'currency': 'usd', 'base_usd_per_flow': 0.03283, 'effective_usd_per_flow': 0.03283,
            'account_status': 'healthy',
            'quota_5_hour': {'usage_percentage': 0.0715, 'resets_at': '2026-03-24T08:35:09.000Z', 'remaining_resets': 1,
                             'max_flows': 800, 'used_flows': 57.2, 'remaining_flows': 742.8, 'used_value_usd': 1.88,
                             'max_value_usd': 26.27},
            'quota_7_day': {'usage_percentage': 0.0673, 'resets_at': '2026-03-26T02:15:05.000Z', 'max_flows': 6182,
                            'used_flows': 416.11, 'remaining_flows': 5765.89, 'used_value_usd': 13.66,
                            'max_value_usd': 202.99},
            'quota_monthly': {'max_flows': 34560, 'max_value_usd': 1134.33}}}
        report, fake = self.run_read(zenmux, {url: answer})
        self.assertEqual([call['url'] for call in fake.calls], [url])
        session = self.window(report, 300)
        self.assertEqual((session.general, session.kind), (True, 'session'))
        self.assertAlmostEqual(session.remaining, 92.85)
        self.assertEqual(session.reset, int(datetime(2026, 3, 24, 8, 35, 9, tzinfo=timezone.utc).timestamp()))
        self.assertAlmostEqual(self.window(report, 10080).remaining, 93.27)
        self.assertEqual(report.accounts[0].plan, 'ZenMux Ultra')
        self.assertEqual(report.accounts[0].note, '')
        answer['data']['account_status'] = 'suspended'
        answer['data']['quota_5_hour']['resets_at'] = None
        report, _ = self.run_read(zenmux, {url: answer})
        self.assertIsNone(self.window(report, 300).reset)
        self.assertIn('askıya', report.accounts[0].note)
        error, _ = self.read_error(zenmux, {url: {'success': True, 'data': {'plan': {}, 'quota_5_hour': {}}}})
        self.assertEqual(error.detail, 'unexpected response')


if __name__ == '__main__':
    unittest.main()
