"""Spend and balance readers added in the second key sweep, against responses shaped like the vendors' documented
examples (docs URLs are in each module's docstring).

No test reaches the network: request_json is patched in each module with a fake that enforces the same host pin as
the real one, or the real request_json runs against a patched opener. The clock is pinned through _spend.now.
"""

import dataclasses
import io
import json
import unittest
import urllib.error
from datetime import datetime
from email.message import Message
from unittest.mock import patch
from urllib.parse import urlsplit

from ai_usage import quota
from ai_usage.limits import LimitError
from ai_usage.model import Report
from ai_usage.quota import MONTH, providers, request_json
from ai_usage.quota import (_spend, anthropic_admin, fireworks, huggingface, mistral, openai_admin,
                            perplexity_enterprise, together)

SECRET = 'sk-SECRET-5f2e9a1c'
MODULES = (anthropic_admin, openai_admin, mistral, together, fireworks, huggingface, perplexity_enterprise)
HOSTS = {'anthropic_admin': {'api.anthropic.com'}, 'openai_admin': {'api.openai.com'}, 'mistral': {'api.mistral.ai'},
         'together': {'api.together.ai'}, 'fireworks': {'api.fireworks.ai'}, 'huggingface': {'huggingface.co'},
         'perplexity_enterprise': {'api.perplexity.ai'}}
ADMIN = {'anthropic_admin', 'openai_admin'}
OPTIONS = {'fireworks': {'account_id': 'acme'}}


def at(text):
    return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()


NOW = at('2026-12-11T15:30:00Z')
MONTH_START = int(at('2026-12-01T00:00:00Z'))
TODAY = int(at('2026-12-11T00:00:00Z'))


class Fake:
    """Stands in for request_json: the same host pin, a record of every call, answers by URL ('*' for any)."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, provider, method, url, headers=None, body=None, **kwargs):
        parts = urlsplit(url)
        assert parts.scheme == 'https' and parts.hostname in provider.hosts, url
        assert method == 'GET', method
        self.calls.append({'method': method, 'url': url, 'headers': dict(headers or {})})
        if url not in self.routes and '*' not in self.routes:
            raise AssertionError('unexpected request ' + url)
        answer = self.routes.get(url, self.routes.get('*'))
        if isinstance(answer, Exception):
            raise answer
        return json.loads(json.dumps(answer))      # a fresh copy, as from the wire


class SpendReaderTests(unittest.TestCase):
    def run_read(self, module, routes, options=None, secret=SECRET, now=NOW):
        fake = Fake(routes)
        with patch.object(module, 'request_json', fake), patch.object(_spend, 'now', return_value=now):
            report = module.read(secret, {'id': 'conn-1', **(options or {})})
        self.assertIsInstance(report, Report)
        self.assertNotIn(secret, json.dumps(dataclasses.asdict(report), default=str, ensure_ascii=False))
        for call in fake.calls:
            self.assertIn(urlsplit(call['url']).hostname, module.PROVIDER.hosts)
            self.assertNotIn(secret, call['url'])
            self.assertIn(secret, json.dumps(call['headers']))
        return report, fake

    def read_error(self, module, routes, options=None, secret=SECRET, now=NOW):
        fake = Fake(routes)
        with patch.object(module, 'request_json', fake), patch.object(_spend, 'now', return_value=now), \
                self.assertRaises(LimitError) as caught:
            module.read(secret, {'id': 'conn-1', **(options or {})})
        self.assertNotIn(secret, str(caught.exception.detail))
        self.assertNotIn(secret, str(caught.exception))
        return caught.exception, fake

    def spend(self, report):
        return [(item['label'], item['amount'], item['unit']) for item in report.accounts[0].extras.get('spend', [])]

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
            self.assertEqual(bool(provider.extra.get('admin')), provider.id in ADMIN)
        self.assertNotIn('_spend', found)

    def test_real_request_json_refuses_other_hosts_and_plain_http(self):
        for module, url in ((anthropic_admin, 'https://evil.example/v1/organizations/analytics/cost'),
                            (openai_admin, 'http://api.openai.com/v1/organization/costs'),
                            (huggingface, 'https://user:pw@huggingface.co/api/settings/billing/credits')):
            with self.assertRaises(LimitError) as caught:
                request_json(module.PROVIDER, 'GET', url, {'Authorization': 'Bearer ' + SECRET})
            self.assertEqual(caught.exception.code, 'unsupported')

    def test_rejected_key_is_bad_credentials_through_the_real_request_json(self):
        for status in (401, 403):
            for module in MODULES:
                def refuse(request, timeout=None):
                    raise urllib.error.HTTPError(request.full_url, status, 'Unauthorized', Message(), io.BytesIO(b'{}'))
                with patch.object(quota._OPENER, 'open', side_effect=refuse), \
                        patch.object(_spend, 'now', return_value=NOW), self.assertRaises(LimitError) as caught:
                    module.read(SECRET, {'id': 'c', **OPTIONS.get(module.PROVIDER.id, {})})
                self.assertEqual(caught.exception.code, 'bad_credentials', module.__name__)
                self.assertNotIn(SECRET, str(caught.exception.detail))

    def test_keys_with_spaces_or_control_characters_never_leave(self):
        for module in MODULES:
            for secret in ('', '   ', 'abc def', 'abc\ndef'):
                fake = Fake({'*': {}})
                with patch.object(module, 'request_json', fake), patch.object(_spend, 'now', return_value=NOW), \
                        self.assertRaises(LimitError) as caught:
                    module.read(secret, {'id': 'c', **OPTIONS.get(module.PROVIDER.id, {})})
                self.assertEqual(caught.exception.code, 'bad_credentials')
                self.assertEqual(fake.calls, [])

    def test_unexpected_shapes_raise_limit_error_only(self):
        junk = ([], None, 'text', 7, {'data': None}, {'data': 'x'}, {'data': [None]}, {'data': [{'cost': None}]},
                {'data': [{'cost': {'amount': 'abc'}}]}, {'data': [{'results': 'x', 'start_time': 1}]},
                {'data': [{'results': [{'amount': {'value': 'x', 'currency': 'usd'}}], 'start_time': 1}]},
                {'data': [{'line_items': [{'cost': 'NaN'}]}]}, {'data': [{'count': '5'}]}, {'data': [{'count': -1}]},
                {'vibe_budget': 'x'}, {'vibe_budget': {'usage_percentage': 'x', 'initial_budget': 1}},
                {'lineItems': 'x'}, {'lineItems': [{'totalCost': {'units': 'x'}}]},
                {'lineItems': [{'totalCost': {'units': '1', 'nanos': 10**10}}]}, {'usageBuckets': 'x'},
                {'balances': 'x'}, {'balanceUsd': '5', 'balances': []}, {'balanceUsd': 1, 'balances': [{'type': 'x'}]},
                {'balanceUsd': 1, 'billingMode': [], 'balances': []},
                {'balanceUsd': 1, 'billingMode': 'prepaid', 'balances': [{'type': [], 'balanceUsd': 1}]},
                {'balanceUsd': 1, 'billingMode': {}, 'balances': [{'type': {}, 'balanceUsd': 1}]},
                {'lineItems': [{'totalCost': {'units': '1', 'currencyCode': []}}]},
                {'data': [{'results': [{'amount': {'value': 1, 'currency': []}}], 'start_time': 1}]},
                {'data': [{'cost': {'amount': '1e400'}}]}, {'data': [{'cost': {'amount': 10**400}}]})
        for module in MODULES:
            for answer in junk:
                with self.subTest(module=module.__name__, answer=answer):
                    fake = Fake({'*': answer})
                    with patch.object(module, 'request_json', fake), patch.object(_spend, 'now', return_value=NOW):
                        try:
                            report = module.read(SECRET, {'id': 'c', **OPTIONS.get(module.PROVIDER.id, {})})
                        except LimitError as error:
                            self.assertIn(error.code, ('http', 'unsupported'))
                        else:
                            self.assertIsInstance(report, Report)

    # Anthropic -------------------------------------------------------------------------

    ANTHROPIC = 'https://api.anthropic.com/v1/organizations/analytics/cost?starting_at='

    def cost(self, cents, refreshed='2026-12-11T12:02:11Z'):
        return {'data': [{'starting_at': '2026-12-01T00:00:00Z', 'ending_at': '2026-12-11T15:00:00Z', 'group': {},
                          'cost': {'currency': 'USD', 'amount': cents, 'list_amount': cents, 'requests': 128}}],
                'data_refreshed_at': refreshed, 'has_more': False, 'next_page': None}

    def test_anthropic_month_and_today(self):
        routes = {self.ANTHROPIC + '2026-12-01T00:00:00Z': self.cost('41280.000000'),
                  self.ANTHROPIC + '2026-12-11T00:00:00Z': self.cost('1234.500000')}
        report, fake = self.run_read(anthropic_admin, routes)
        self.assertEqual([call['url'] for call in fake.calls], list(routes))
        headers = fake.calls[0]['headers']
        self.assertEqual(headers['x-api-key'], SECRET)
        self.assertEqual(headers['anthropic-beta'], 'analytics-usage-cost-2026-08-24')
        self.assertEqual(headers['anthropic-version'], '2026-10-21')
        self.assertNotIn('Authorization', headers)
        self.assertEqual(self.spend(report), [('Bu ay', 412.8, 'USD'), ('Bugün (UTC)', 12.345, 'USD')])
        self.assertIn('12:02', report.accounts[0].note)
        self.assertFalse(report.accounts[0].windows)

    def test_anthropic_empty_answers(self):
        no_export = {'data': [], 'data_refreshed_at': None, 'has_more': False, 'next_page': None}
        report, _ = self.run_read(anthropic_admin, {'*': no_export})
        self.assertEqual(self.spend(report), [])
        self.assertIn('henüz yok', report.accounts[0].note)
        nothing_spent = {'data': [], 'data_refreshed_at': '2026-12-11T12:00:00Z', 'has_more': False}
        report, _ = self.run_read(anthropic_admin, {'*': nothing_spent})
        self.assertEqual(self.spend(report), [('Bu ay', 0.0, 'USD'), ('Bugün (UTC)', 0.0, 'USD')])

    def test_anthropic_clock_edges(self):
        # the first half hour of a day: the today range would be empty, so only the month is asked
        report, fake = self.run_read(anthropic_admin, {'*': self.cost('100')}, now=at('2026-12-11T00:30:00Z'))
        self.assertEqual([call['url'] for call in fake.calls], [self.ANTHROPIC + '2026-12-01T00:00:00Z'])
        self.assertEqual(self.spend(report), [('Bu ay', 1.0, 'USD')])
        # the first of the month: today is the month, one request
        report, fake = self.run_read(anthropic_admin, {'*': self.cost('250')}, now=at('2026-12-01T10:00:00Z'))
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(self.spend(report), [('Bu ay', 2.5, 'USD'), ('Bugün (UTC)', 2.5, 'USD')])
        # the first hour of the month: nothing to ask yet
        report, fake = self.run_read(anthropic_admin, {'*': self.cost('250')}, now=at('2026-12-01T00:30:00Z'))
        self.assertEqual(fake.calls, [])
        self.assertEqual(self.spend(report), [])

    def test_anthropic_only_the_today_request_is_optional(self):
        routes = {self.ANTHROPIC + '2026-12-01T00:00:00Z': self.cost('500'),
                  self.ANTHROPIC + '2026-12-11T00:00:00Z': LimitError('http', '500')}
        report, _ = self.run_read(anthropic_admin, routes)
        self.assertEqual(self.spend(report), [('Bu ay', 5.0, 'USD')])
        error, fake = self.read_error(anthropic_admin, {'*': LimitError('bad_credentials', '401')})
        self.assertEqual(error.code, 'bad_credentials')
        self.assertEqual(len(fake.calls), 1)
        error, _ = self.read_error(anthropic_admin, {'*': {'data': [{'cost': {'amount': '5', 'currency': 'EUR'}}],
                                                           'data_refreshed_at': None}})
        self.assertEqual(error.code, 'http')

    # OpenAI ----------------------------------------------------------------------------

    OPENAI_COSTS = f'https://api.openai.com/v1/organization/costs?start_time={MONTH_START}&limit=31'
    OPENAI_LIMIT = 'https://api.openai.com/v1/organization/spend_limit'

    def bucket(self, start, *values, currency='usd'):
        return {'object': 'bucket', 'start_time': start, 'end_time': start + 86400,
                'results': [{'object': 'organization.costs.result', 'amount': {'value': value, 'currency': currency},
                             'line_item': None, 'project_id': None} for value in values]}

    def test_openai_month_today_and_spend_limit(self):
        costs = {'object': 'page', 'data': [self.bucket(MONTH_START, 0.06, 1.5), self.bucket(MONTH_START + 86400),
                                            self.bucket(TODAY, 2.25)], 'has_more': False, 'next_page': None}
        limit = {'object': 'organization.spend_limit', 'threshold_amount': 10000, 'currency': 'USD', 'interval': 'month',
                 'enforcement': {'status': 'enforcing'}}
        report, fake = self.run_read(openai_admin, {self.OPENAI_COSTS: costs, self.OPENAI_LIMIT: limit})
        self.assertEqual([call['url'] for call in fake.calls], [self.OPENAI_COSTS, self.OPENAI_LIMIT])
        self.assertEqual(fake.calls[0]['headers']['Authorization'], 'Bearer ' + SECRET)
        self.assertEqual(self.spend(report), [('Bu ay', 3.81, 'USD'), ('Bugün (UTC)', 2.25, 'USD')])
        window = report.accounts[0].windows[0]
        self.assertEqual(window.minutes, MONTH)
        self.assertFalse(window.general)
        self.assertIsNone(window.reset)
        self.assertAlmostEqual(window.remaining, 100 - 3.81)
        self.assertEqual(self.balances(report), {('Harcama limitinden kalan', 'USD'): 96.19})

    def test_openai_without_today_bucket_limit_or_complete_list(self):
        costs = {'object': 'page', 'data': [self.bucket(MONTH_START, 4)], 'has_more': False, 'next_page': None}
        report, _ = self.run_read(openai_admin, {self.OPENAI_COSTS: costs,
                                                 self.OPENAI_LIMIT: LimitError('http', '404')})
        self.assertEqual(self.spend(report), [('Bu ay', 4.0, 'USD')])
        self.assertFalse(report.accounts[0].windows)
        self.assertIn('limiti yok', report.accounts[0].note)
        empty = {'object': 'page', 'data': [], 'has_more': False, 'next_page': None}
        report, _ = self.run_read(openai_admin, {self.OPENAI_COSTS: empty, self.OPENAI_LIMIT: {}})
        self.assertEqual(self.spend(report), [('Bu ay', 0.0, 'USD')])
        partial = {'object': 'page', 'data': [self.bucket(TODAY, 1)], 'has_more': True, 'next_page': 'page_2'}
        report, _ = self.run_read(openai_admin, {self.OPENAI_COSTS: partial, self.OPENAI_LIMIT: {
            'threshold_amount': 500, 'interval': 'month', 'currency': 'USD'}})
        self.assertEqual(self.spend(report), [('Bugün (UTC)', 1.0, 'USD')])
        self.assertIn('eksik', report.accounts[0].note)
        self.assertFalse(report.accounts[0].windows)            # a partial sum is not held against the limit
        error, fake = self.read_error(openai_admin, {self.OPENAI_COSTS: LimitError('bad_credentials', '401')})
        self.assertEqual(error.code, 'bad_credentials')
        self.assertEqual(len(fake.calls), 1)

    # Mistral ---------------------------------------------------------------------------

    MISTRAL = 'https://api.mistral.ai/v1/billing/'

    def test_mistral_budgets_as_documented_with_strings(self):
        budget = {'api_budget': {'initial_budget': '300', 'reset_at': '2027-01-01T00:00:00Z', 'usage_percentage': '42.5'},
                  'vibe_budget': {'initial_budget': '300', 'reset_at': '2027-01-01T00:00:00Z', 'usage_percentage': '10',
                                  'currency': 'EUR'}}
        plan = {'enterprise': 'false', 'payg_enabled': 'false', 'plan_name': 'INDIVIDUAL', 'vibe_payg_enabled': 'false'}
        report, fake = self.run_read(mistral, {self.MISTRAL + 'budget': budget, self.MISTRAL + 'subscription': plan})
        self.assertEqual([call['headers'] for call in fake.calls],
                         [{'x-api-key': SECRET, 'Authorization': 'Bearer ' + SECRET}] * 2)
        first = report.accounts[0]
        self.assertEqual([(w.label, w.minutes, w.general, w.reset) for w in first.windows],
                         [('API bütçesi', MONTH, False, int(at('2027-01-01T00:00:00Z'))),
                          ('Vibe bütçesi', MONTH, False, int(at('2027-01-01T00:00:00Z')))])
        self.assertAlmostEqual(first.windows[0].remaining, 57.5)
        self.assertEqual(self.balances(report), {('Vibe bütçesinden kalan', 'EUR'): 270.0})
        self.assertEqual(first.plan, 'Individual')

    def test_mistral_schema_numbers_missing_api_budget_and_no_budget(self):
        budget = {'vibe_budget': {'initial_budget': 20.0, 'reset_at': '2027-01-01T00:00:00Z', 'usage_percentage': 150,
                                  'currency': 'USD', 'payg_enabled': True}}
        report, _ = self.run_read(mistral, {self.MISTRAL + 'budget': budget,
                                            self.MISTRAL + 'subscription': LimitError('http', '500')})
        self.assertEqual(len(report.accounts[0].windows), 1)
        self.assertEqual(report.accounts[0].windows[0].remaining, 0)
        self.assertEqual(self.balances(report), {('Vibe bütçesinden kalan', 'USD'): 0.0})
        self.assertEqual(report.accounts[0].plan, '')
        none = {'vibe_budget': {'initial_budget': 0, 'reset_at': '2027-01-01T00:00:00Z', 'usage_percentage': 0}}
        report, _ = self.run_read(mistral, {self.MISTRAL + 'budget': none, self.MISTRAL + 'subscription': {}})
        self.assertFalse(report.accounts[0].windows)
        self.assertIn('bütçe yok', report.accounts[0].note)
        error, _ = self.read_error(mistral, {self.MISTRAL + 'budget': {}})
        self.assertEqual(error.code, 'http')

    # Together --------------------------------------------------------------------------

    TOGETHER = 'https://api.together.ai/v1/billing/usage?month=2026-12&granularity=day&limit=31'

    def test_together_month_through_yesterday(self):
        answer = {'object': 'list', 'organization_id': 'org-1', 'billing_period': '2026-12',
                  'earliest_window_start': '2026-12-01T00:00:00Z', 'latest_window_end': '2026-12-11T00:00:00Z',
                  'currency': 'USD', 'next_cursor': None, 'data': [
                      {'date': '2026-12-01', 'start_time': '2026-12-01T00:00:00Z', 'end_time': '2026-12-02T00:00:00Z',
                       'line_items': [{'type': 'usage', 'product_name': 'Serverless Inference - Input Tokens',
                                       'quantity': '1000', 'unit_price': '0.0000008', 'cost': '0.0008',
                                       'pricing_dimensions': {}, 'attributes': {}, 'applied_credit': {'type': 'PREPAID'}},
                                      {'type': 'fixed', 'product_name': 'Reservation', 'cost': '12.50',
                                       'pricing_dimensions': {}, 'attributes': {}, 'prorated': True}]},
                      {'date': '2026-12-02', 'start_time': '2026-12-02T00:00:00Z', 'end_time': '2026-12-03T00:00:00Z',
                       'line_items': []}]}
        report, fake = self.run_read(together, {self.TOGETHER + '&organization_id=org%2F1%26x': answer},
                                     {'organization_id': ' org/1&x '})
        self.assertEqual(fake.calls[0]['headers']['Authorization'], 'Bearer ' + SECRET)
        self.assertEqual(self.spend(report), [('Bu ay (düne kadar)', 12.5008, 'USD')])
        empty = {'object': 'list', 'currency': 'USD', 'earliest_window_start': None, 'latest_window_end': None,
                 'data': [], 'next_cursor': None}
        report, _ = self.run_read(together, {self.TOGETHER: empty})
        self.assertEqual(self.spend(report), [('Bu ay (düne kadar)', 0.0, 'USD')])
        report, _ = self.run_read(together, {self.TOGETHER: {**empty, 'next_cursor': 'abc'}})
        self.assertEqual(self.spend(report), [])
        self.assertIn('eksik', report.accounts[0].note)

    def test_together_not_enabled_and_rejected(self):
        error, _ = self.read_error(together, {self.TOGETHER: LimitError('http', '404')})
        self.assertEqual(error.code, 'unsupported')
        error, _ = self.read_error(together, {self.TOGETHER: LimitError('bad_credentials', '401')})
        self.assertEqual(error.code, 'bad_credentials')

    # Fireworks -------------------------------------------------------------------------

    def fireworks_urls(self, start, end, account='acme'):
        root = f'https://api.fireworks.ai/v1/accounts/{account}'
        return (f'{root}/billing/summary?startTime={start}&endTime={end}&granularity=DAILY',
                f'{root}/quotas/monthly-spend-usd')

    def money(self, units, nanos=0):
        return {'currencyCode': 'USD', 'units': units, 'nanos': nanos}

    def test_fireworks_month_today_and_spend_limit(self):
        summary, quota_url = self.fireworks_urls('2026-12-01T00:00:00Z', '2027-01-01T00:00:00Z')
        answer = {'lineItems': [{'category': 'Text Completion', 'totalCost': self.money('12', 500000000),
                                 'series': 'SERVERLESS'},
                                {'category': 'Dedicated', 'totalCost': self.money('3')}],
                  'usageBuckets': [{'startTime': '2026-12-10T00:00:00Z', 'endTime': '2026-12-11T00:00:00Z',
                                    'lineItems': [{'totalCost': self.money('10')}]},
                                   {'startTime': '2026-12-11T00:00:00Z', 'endTime': '2026-12-12T00:00:00Z',
                                    'lineItems': [{'totalCost': self.money('5', 500000000)}]}]}
        quota_answer = {'name': 'accounts/acme/quotas/monthly-spend-usd', 'value': '200', 'maxValue': '1000',
                        'usage': 15.5, 'updateTime': '2026-12-11T15:00:00Z'}
        report, fake = self.run_read(fireworks, {summary: answer, quota_url: quota_answer}, {'account_id': 'acme'})
        self.assertEqual([call['url'] for call in fake.calls], [summary, quota_url])
        self.assertEqual(self.spend(report), [('Bu ay', 15.5, 'USD'), ('Bugün (UTC)', 5.5, 'USD')])
        window = report.accounts[0].windows[0]
        self.assertEqual((window.minutes, window.general, window.reset), (MONTH, False, None))
        self.assertAlmostEqual(window.remaining, 100 - 7.75)
        self.assertEqual(self.balances(report), {('Harcama limitinden kalan', 'USD'): 184.5})

    def test_fireworks_year_rollover_omitted_fields_and_optional_quota(self):
        summary, quota_url = self.fireworks_urls('2026-12-01T00:00:00Z', '2027-01-01T00:00:00Z')
        report, fake = self.run_read(fireworks, {summary: {}, quota_url: LimitError('http', '404')},
                                     {'account_id': 'acme'}, now=at('2026-12-31T23:59:00Z'))
        self.assertEqual(self.spend(report), [('Bu ay', 0.0, 'USD')])
        self.assertFalse(report.accounts[0].windows)
        summary, quota_url = self.fireworks_urls('2027-01-01T00:00:00Z', '2027-02-01T00:00:00Z')
        answer = {'lineItems': [{'totalCost': {'nanos': 250000000}}],
                  'usageBuckets': [{'startTime': '2027-01-01T00:00:00Z'}]}
        report, _ = self.run_read(fireworks, {summary: answer, quota_url: {'value': '0'}}, {'account_id': 'acme'},
                                  now=at('2027-01-01T08:00:00Z'))
        self.assertEqual(self.spend(report), [('Bu ay', 0.25, 'USD'), ('Bugün (UTC)', 0.0, 'USD')])
        self.assertFalse(report.accounts[0].windows)
        self.assertIn('limiti okunamadı', report.accounts[0].note)
        # no range totals at the top: the month is the sum of the daily buckets, not a false zero
        answer = {'usageBuckets': [{'startTime': '2027-01-01T00:00:00Z', 'lineItems': [{'totalCost': self.money('2')}]},
                                   {'startTime': '2027-01-02T00:00:00Z', 'lineItems': [{'totalCost': self.money('3')}]}]}
        report, _ = self.run_read(fireworks, {summary: {**answer, 'lineItems': []}, quota_url: {}},
                                  {'account_id': 'acme'}, now=at('2027-01-02T08:00:00Z'))
        self.assertEqual(self.spend(report), [('Bu ay', 5.0, 'USD'), ('Bugün (UTC)', 3.0, 'USD')])
        error, fake = self.read_error(fireworks, {'*': LimitError('bad_credentials', '401')}, {'account_id': 'acme'})
        self.assertEqual(error.code, 'bad_credentials')
        self.assertEqual(len(fake.calls), 1)

    def test_fireworks_needs_a_safe_account_id(self):
        for value in (None, '', '  ', '..', 'a/b'):
            error, fake = self.read_error(fireworks, {'*': {}}, {'account_id': value})
            self.assertEqual(error.code, 'unsupported')
            self.assertEqual(fake.calls, [])
        summary, quota_url = self.fireworks_urls('2026-12-01T00:00:00Z', '2027-01-01T00:00:00Z', 'my%20acct%3F')
        _, fake = self.run_read(fireworks, {summary: {}, quota_url: {}}, {'account_id': 'my acct?'})
        self.assertEqual(len(fake.calls), 2)

    # Hugging Face ----------------------------------------------------------------------

    HF_USER = 'https://huggingface.co/api/settings/billing/credits'

    def test_huggingface_user_credits(self):
        answer = {'balanceUsd': 11.5, 'billingMode': 'prepaid', 'balances': [
            {'name': 'PRO monthly credits', 'type': 'included', 'balanceUsd': 1.5, 'expiresAt': '2027-01-01T00:00:00Z'},
            {'type': 'purchased', 'balanceUsd': 10},
            {'type': 'granted', 'balanceUsd': 0}]}
        report, fake = self.run_read(huggingface, {self.HF_USER: answer})
        self.assertEqual(fake.calls[0]['headers']['Authorization'], 'Bearer ' + SECRET)
        self.assertEqual(self.balances(report), {('Kredi bakiyesi', 'USD'): 11.5,
                                                 ('Aylık dahil kredi · PRO monthly credits', 'USD'): 1.5,
                                                 ('Satın alınan kredi', 'USD'): 10.0})
        self.assertEqual(report.accounts[0].plan, 'Ön ödemeli')
        report, _ = self.run_read(huggingface, {self.HF_USER: {'balanceUsd': -2.25, 'billingMode': 'postpaid',
                                                               'balances': []}})
        self.assertEqual(self.balances(report), {('Kredi bakiyesi', 'USD'): -2.25})

    def test_huggingface_organization(self):
        url = 'https://huggingface.co/api/organizations/my%20org/billing/credits'
        report, fake = self.run_read(huggingface, {url: {'balanceUsd': 0, 'billingMode': 'postpaid', 'balances': []}},
                                     {'organization': ' my org '})
        self.assertEqual(report.accounts[0].name, 'my org')
        self.assertEqual(report.accounts[0].plan, 'Sonradan ödemeli')
        for value in ('..', 'a/b'):
            error, fake = self.read_error(huggingface, {'*': {}}, {'organization': value})
            self.assertEqual(error.code, 'unsupported')
            self.assertEqual(fake.calls, [])

    # Perplexity Enterprise -------------------------------------------------------------

    PPLX = 'https://api.perplexity.ai/v1/analytics/computer/usage?dataset=credit_usage'

    def series(self, *counts, start=MONTH_START, step=86400):
        return {'categories': ['Model'], 'has_more': False, 'next_page': None,
                'data': [{'start_time': start + i * step, 'end_time': start + (i + 1) * step, 'count': count,
                          'by_categories': {'Model': []}} for i, count in enumerate(counts)]}

    def test_perplexity_month_and_today(self):
        days = f'{self.PPLX}&bucket_width=1d&limit=31&start_time={MONTH_START}'
        hours = f'{self.PPLX}&bucket_width=1h&limit=24&start_time={TODAY}'
        report, fake = self.run_read(perplexity_enterprise, {days: self.series(350, 0, 120),
                                                             hours: self.series(5, 7, start=TODAY, step=3600)})
        self.assertEqual([call['url'] for call in fake.calls], [days, hours])
        self.assertEqual(fake.calls[0]['headers']['Authorization'], 'Bearer ' + SECRET)
        self.assertEqual(self.spend(report), [('Bu ay', 482.0, 'credits'), ('Bugün (UTC)', 12.0, 'credits')])
        # today's hours failing (rate limited) still shows the days
        report, _ = self.run_read(perplexity_enterprise, {days: self.series(350), hours: LimitError('http', '429')})
        self.assertEqual(self.spend(report), [('Bu ay (düne kadar)', 350.0, 'credits')])

    def test_perplexity_clock_edges_and_disabled_api(self):
        hours = f'{self.PPLX}&bucket_width=1h&limit=24&start_time={MONTH_START}'
        report, fake = self.run_read(perplexity_enterprise, {hours: self.series(3, start=MONTH_START, step=3600)},
                                     now=at('2026-12-01T05:00:00Z'))
        self.assertEqual([call['url'] for call in fake.calls], [hours])
        self.assertEqual(self.spend(report), [('Bu ay', 3.0, 'credits'), ('Bugün (UTC)', 3.0, 'credits')])
        days = f'{self.PPLX}&bucket_width=1d&limit=31&start_time={MONTH_START}'
        report, fake = self.run_read(perplexity_enterprise, {days: self.series(9)}, now=at('2026-12-11T00:20:00Z'))
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(self.spend(report), [('Bu ay (düne kadar)', 9.0, 'credits')])
        error, _ = self.read_error(perplexity_enterprise, {'*': LimitError('http', '404')})
        self.assertEqual(error.code, 'unsupported')
        error, _ = self.read_error(perplexity_enterprise, {'*': LimitError('bad_credentials', '401')})
        self.assertEqual(error.code, 'bad_credentials')

    # helpers ---------------------------------------------------------------------------

    def test_utc_bounds_and_money(self):
        current, month, today, following = _spend.utc_bounds(at('2026-12-31T23:59:59Z'))
        self.assertEqual((month.isoformat(), today.isoformat(), following.isoformat()),
                         ('2026-12-01T00:00:00+00:00', '2026-12-31T00:00:00+00:00', '2027-01-01T00:00:00+00:00'))
        self.assertEqual(_spend.utc_bounds(at('2027-02-10T03:00:00Z'))[3].isoformat(), '2027-03-01T00:00:00+00:00')
        for good, value in (('12.5', 12.5), (' -3 ', -3.0), (7, 7.0), (0.25, 0.25)):
            self.assertEqual(_spend.money(good), value)
        for bad in ('1e3', 'NaN', 'inf', '', '1.', '١٢', '12\n5', True, None, [], 10**400, float('nan'), '9' * 400):
            self.assertIsNone(_spend.money(bad), bad)


if __name__ == '__main__':
    unittest.main()
