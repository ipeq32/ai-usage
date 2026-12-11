"""API-key balance readers for Chinese/Asian platforms (SiliconFlow, StepFun), against the documented examples.

No test reaches the network: request_json is patched in each module with a fake that enforces the same host
pin as the real one and records every call; the end-to-end 401 test patches the shared opener.
"""

import dataclasses
import io
import json
import unittest
import urllib.error
from unittest.mock import patch
from urllib.parse import urlsplit

from ai_usage import quota as quota_pkg
from ai_usage.limits import LimitError
from ai_usage.model import Report
from ai_usage.quota import providers, request_json
from ai_usage.quota import siliconflow, stepfun

SECRET = 'sk-SECRET-china-4b1d93'
MODULES = (siliconflow, stepfun)
HOSTS = {'siliconflow': {'api.siliconflow.com'}, 'stepfun': {'api.stepfun.com', 'api.stepfun.ai'}}

# SiliconFlow docs example, https://docs.siliconflow.com/en/api-reference/userinfo/get-user-info (2026-12-11)
SILICONFLOW_URL = 'https://api.siliconflow.com/v1/user/info'
SILICONFLOW_DOC = {'code': 20000, 'message': 'OK', 'status': True, 'data': {
    'id': 'userid', 'name': 'username', 'image': 'user_avatar_image_url', 'email': 'user_email_address',
    'isAdmin': False, 'balance': '0.88', 'status': 'normal', 'introduction': '', 'role': '',
    'chargeBalance': '88.00', 'totalBalance': '88.88'}}
# StepFun docs example, https://platform.stepfun.com/docs/zh/api-reference/accounts/get (2026-12-11)
STEPFUN_DOC = {'object': 'account', 'type': 'prepaid', 'balance': 0.00, 'total_cash_balance': 0.00,
               'total_voucher_balance': 26.00}
STEPFUN_URL = {'china': 'https://api.stepfun.com/v1/accounts', 'global': 'https://api.stepfun.ai/v1/accounts'}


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


def copy(value):
    return json.loads(json.dumps(value))


class ChinaKeyTests(unittest.TestCase):
    def run_read(self, module, routes, options=None, secret=SECRET):
        fake = Fake(routes)
        with patch.object(module, 'request_json', fake):
            report = module.read(secret, {'id': 'conn-1', **(options or {})})
        self.assertIsInstance(report, Report)
        self.assertNotIn(secret, json.dumps(dataclasses.asdict(report), default=str, ensure_ascii=False))
        for call in fake.calls:
            self.assertEqual(call['method'], 'GET')
            self.assertIsNone(call['body'])
            self.assertEqual(call['headers'].get('Authorization'), 'Bearer ' + secret)
            self.assertIn(urlsplit(call['url']).hostname, module.PROVIDER.hosts)
        return report, fake

    def read_error(self, module, routes, options=None, secret=SECRET):
        fake = Fake(routes)
        with patch.object(module, 'request_json', fake), self.assertRaises(LimitError) as caught:
            module.read(secret, {'id': 'conn-1', **(options or {})})
        self.assertNotIn(secret, str(caught.exception.detail))
        self.assertNotIn(secret, str(caught.exception))
        return caught.exception, fake

    def balances(self, report):
        return {(item['label'], item['unit']): item['amount'] for item in report.accounts[0].extras.get('balances', [])}

    # contract --------------------------------------------------------------------------

    def test_modules_are_discovered_with_exact_hosts(self):
        found = providers()
        for module in MODULES:
            provider = module.PROVIDER
            self.assertIs(found.get(provider.id), provider)
            self.assertEqual(provider.kind, 'key')
            self.assertFalse(provider.verified)
            self.assertTrue(provider.key_hint and provider.notes)
            self.assertEqual(set(provider.hosts), HOSTS[provider.id])

    def test_real_request_json_refuses_other_hosts_and_plain_http(self):
        for module, url in ((siliconflow, 'http://api.siliconflow.com/v1/user/info'),
                            (siliconflow, 'https://api.siliconflow.cn/v1/user/info'),
                            (stepfun, 'https://evil.example/v1/accounts'),
                            (stepfun, 'https://user:pw@api.stepfun.com/v1/accounts')):
            with self.subTest(url=url), self.assertRaises(LimitError) as caught:
                request_json(module.PROVIDER, 'GET', url, {'Authorization': 'Bearer ' + SECRET})
            self.assertEqual(caught.exception.code, 'unsupported')

    def test_http_401_through_the_real_request_json_is_bad_credentials(self):
        def refuse(request, timeout=None):
            self.assertEqual(request.get_method(), 'GET')
            raise urllib.error.HTTPError(request.full_url, 401, 'Unauthorized', {}, io.BytesIO(b'{}'))

        for module, options in ((siliconflow, {}), (stepfun, {'region': 'china'}), (stepfun, {'region': 'global'})):
            with self.subTest(module=module.PROVIDER.id, options=options), \
                    patch.object(quota_pkg._OPENER, 'open', side_effect=refuse), \
                    self.assertRaises(LimitError) as caught:
                module.read(SECRET, {'id': 'c', **options})
            self.assertEqual(caught.exception.code, 'bad_credentials')
            self.assertNotIn(SECRET, str(caught.exception.detail))

    def test_a_key_with_control_characters_is_refused_before_any_request(self):
        for module in MODULES:
            with self.subTest(module=module.PROVIDER.id):
                error, fake = self.read_error(module, {'*': {}}, secret='sk-bad\nkey')
                self.assertEqual(error.code, 'bad_credentials')
                self.assertEqual(fake.calls, [])

    def test_malformed_responses_raise_limit_error_only(self):
        junk = ([], None, {}, 'text', 7, {'data': None}, {'code': '20000'}, {'code': True, 'status': True},
                {'code': 20000, 'status': True, 'data': []}, {'code': 20000, 'status': True, 'data': {}},
                {'code': 20000, 'status': False, 'data': {'totalBalance': '1'}},
                {'code': 20000, 'status': True, 'data': {'totalBalance': 'abc'}},
                {'code': 20000, 'status': True, 'data': {'totalBalance': '1e999'}},
                {'code': 20000, 'status': True, 'data': {'totalBalance': '1', 'chargeBalance': []}},
                {'code': 20000, 'status': True, 'data': {'totalBalance': 10**400}},
                {'code': 20000, 'status': True, 'data': {'totalBalance': float('inf')}},
                {'object': 'account'}, {'object': 'invoice', 'balance': 1}, {'balance': '5'}, {'balance': True},
                {'balance': 10**400}, {'balance': float('nan')}, {'balance': 1, 'type': []},
                {'balance': 1, 'type': {}}, {'balance': 1, 'type': None, 'object': None})
        for module in MODULES:
            for answer in junk:
                with self.subTest(module=module.PROVIDER.id, answer=answer):
                    fake = Fake({'*': answer})
                    with patch.object(module, 'request_json', fake):
                        try:
                            report = module.read(SECRET, {'id': 'c'})
                        except LimitError as error:
                            self.assertNotIn(SECRET, str(error.detail))
                        else:
                            self.assertIsInstance(report, Report)
                            self.assertNotIn(SECRET, json.dumps(dataclasses.asdict(report), default=str))

    def test_two_keys_of_one_provider_stay_apart(self):
        first, _ = self.run_read(stepfun, {'*': STEPFUN_DOC}, {'id': 'a'})
        second, _ = self.run_read(stepfun, {'*': STEPFUN_DOC}, {'id': 'b'})
        self.assertNotEqual(first.accounts[0].key, second.accounts[0].key)

    # SiliconFlow ------------------------------------------------------------------------

    def test_siliconflow_documented_example(self):
        report, fake = self.run_read(siliconflow, {SILICONFLOW_URL: SILICONFLOW_DOC})
        self.assertEqual([call['url'] for call in fake.calls], [SILICONFLOW_URL])
        self.assertEqual(self.balances(report), {('Bakiye', 'USD'): 88.88, ('Yüklenen bakiye', 'USD'): 88.0,
                                                 ('Hediye bakiye', 'USD'): 0.88})
        row = report.accounts[0]
        self.assertEqual(row.windows, [])
        self.assertEqual(row.note, '')
        for value in ('username', 'user_email_address', 'userid'):     # identity fields are not shown
            self.assertNotIn(value, json.dumps(dataclasses.asdict(report), default=str))

    def test_siliconflow_ignores_a_region_option_and_never_calls_the_china_host(self):
        for region in ('china', 'global', '.cn', None):
            with self.subTest(region=region):
                _, fake = self.run_read(siliconflow, {SILICONFLOW_URL: SILICONFLOW_DOC}, {'region': region})
                self.assertEqual([urlsplit(call['url']).hostname for call in fake.calls], ['api.siliconflow.com'])

    def test_siliconflow_negative_total_and_status_are_kept(self):
        answer = copy(SILICONFLOW_DOC)
        answer['data'].update(totalBalance='-3.50', chargeBalance='0.00', balance='0', status='frozen')
        report, _ = self.run_read(siliconflow, {SILICONFLOW_URL: answer})
        self.assertEqual(self.balances(report)[('Bakiye', 'USD')], -3.5)
        self.assertIn('eksi', report.accounts[0].note)
        self.assertIn('frozen', report.accounts[0].note)

    def test_siliconflow_odd_status_text_is_not_echoed(self):
        answer = copy(SILICONFLOW_DOC)
        answer['data']['status'] = 'x' * 40 + ' <script>'
        report, _ = self.run_read(siliconflow, {SILICONFLOW_URL: answer})
        self.assertEqual(report.accounts[0].note, '')

    def test_siliconflow_optional_parts_may_be_missing(self):
        answer = copy(SILICONFLOW_DOC)
        del answer['data']['chargeBalance']
        answer['data']['balance'] = None
        report, _ = self.run_read(siliconflow, {SILICONFLOW_URL: answer})
        self.assertEqual(self.balances(report), {('Bakiye', 'USD'): 88.88})

    def test_siliconflow_body_codes(self):
        error, _ = self.read_error(siliconflow, {SILICONFLOW_URL: {'code': 30014, 'message': 'invalid', 'status': False}})
        self.assertEqual(error.code, 'bad_credentials')
        error, _ = self.read_error(siliconflow, {SILICONFLOW_URL: {'code': 20092, 'message': 'retired', 'status': False}})
        self.assertEqual(error.code, 'unsupported')
        error, _ = self.read_error(siliconflow, {SILICONFLOW_URL: {'code': 50001, 'message': SECRET, 'status': False}})
        self.assertEqual((error.code, error.detail), ('http', 'code 50001'))

    def test_siliconflow_http_failures_pass_through(self):
        for failure in (LimitError('bad_credentials', '401'), LimitError('http', '410'), LimitError('http', '429', 30),
                        LimitError('network', 'timed out')):
            with self.subTest(failure=failure.code):
                error, _ = self.read_error(siliconflow, {SILICONFLOW_URL: failure})
                self.assertEqual((error.code, error.detail), (failure.code, failure.detail))

    # StepFun ----------------------------------------------------------------------------

    def test_stepfun_documented_example_per_region(self):
        for region, currency in (('china', 'CNY'), ('global', 'USD')):
            with self.subTest(region=region):
                report, fake = self.run_read(stepfun, {STEPFUN_URL[region]: STEPFUN_DOC}, {'region': region})
                self.assertEqual([call['url'] for call in fake.calls], [STEPFUN_URL[region]])
                # the lifetime totals (total_voucher_balance 26.00) are not shown as spendable balances
                self.assertEqual(self.balances(report), {('Bakiye', currency): 0.0})
                self.assertEqual(report.accounts[0].plan, 'Ön ödemeli')
                self.assertEqual(report.accounts[0].windows, [])

    def test_stepfun_default_region_is_global(self):
        _, fake = self.run_read(stepfun, {STEPFUN_URL['global']: STEPFUN_DOC})
        self.assertEqual([call['url'] for call in fake.calls], [STEPFUN_URL['global']])

    def test_stepfun_unhashable_type_is_ignored(self):
        for kind in ([], {}, 7):
            with self.subTest(kind=kind):
                report, _ = self.run_read(stepfun, {STEPFUN_URL['global']: {**STEPFUN_DOC, 'type': kind}})
                self.assertEqual(report.accounts[0].plan, '')

    def test_stepfun_unknown_region_raises_before_any_request(self):
        error, fake = self.read_error(stepfun, {'*': STEPFUN_DOC}, {'region': 'mars'})
        self.assertEqual((error.code, error.detail), ('unsupported', 'region'))
        self.assertEqual(fake.calls, [])

    def test_stepfun_postpaid_and_negative_balance(self):
        answer = {**STEPFUN_DOC, 'type': 'postpaid', 'balance': -12.5}
        report, _ = self.run_read(stepfun, {STEPFUN_URL['global']: answer}, {'region': 'global'})
        self.assertEqual(self.balances(report), {('Bakiye', 'USD'): -12.5})
        self.assertEqual(report.accounts[0].plan, 'Sonradan ödemeli')
        self.assertIn('eksi', report.accounts[0].note)

    def test_stepfun_unknown_type_is_not_echoed(self):
        answer = {**STEPFUN_DOC, 'type': SECRET, 'balance': 3}
        report, _ = self.run_read(stepfun, {STEPFUN_URL['global']: answer})
        self.assertEqual(report.accounts[0].plan, '')


if __name__ == '__main__':
    unittest.main()
