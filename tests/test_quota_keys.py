"""API-key quota readers in ai_usage.quota, against synthetic responses shaped like the documented ones.

No test reaches the network: request_json is patched in each module with a fake that enforces the same host
pin as the real one and records every call.
"""

import dataclasses
import json
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from urllib.parse import urlsplit

from ai_usage.limits import LimitError
from ai_usage.model import Report
from ai_usage.quota import MONTH, providers, request_json
from ai_usage.quota import (amp, codebuff, deepseek, factory, kimi, minimax, moonshot, ollama, openrouter, vercel,
                            warp, xai, zai)

SECRET = 'sk-cp-SECRET-7c1f9e2a'        # MiniMax only accepts sk-cp- keys; the others take any token
MODULES = (zai, kimi, minimax, moonshot, deepseek, openrouter, ollama, factory, warp, codebuff, amp, xai, vercel)
HOSTS = {
    'zai': {'api.z.ai', 'open.bigmodel.cn'}, 'kimi': {'api.kimi.com', 'api.kimi.ai'},
    'minimax': {'api.minimax.io', 'api.minimaxi.com'}, 'moonshot': {'api.moonshot.ai', 'api.moonshot.cn'},
    'deepseek': {'api.deepseek.com'}, 'openrouter': {'openrouter.ai'}, 'ollama': {'ollama.com'},
    'factory': {'api.factory.ai'}, 'warp': {'app.warp.dev'}, 'codebuff': {'www.codebuff.com'},
    'amp': {'ampcode.com'}, 'xai': {'management-api.x.ai'}, 'vercel': {'ai-gateway.vercel.sh'},
}
NOW = time.time()


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat().replace('+00:00', 'Z')


def ms(seconds):
    return int(seconds * 1000)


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


class QuotaKeyTests(unittest.TestCase):
    def run_read(self, module, routes, options=None, secret=SECRET):
        fake = Fake(routes)
        with patch.object(module, 'request_json', fake):
            report = module.read(secret, {'id': 'conn-1', **(options or {})})
        self.assertIsInstance(report, Report)
        self.assertNotIn(secret, json.dumps(dataclasses.asdict(report), default=str, ensure_ascii=False))
        for call in fake.calls:
            self.assertEqual(call['headers'].get('Authorization'), 'Bearer ' + secret)
            self.assertIn(urlsplit(call['url']).hostname, module.PROVIDER.hosts)
        return report, fake

    def read_error(self, module, routes, options=None, secret=SECRET):
        fake = Fake(routes)
        with patch.object(module, 'request_json', fake), self.assertRaises(LimitError) as caught:
            module.read(secret, {'id': 'conn-1', **(options or {})})
        self.assertNotIn(secret, str(caught.exception.detail))
        return caught.exception, fake

    def window(self, report, minutes, general=None, label=None):
        found = [item for item in report.accounts[0].windows if item.minutes == minutes
                 and (general is None or item.general == general) and (label is None or item.label == label)]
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

    def test_real_request_json_refuses_other_hosts_and_plain_http(self):
        for url in ('https://evil.example/api', 'http://api.z.ai/api/monitor/usage/quota/limit',
                    'https://user:pw@api.z.ai/x'):
            with self.assertRaises(LimitError) as caught:
                request_json(zai.PROVIDER, 'GET', url, {'Authorization': 'Bearer ' + SECRET})
            self.assertEqual(caught.exception.code, 'unsupported')

    def test_unexpected_shapes_raise_limit_error_only(self):
        junk = ([], None, {}, {'data': None}, {'data': []}, 'text', 7, {'data': {'limits': 'x'}},
                {'success': True, 'code': 200, 'data': {'limits': [None, 1, {'type': 'TOKENS_LIMIT'}]}},
                {'data': {'model_remains': [{'model_name': 'general'}]}}, {'usages': {'limit_5h': {'used_ratio': 'x'}}},
                {'ok': True, 'result': {'displayText': 'nothing here'}}, {'data': {'user': {'user': {}}}},
                {'included': {'session': {'remaining_percent': 250}}}, {'total': {'val': 'abc'}},
                {'balance': 5, 'total_used': '1'}, {'balance_infos': [{'currency': 'USD', 'total_balance': 'x'}]})
        # numbers no float can hold: a JSON integer past 1e308 and an overflowing literal (inf)
        for huge in (10**400, float('inf')):
            junk += ({'success': True, 'code': 200, 'data': {'limits': [
                         {'type': 'TOKENS_LIMIT', 'unit': 3, 'number': 5, 'percentage': huge, 'usage': huge,
                          'remaining': 1, 'nextResetTime': huge}]}},
                     {'usages': {'limit_5h': {'used_ratio': huge}}, 'usage': {'limit': huge, 'used': huge}},
                     {'data': {'model_remains': [{'model_name': 'general', 'current_interval_total_count': huge,
                                                  'current_interval_usage_count': 1, 'remains_time': huge}],
                               'points_balance': huge, 'limit': huge, 'limit_remaining': huge,
                               'available_balance': huge, 'cash_balance': huge, 'voucher_balance': huge,
                               'user': {'user': {'requestLimitInfo': {'requestLimit': huge}}}},
                      'code': 0, 'scode': '', 'status': True},
                     {'purchased': {'balance_usd': huge}, 'usesTokenRateLimitsBilling': True,
                      'extraUsageBalanceCents': huge, 'limits': {'standard': {'fiveHour': {
                          'usedPercent': huge, 'secondsRemaining': huge}}}, 'usage': huge, 'quota': huge,
                      'rateLimit': {'weeklyLimit': huge}, 'total': {'val': '-' + '9' * 400},
                      'token_pass': {'remaining': huge}},
                     {'ok': True, 'result': {'displayText': 'Amp Free: $' + '9' * 400 + ' / $1 remaining'}})
        for module in MODULES:
            for answer in junk:
                with self.subTest(module=module.PROVIDER.id, answer=answer):
                    fake = Fake({'*': answer})
                    with patch.object(module, 'request_json', fake):
                        try:
                            report = module.read(SECRET, {'id': 'c', 'team_id': 'team-1'})
                        except LimitError as error:
                            self.assertNotIn(SECRET, str(error.detail))
                        else:
                            self.assertIsInstance(report, Report)
                            self.assertNotIn(SECRET, json.dumps(dataclasses.asdict(report), default=str))

    def test_junk_in_an_optional_call_keeps_the_main_answer(self):
        junk = ([], None, 'text', 7, {'data': None}, {'data': {'total_credits': 'x', 'total_usage': 1}},
                {'coreInvoice': {'amountAfterVat': 5}}, {'organization': 'x', 'userProfile': []},
                {'rateLimit': 'x', 'subscription': [], 'email': 3}, LimitError('http', '500'),
                LimitError('bad_credentials', '403'))
        cases = (
            (openrouter, 'https://openrouter.ai/api/v1/credits',
             {'https://openrouter.ai/api/v1/key': {'data': {'limit': 10, 'limit_remaining': 5}}}, {}),
            (xai, 'https://management-api.x.ai/v1/billing/teams/t1/postpaid/invoice/preview',
             {'https://management-api.x.ai/v1/billing/teams/t1/prepaid/balance': {'total': {'val': '-100'}}},
             {'team_id': 't1'}),
            (codebuff, 'https://www.codebuff.com/api/user/subscription',
             {'https://www.codebuff.com/api/v1/usage': {'remainingBalance': 5}}, {}),
            (factory, 'https://api.factory.ai/api/app/auth/me',
             {'https://api.factory.ai/api/billing/limits': {'usesTokenRateLimitsBilling': True, 'limits': {
                 'standard': {'weekly': {'usedPercent': 10, 'secondsRemaining': 60}}}}}, {}))
        for module, optional, routes, options in cases:
            for answer in junk:
                if module is factory and isinstance(answer, LimitError) and answer.code == 'bad_credentials':
                    continue        # Factory's auth/me rejecting the key is a real rejection
                with self.subTest(module=module.PROVIDER.id, answer=answer):
                    report, _ = self.run_read(module, {**routes, optional: answer}, options)
                    row = report.accounts[0]
                    self.assertTrue(row.windows or row.extras.get('balances'))

    def test_two_keys_of_one_provider_stay_apart(self):
        routes = {'https://api.deepseek.com/user/balance': {'is_available': True, 'balance_infos': []}}
        first, _ = self.run_read(deepseek, routes, {'id': 'a'})
        second, _ = self.run_read(deepseek, routes, {'id': 'b'})
        self.assertNotEqual(first.accounts[0].key, second.accounts[0].key)

    # Z.ai ------------------------------------------------------------------------------

    def zai_answer(self, reset_5h=NOW + 3600):
        return {'success': True, 'code': 200, 'msg': 'ok', 'data': {'planName': 'GLM Coding Pro', 'limits': [
            {'type': 'TOKENS_LIMIT', 'unit': 3, 'number': 5, 'percentage': 40, 'usage': 1000, 'currentValue': 250,
             'remaining': 750, 'nextResetTime': ms(reset_5h)},
            {'type': 'TOKENS_LIMIT', 'unit': 6, 'number': 1, 'percentage': 10, 'nextResetTime': ms(NOW + 3 * 86400)},
            {'type': 'TIME_LIMIT', 'unit': 5, 'number': 1, 'percentage': 0, 'usage': 100, 'currentValue': 20,
             'remaining': 80, 'nextResetTime': ms(NOW + 20 * 86400)},
            {'type': 'SOMETHING_NEW', 'unit': 1, 'number': 1, 'percentage': 99}]}}

    def test_zai_windows_plan_and_host(self):
        url = 'https://api.z.ai/api/monitor/usage/quota/limit'
        report, fake = self.run_read(zai, {url: self.zai_answer()})
        self.assertEqual([call['url'] for call in fake.calls], [url])
        session = self.window(report, 300, general=True)
        self.assertAlmostEqual(session.remaining, 75)          # usage 1000, remaining 750: counts beat 'percentage'
        self.assertEqual(session.reset, int(NOW + 3600))
        self.assertAlmostEqual(self.window(report, 10080, general=True).remaining, 90)   # percentage = USED
        mcp = self.window(report, MONTH)
        self.assertFalse(mcp.general)
        self.assertAlmostEqual(mcp.remaining, 80)
        self.assertEqual(report.accounts[0].plan, 'GLM Coding Pro')

    def test_zai_china_host_and_implausible_five_hour_reset(self):
        url = 'https://open.bigmodel.cn/api/monitor/usage/quota/limit'
        report, _ = self.run_read(zai, {url: self.zai_answer(reset_5h=NOW + 10 * 3600)}, {'region': 'china'})
        self.assertIsNone(self.window(report, 300).reset)

    def test_zai_no_coding_plan_and_rejected_key(self):
        url = 'https://open.bigmodel.cn/api/monitor/usage/quota/limit'
        report, _ = self.run_read(zai, {url: {'success': False, 'code': 500, 'msg': '当前用户不存在coding plan'}},
                                  {'region': 'china'})
        self.assertFalse(report.accounts[0].windows)
        self.assertTrue(report.accounts[0].note)
        error, _ = self.read_error(zai, {'https://api.z.ai/api/monitor/usage/quota/limit':
                                         {'success': False, 'code': 1001, 'msg': 'token missing'}})
        self.assertEqual(error.code, 'bad_credentials')

    # Kimi ------------------------------------------------------------------------------

    def test_kimi_ratio_pools_and_plan(self):
        url = 'https://api.kimi.com/coding/v1/usages'
        answer = {'usages': {'limit_5h': {'used_ratio': 0.25, 'reset_time': iso(NOW + 3600)},
                             'limit_7d': {'used_ratio': 0.5, 'reset_time': iso(NOW + 86400)},
                             'limit_month_total': {'used_ratio': 0.1, 'reset_time': iso(NOW + 9 * 86400)},
                             'limit_month_code': {'used_ratio': 0.05}},
                  'user': {'membership': {'level': 'LEVEL_INTERMEDIATE'}}}
        report, fake = self.run_read(kimi, {url: answer})
        self.assertEqual(fake.calls[0]['url'], url)
        session = self.window(report, 300, general=True)
        self.assertAlmostEqual(session.remaining, 75)          # used_ratio is the USED share
        self.assertEqual(session.reset, int(NOW + 3600))
        self.assertAlmostEqual(self.window(report, 10080, general=True).remaining, 50)
        self.assertAlmostEqual(self.window(report, MONTH, general=False).remaining, 90)
        self.assertEqual(report.accounts[0].plan, 'Allegretto')

    def test_kimi_legacy_counters_and_international_host(self):
        url = 'https://api.kimi.ai/coding/v1/usages'
        answer = {'usage': {'limit': '100', 'used': '30', 'resetTime': iso(NOW + 86400)},
                  'limits': [{'window': {'duration': 300, 'timeUnit': 'TIME_UNIT_MINUTE'},
                              'detail': {'limit': 50, 'remaining': 40, 'reset_at': iso(NOW + 600)}}]}
        report, _ = self.run_read(kimi, {url: answer}, {'region': 'kimi.ai'})
        self.assertAlmostEqual(self.window(report, 10080).remaining, 70)
        self.assertAlmostEqual(self.window(report, 300).remaining, 80)       # remaining counter is a fallback

    def test_kimi_more_exhausted_counter_wins_once(self):
        reset = iso(NOW + 86400)
        answer = {'usages': {'limit_7d': {'used_ratio': 0.2, 'reset_time': reset}},
                  'usage': {'limit': 100, 'used': 60, 'resetTime': reset}}
        report, _ = self.run_read(kimi, {'https://api.kimi.com/coding/v1/usages': answer})
        self.assertAlmostEqual(self.window(report, 10080).remaining, 40)
        self.assertEqual(len(report.accounts[0].windows), 1)

    def test_kimi_without_windows_is_an_error(self):
        error, _ = self.read_error(kimi, {'https://api.kimi.com/coding/v1/usages': {'user': {}}})
        self.assertEqual((error.code, error.detail), ('http', 'unexpected response'))

    # MiniMax ---------------------------------------------------------------------------

    def minimax_answer(self):
        return {'base_resp': {'status_code': 0, 'status_msg': 'success'}, 'data': {
            'current_subscribe_title': 'Max', 'points_balance': 120,
            'model_remains': [
                {'model_name': 'general', 'current_interval_total_count': 1500, 'current_interval_usage_count': 1200,
                 'start_time': ms(NOW - 3600), 'end_time': ms(NOW + 4 * 3600),
                 'current_weekly_total_count': 15000, 'current_weekly_usage_count': 12000,
                 'weekly_start_time': ms(NOW - 2 * 86400), 'weekly_end_time': ms(NOW + 5 * 86400)},
                {'model_name': 'speech-hd', 'current_interval_total_count': 100, 'current_interval_usage_count': 50,
                 'start_time': int(NOW - 3600), 'end_time': int(NOW + 4 * 3600)},
                {'model_name': 'video', 'current_interval_total_count': 0, 'current_interval_usage_count': 0,
                 'current_interval_status': 3, 'current_interval_remaining_percent': 100}]}}

    def test_minimax_usage_count_is_remaining(self):
        url = 'https://api.minimax.io/v1/token_plan/remains'
        report, fake = self.run_read(minimax, {url: self.minimax_answer()})
        self.assertEqual([call['url'] for call in fake.calls], [url])
        session = self.window(report, 300, general=True)
        self.assertAlmostEqual(session.remaining, 80)          # 1200 of 1500 LEFT, not used
        self.assertEqual(session.reset, int(NOW + 4 * 3600))
        self.assertAlmostEqual(self.window(report, 10080, general=True).remaining, 80)
        speech = self.window(report, 300, general=False)
        self.assertEqual((speech.kind, speech.scope), ('scoped', 'Text to Speech'))
        self.assertAlmostEqual(speech.remaining, 50)
        self.assertEqual(len(report.accounts[0].windows), 3)   # the excluded video lane is skipped
        self.assertEqual(report.accounts[0].plan, 'Max')
        self.assertEqual(self.balances(report), {('Puan bakiyesi', 'credits'): 120})

    def test_minimax_falls_back_to_the_coding_plan_endpoint_in_china(self):
        token = 'https://api.minimaxi.com/v1/token_plan/remains'
        legacy = 'https://api.minimaxi.com/v1/api/openplatform/coding_plan/remains'
        answer = {'model_remains': [{'model_name': 'MiniMax-M2', 'current_interval_used_percent': '30%'}],
                  'base_resp': {'status_code': 0}}
        report, fake = self.run_read(minimax, {token: LimitError('http', '404'), legacy: answer}, {'region': 'china'})
        self.assertEqual([call['url'] for call in fake.calls], [token, legacy])
        self.assertAlmostEqual(self.window(report, 300).remaining, 70)   # web schema without times: 5 hours

    def test_minimax_rejects_other_keys_without_a_request(self):
        error, fake = self.read_error(minimax, {'*': {}}, secret='sk-api-regular-key')
        self.assertEqual(error.code, 'bad_credentials')
        self.assertEqual(fake.calls, [])

    def test_minimax_status_1004_on_both_paths_is_bad_credentials(self):
        error, fake = self.read_error(minimax, {'*': {'base_resp': {'status_code': 1004, 'status_msg': 'cookie is missing'}}})
        self.assertEqual(error.code, 'bad_credentials')
        self.assertEqual(len(fake.calls), 2)

    # Moonshot --------------------------------------------------------------------------

    def test_moonshot_balances_by_region(self):
        answer = {'code': 0, 'scode': '0x0', 'status': True,
                  'data': {'available_balance': 12.5, 'cash_balance': 10.0, 'voucher_balance': 2.5}}
        report, fake = self.run_read(moonshot, {'https://api.moonshot.ai/v1/users/me/balance': answer})
        self.assertEqual(self.balances(report), {('Kullanılabilir bakiye', 'USD'): 12.5, ('Nakit', 'USD'): 10.0,
                                                 ('Kupon', 'USD'): 2.5})
        self.assertFalse(report.accounts[0].windows)
        answer['data']['cash_balance'] = -3.0
        report, _ = self.run_read(moonshot, {'https://api.moonshot.cn/v1/users/me/balance': answer}, {'region': '.cn'})
        self.assertEqual(self.balances(report)[('Kullanılabilir bakiye', 'CNY')], 12.5)
        self.assertEqual(self.balances(report)[('Nakit', 'CNY')], -3.0)     # a deficit is shown as it is
        self.assertIn('-3.00', report.accounts[0].note)

    def test_moonshot_error_code(self):
        error, _ = self.read_error(moonshot, {'https://api.moonshot.ai/v1/users/me/balance':
                                              {'code': 5, 'scode': 'x', 'status': False, 'data': {
                                                  'available_balance': 0, 'cash_balance': 0, 'voucher_balance': 0}}})
        self.assertEqual(error.code, 'http')

    # DeepSeek --------------------------------------------------------------------------

    def test_deepseek_balances(self):
        answer = {'is_available': True, 'balance_infos': [
            {'currency': 'CNY', 'total_balance': '110.00', 'granted_balance': '10.00', 'topped_up_balance': '100.00'},
            {'currency': 'USD', 'total_balance': '0.00', 'granted_balance': '0.00', 'topped_up_balance': '0.00'}]}
        report, fake = self.run_read(deepseek, {'https://api.deepseek.com/user/balance': answer})
        self.assertEqual(self.balances(report), {('Bakiye', 'CNY'): 110.0, ('Hediye bakiye', 'CNY'): 10.0,
                                                 ('Yüklenen bakiye', 'CNY'): 100.0})
        self.assertEqual(fake.calls[0]['method'], 'GET')

    # OpenRouter ------------------------------------------------------------------------

    def test_openrouter_key_cap_spend_and_unavailable_credits(self):
        key = {'data': {'limit': 20, 'limit_remaining': 15, 'limit_reset': 'weekly', 'usage': 30,
                        'usage_daily': 1, 'usage_weekly': 5, 'usage_monthly': 12, 'is_management_key': False}}
        routes = {'https://openrouter.ai/api/v1/key': key,
                  'https://openrouter.ai/api/v1/credits': LimitError('bad_credentials', '403')}
        report, fake = self.run_read(openrouter, routes)
        self.assertEqual([call['url'] for call in fake.calls], list(routes))
        cap = self.window(report, 10080)
        self.assertFalse(cap.general)                          # a spending cap never drives the icon
        self.assertEqual(cap.kind, 'scoped')
        self.assertAlmostEqual(cap.remaining, 75)
        self.assertEqual(self.balances(report), {('Anahtar limitinden kalan', 'USD'): 15})
        self.assertEqual([item['amount'] for item in report.accounts[0].extras['spend']], [1, 5, 12, 30])
        self.assertFalse(report.accounts[0].note)

    def test_openrouter_credits_with_a_management_key(self):
        routes = {'https://openrouter.ai/api/v1/key': {'data': {'limit': None, 'usage': 3, 'limit_reset': None}},
                  'https://openrouter.ai/api/v1/credits': {'data': {'total_credits': 50, 'total_usage': 30.5}}}
        report, _ = self.run_read(openrouter, routes)
        self.assertEqual(self.balances(report), {('Kredi bakiyesi', 'USD'): 19.5})
        self.assertFalse(report.accounts[0].windows)

    def test_openrouter_rejected_key(self):
        error, _ = self.read_error(openrouter, {'https://openrouter.ai/api/v1/key': LimitError('bad_credentials', '401')})
        self.assertEqual(error.code, 'bad_credentials')

    # Ollama ----------------------------------------------------------------------------

    def test_ollama_session_weekly_and_credits(self):
        answer = {'purchased': {'balance_usd': '4.25'},
                  'included': {'session': {'remaining_percent': 60, 'resets_at': iso(NOW + 1800)},
                               'weekly': {'remaining_percent': '85', 'resets_at': iso(NOW + 86400)}}}
        report, _ = self.run_read(ollama, {'https://ollama.com/api/balance': answer})
        session = self.window(report, 300, general=True)
        self.assertAlmostEqual(session.remaining, 60)          # remaining_percent is the share LEFT
        self.assertEqual(session.reset, int(NOW + 1800))
        self.assertAlmostEqual(self.window(report, 10080, general=True).remaining, 85)
        self.assertEqual(self.balances(report), {('Satın alınan kredi', 'USD'): 4.25})

    def test_ollama_monthly_allowance(self):
        answer = {'included': {'allowance_usd': 20, 'balance_usd': '15', 'period': {'until': iso(NOW + 10 * 86400)}}}
        report, _ = self.run_read(ollama, {'https://ollama.com/api/balance': answer})
        monthly = self.window(report, MONTH, general=False)
        self.assertAlmostEqual(monthly.remaining, 75)

    # Factory ---------------------------------------------------------------------------

    def factory_routes(self, billing, legacy=None):
        routes = {'https://api.factory.ai/api/app/auth/me': {
                      'organization': {'name': 'Acme', 'subscription': {
                          'factoryTier': 'pro', 'orbSubscription': {'plan': {'name': 'Pro Monthly'}}}},
                      'userProfile': {'id': 'user 1'}},
                  'https://api.factory.ai/api/billing/limits': billing}
        if legacy is not None:
            routes['https://api.factory.ai/api/organization/subscription/usage?useCache=true&userId=user%201'] = legacy
        return routes

    def test_factory_billing_limits(self):
        pool = {'fiveHour': {'usedPercent': 30, 'secondsRemaining': 3600},
                'weekly': {'usedPercent': 10, 'windowEnd': ms(NOW + 2 * 86400)},
                'monthly': {'usedPercent': 5, 'windowEnd': iso(NOW + 20 * 86400)}}
        billing = {'usesTokenRateLimitsBilling': True, 'extraUsageBalanceCents': 1234,
                   'limits': {'standard': pool, 'core': {**pool, 'fiveHour': {'usedPercent': 50, 'secondsRemaining': 60}}}}
        report, fake = self.run_read(factory, self.factory_routes(billing))
        for call in fake.calls:
            self.assertEqual(call['headers']['Origin'], 'https://app.factory.ai')
            self.assertEqual(call['headers']['x-factory-client'], 'web-app')
        session = self.window(report, 300, general=True)
        self.assertAlmostEqual(session.remaining, 70)
        self.assertAlmostEqual(session.reset, time.time() + 3600, delta=120)   # secondsRemaining counts from now
        self.assertAlmostEqual(self.window(report, 10080, general=True).remaining, 90)
        self.assertAlmostEqual(self.window(report, MONTH, label='Aylık').remaining, 95)
        core = self.window(report, 300, general=False)
        self.assertEqual((core.kind, core.scope, core.remaining), ('scoped', 'Core', 50))
        self.assertEqual(self.balances(report), {('Ek kullanım bakiyesi', 'USD'): 12.34})
        self.assertEqual(report.accounts[0].plan, 'Factory Pro - Pro Monthly')

    def test_factory_expired_window_reads_as_reset(self):
        billing = {'usesTokenRateLimitsBilling': True, 'limits': {'standard': {
            'fiveHour': {'usedPercent': 80, 'windowEnd': ms(NOW - 60)},
            'weekly': {'usedPercent': 40, 'windowEnd': ms(NOW + 86400)},
            'monthly': {'usedPercent': 0}}}}
        report, _ = self.run_read(factory, self.factory_routes(billing))
        session = self.window(report, 300)
        self.assertEqual((session.remaining, session.reset), (100, None))

    def test_factory_legacy_allowance(self):
        start = NOW - 5 * 86400
        legacy = {'usage': {'startDate': ms(start), 'endDate': ms(start + 30 * 86400),
                            'standard': {'userTokens': 5, 'totalAllowance': 10, 'usedRatio': 0.25}}}
        report, fake = self.run_read(factory, self.factory_routes({'usesTokenRateLimitsBilling': False}, legacy))
        self.assertEqual(len(fake.calls), 3)
        monthly = self.window(report, MONTH)
        self.assertAlmostEqual(monthly.remaining, 75)
        self.assertEqual(monthly.reset, int(start + 30 * 86400))

    # Warp ------------------------------------------------------------------------------

    def test_warp_graphql_request_and_mapping(self):
        user = {'requestLimitInfo': {'isUnlimited': False, 'requestLimit': 200, 'requestsUsedSinceLastRefresh': 50,
                                     'nextRefreshTime': iso(NOW + 9 * 86400)},
                'bonusGrants': [{'requestCreditsGranted': 100, 'requestCreditsRemaining': 40, 'expiration': iso(NOW)}],
                'workspaces': [{'bonusGrantsInfo': {'grants': [{'requestCreditsGranted': '20',
                                                                'requestCreditsRemaining': '10'}]}}]}
        url = 'https://app.warp.dev/graphql/v2?op=GetRequestLimitInfo'
        report, fake = self.run_read(warp, {url: {'data': {'user': {'__typename': 'UserOutput', 'user': user}}}})
        call = fake.calls[0]
        self.assertEqual((call['method'], call['url']), ('POST', url))
        self.assertEqual(call['headers']['User-Agent'], 'Warp/1.0')
        self.assertEqual(call['headers']['x-warp-client-id'], 'warp-app')
        self.assertEqual(call['body']['operationName'], 'GetRequestLimitInfo')
        self.assertIn('requestLimitInfo', call['body']['query'])
        monthly = self.window(report, MONTH)
        self.assertAlmostEqual(monthly.remaining, 75)
        self.assertEqual(monthly.reset, int(NOW + 9 * 86400))
        self.assertEqual(self.balances(report), {('Ek kredi', 'credits'): 50})

    def test_warp_graphql_errors(self):
        url = 'https://app.warp.dev/graphql/v2?op=GetRequestLimitInfo'
        error, _ = self.read_error(warp, {url: {'errors': [{'message': 'Unauthenticated: key ' + SECRET}]}})
        self.assertEqual(error.code, 'bad_credentials')
        error, _ = self.read_error(warp, {url: {'errors': ['boom ' + SECRET]}})
        self.assertEqual((error.code, error.detail), ('http', 'graphql error'))

    # Codebuff --------------------------------------------------------------------------

    def test_codebuff_credits_weekly_plan(self):
        routes = {'https://www.codebuff.com/api/v1/usage': {'usage': 250, 'quota': 1000, 'remainingBalance': '750',
                                                            'next_quota_reset': iso(NOW + 86400)},
                  'https://www.codebuff.com/api/user/subscription': {
                      'subscription': {'displayName': 'pro', 'status': 'active'}, 'email': 'dev@example.com',
                      'rateLimit': {'weeklyUsed': 30, 'weeklyLimit': 120, 'weeklyResetsAt': ms(NOW + 3 * 86400)}}}
        report, fake = self.run_read(codebuff, routes)
        self.assertEqual(fake.calls[0]['method'], 'POST')
        self.assertIn('fingerprintId', fake.calls[0]['body'])
        self.assertAlmostEqual(self.window(report, None).remaining, 75)
        weekly = self.window(report, 10080, general=True)
        self.assertAlmostEqual(weekly.remaining, 75)
        self.assertEqual(weekly.reset, int(NOW + 3 * 86400))
        self.assertEqual(self.balances(report), {('Kalan kredi', 'credits'): 750})
        row = report.accounts[0]
        self.assertEqual((row.plan, row.name, row.agent), ('Pro', 'dev@example.com', 'codebuff'))

    def test_codebuff_subscription_is_optional(self):
        routes = {'https://www.codebuff.com/api/v1/usage': {'used': 10, 'remaining': 90},
                  'https://www.codebuff.com/api/user/subscription': LimitError('http', '500')}
        report, _ = self.run_read(codebuff, routes)
        self.assertAlmostEqual(self.window(report, None).remaining, 90)

    # Amp -------------------------------------------------------------------------------

    def test_amp_free_dollars_credits_and_workspaces(self):
        found = amp.parse('Signed in as dev@example.com (Acme)\n'
                          'Amp Free: $7.50 / $10 remaining (replenishes +$0.42/hour)\n'
                          'Individual credits: $1,234.50 remaining\n'
                          'Workspace Team A: $50 remaining\n'
                          'Workspace Big Co: usage paid by your enterprise\n', now=NOW)
        quota, used, hours, reset = found['free']
        self.assertEqual((quota, used, hours), (10.0, 2.5, 24))
        self.assertAlmostEqual(reset, NOW + 2.5 / 0.42 * 3600, delta=1)
        self.assertEqual(found['individual'], 1234.5)
        self.assertEqual(found['workspaces'], [('Team A', 50.0)])
        self.assertEqual(found['enterprise'], ['Big Co'])
        self.assertEqual(found['email'], 'dev@example.com')

    def test_amp_free_percent_with_ansi_and_bold(self):
        found = amp.parse('\x1b[1m**Amp Free:**\x1b[0m 80% remaining today (resets daily)', now=NOW)
        quota, used, hours, reset = found['free']
        self.assertEqual((quota, used, hours), (100.0, 20.0, 24))
        self.assertTrue(reset is None or NOW < reset <= NOW + 86400)

    def test_amp_subscription_lines(self):
        first = amp.parse('Subscription Pro: 60% other usage and 90% orb usage remaining - resets upon renewal in 12 days',
                          now=NOW)['subscription']
        self.assertEqual((first['plan'], first['other'], first['orb'], first['minutes']), ('Pro', 40.0, 10.0, MONTH))
        self.assertEqual(first['reset'], int(NOW + 12 * 86400))
        second = amp.parse('Amp Team Subscription: 50% other usage and 100% orb usage remaining - resets upon renewal '
                           'in 1 month - https://ampcode.com/settings', now=NOW)['subscription']
        self.assertEqual((second['plan'], second['other'], second['orb']), ('Team', 50.0, 0.0))

    def test_amp_tier_with_period_and_orb_hours(self):
        text = ('Amp Pro Tier: agent usage $15.00 of $20.00 remaining, orb usage 3h of 10h a1.small orb hours '
                'remaining, period 2026-12-01 to 2027-01-01 - resets upon renewal in 23 days')
        tier = amp.parse(text, now=NOW)['subscription']
        self.assertEqual(tier['plan'], 'Pro')
        self.assertAlmostEqual(tier['other'], 25)
        self.assertAlmostEqual(tier['orb'], 70)
        self.assertEqual(tier['reset'], int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp()))
        self.assertEqual(tier['minutes'], MONTH)

    def test_amp_signed_out_and_empty_text(self):
        with self.assertRaises(LimitError) as caught:
            amp.parse('Please log in at ampcode.com/login')
        self.assertEqual(caught.exception.code, 'bad_credentials')
        with self.assertRaises(LimitError) as caught:
            amp.parse('Nothing useful')
        self.assertEqual(caught.exception.code, 'http')

    def test_amp_read(self):
        url = 'https://ampcode.com/api/internal?userDisplayBalanceInfo'
        text = ('Signed in as dev@example.com\nAmp Pro Tier: agent usage $15.00 of $20.00 remaining, period '
                '2026-12-01 to 2027-01-01 - resets upon renewal in 23 days\n'
                'Amp Free: $10 / $10 remaining (replenishes +$2/hour)\nIndividual credits: $5 remaining')
        report, fake = self.run_read(amp, {url: {'ok': True, 'result': {'displayText': text}}})
        self.assertEqual(fake.calls[0]['body'], {'method': 'userDisplayBalanceInfo', 'params': {}})
        row = report.accounts[0]
        self.assertEqual((row.plan, row.name), ('Pro', 'dev@example.com'))
        self.assertAlmostEqual(self.window(report, MONTH, label='Ajan kullanımı').remaining, 75)
        free = self.window(report, 300)                        # $10 at $2/hour: a 5 h bucket, still not general
        self.assertEqual((free.general, free.kind, free.remaining), (False, 'scoped', 100))
        self.assertEqual(self.balances(report), {('Bireysel kredi', 'USD'): 5})
        error, _ = self.read_error(amp, {url: {'ok': False, 'error': {'code': 'auth-required', 'message': SECRET}}})
        self.assertEqual(error.code, 'bad_credentials')

    # xAI -------------------------------------------------------------------------------

    def test_xai_prepaid_and_invoice_preview(self):
        root = 'https://management-api.x.ai/v1/billing/teams/team%20a%3F'
        routes = {root + '/prepaid/balance': {'total': {'val': '-2550'}},
                  root + '/postpaid/invoice/preview': {'coreInvoice': {'amountAfterVat': '1000'}}}
        report, fake = self.run_read(xai, routes, {'team_id': ' team a? '})
        self.assertEqual([call['url'] for call in fake.calls], list(routes))
        self.assertEqual(self.balances(report), {('Ön ödemeli bakiye', 'USD'): 25.5,
                                                 ('Bu dönemin faturası (önizleme)', 'USD'): 10.0,
                                                 ('Tahmini kalan', 'USD'): 15.5})

    def test_xai_needs_a_safe_team_id_and_tolerates_a_missing_preview(self):
        for team in (None, '', '..', 'a/b'):
            error, fake = self.read_error(xai, {'*': {}}, {'team_id': team})
            self.assertEqual(error.code, 'unsupported')
            self.assertEqual(fake.calls, [])
        root = 'https://management-api.x.ai/v1/billing/teams/t1'
        report, _ = self.run_read(xai, {root + '/prepaid/balance': {'total': {'val': '-100.5'}},
                                        root + '/postpaid/invoice/preview': LimitError('bad_credentials', '403')},
                                  {'team_id': 't1'})
        self.assertEqual(self.balances(report), {('Ön ödemeli bakiye', 'USD'): 1.005})

    # Vercel ----------------------------------------------------------------------------

    def test_vercel_credits_only(self):
        url = 'https://ai-gateway.vercel.sh/v1/credits'
        report, fake = self.run_read(vercel, {url: {'balance': '12.34', 'total_used': '5.66',
                                                    'token_pass': {'remaining': '3.5', 'resets_at': iso(NOW)}}})
        self.assertEqual([call['url'] for call in fake.calls], [url])
        self.assertFalse(any('/report' in call['url'] for call in fake.calls))
        self.assertEqual(self.balances(report), {('Kredi bakiyesi', 'USD'): 12.34, ('Token Pass kalan', 'USD'): 3.5})
        self.assertEqual(report.accounts[0].extras['spend'], [{'label': 'Toplam harcama', 'amount': 5.66, 'unit': 'USD'}])


if __name__ == '__main__':
    unittest.main()
