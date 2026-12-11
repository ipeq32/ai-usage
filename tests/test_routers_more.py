"""Router kinds added for One Hub, Done Hub, gpt-load, uni-api, TensorZero, LLM Gateway, Helicone,
agentgateway and Portkey. Fixtures follow the response structs cited in each module; nothing here
touches the network (Client.get or the opener is patched in every test)."""

import contextlib
import copy
import io
import json
import unittest
import urllib.error
from datetime import date, datetime, time as clock, timedelta, timezone
from unittest.mock import patch

from ai_usage import routers as routers_pkg
from ai_usage.local import SourceError
from ai_usage.routers import Client, forget_refusal, refused, remember_refusal, routers
from ai_usage.routers import (agentgateway, donehub, gptload, helicone, llmgateway, onehub, portkey, tensorzero,
                              uniapi)
from ai_usage.routers._gateway import pinned

TOP = {'address', 'summary', 'estimated', 'models', 'providers', 'accounts', 'daily'}
SUMMARY = {'requests', 'tokens', 'prompt', 'completion', 'cached', 'cost', 'success_rate', 'latency_ms',
           'fallbacks', 'accounts'}
ROW = {'name', 'provider', 'requests', 'tokens', 'prompt', 'completion', 'cached', 'cost', 'latency_ms', 'last_used'}
DAY = {'day', 'tokens', 'requests', 'cost'}

NEW = ('onehub', 'donehub', 'gptload', 'uniapi', 'tensorzero', 'llmgateway', 'helicone', 'agentgateway', 'portkey')
ALLOWED = {
    'onehub': {'/api/user/dashboard', '/api/user/self', '/api/status'},
    'donehub': {'/api/user/dashboard', '/api/user/self', '/api/status'},
    'gptload': {'/api/usage', '/api/auth/session'},
    'uniapi': {'/v1/token_usage'},
    'tensorzero': {'/internal/models/usage'},
    'llmgateway': {'/v1/master/usage'},
    'helicone': {'/v1/credits/balance'},
    'agentgateway': {'/api/budgets/status'},
    'portkey': {'/v1/analytics/graphs/requests', '/v1/analytics/graphs/tokens', '/v1/analytics/graphs/cost',
                '/v1/analytics/groups/ai-models'},
}
FORBIDDEN = ('/api/user/token', 'update_balance', '/v1/channel-balances', '/v1/generate-api-key', '/quitquitquit',
             '/v1/credits/totalSpend', '/v1/credits/spend', '/api/config', '/v1/master/keys', '/v1/master/projects')


class Fake:
    """Stands in for Client.get: answers from ``routes``, refuses any path off the allow-list."""

    def __init__(self, kind, routes):
        self.kind, self.routes, self.calls = kind, routes, []

    def __call__(self, client, path, params=None, limit=8_000_000):
        for word in FORBIDDEN:
            assert word not in path, f'forbidden path {path}'
        assert path in ALLOWED[self.kind], f'{self.kind}: path off the allow-list: {path}'
        self.calls.append({'path': path, 'params': dict(params or {}), 'auth': client.auth, 'token': client.token,
                           'address': client.address})
        answer = self.routes[path]
        if callable(answer):
            answer = answer(dict(params or {}), client)
        if isinstance(answer, Exception):
            raise answer
        return copy.deepcopy(answer)

    def paths(self):
        return [call['path'] for call in self.calls]


def serve(kind, routes):
    fake = Fake(kind, routes)
    return fake, patch.object(Client, 'get', autospec=True, side_effect=fake)


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


@contextlib.contextmanager
def opener(answer, seen=None):
    """Patch the real opener: ``answer`` is a JSON-able body or an HTTP status code."""
    raised = []

    def open_(request, timeout=None):
        assert request.get_method() == 'GET'
        if seen is not None:
            seen.append(request)
        if isinstance(answer, int):
            raised.append(urllib.error.HTTPError(request.full_url, answer, 'error', {}, io.BytesIO(b'{}')))
            raise raised[-1]
        return Reply(json.dumps(answer).encode())
    try:
        with patch.object(routers_pkg._OPENER, 'open', side_effect=open_):
            yield
    finally:
        for error in raised:
            error.close()


class Shape(unittest.TestCase):
    def assert_shape(self, result):
        self.assertEqual(set(result), TOP)
        self.assertEqual(set(result['summary']), SUMMARY)
        for name in ('models', 'providers', 'accounts'):
            self.assertIsInstance(result[name], list)
            for item in result[name]:
                self.assertEqual(set(item), ROW)
        for item in result['daily']:
            self.assertEqual(set(item), DAY)
            date.fromisoformat(item['day'])
        days = [item['day'] for item in result['daily']]
        self.assertEqual(days, sorted(days))
        for key in ('requests', 'tokens', 'fallbacks', 'accounts'):
            self.assertIsInstance(result['summary'][key], (int, float))

    def assert_refused(self, kind, token, error):
        """The error carries status 401, so the service-wide guard holds the key back."""
        rid = f'test-{kind}'
        forget_refusal(rid)
        try:
            self.assertEqual(getattr(error, 'status', None), 401)
            remember_refusal(rid, token, error)
            self.assertTrue(refused(rid, token))
            self.assertFalse(refused(rid, token + 'x'))
        finally:
            forget_refusal(rid)
        self.assertNotIn(token, str(error))


class RegistryTests(unittest.TestCase):
    def test_every_new_kind_is_discovered(self):
        found = routers()
        for kind in NEW:
            self.assertIn(kind, found)
            router = found[kind]
            self.assertFalse(router.verified)
            self.assertTrue(router.token_hint)
            self.assertTrue(router.notes.endswith('.'))
            self.assertEqual(router.notes.count('. '), 0)          # one sentence
            self.assertTrue(router.traffic or router.limits)
        for kind in ('uniapi', 'llmgateway'):
            self.assertTrue(found[kind].admin)
        for kind in ('onehub', 'donehub', 'gptload', 'tensorzero', 'helicone', 'agentgateway', 'portkey'):
            self.assertFalse(found[kind].admin)
        for kind in ('helicone', 'agentgateway'):
            self.assertIsNone(found[kind].traffic)
        for kind in ('gptload', 'uniapi', 'tensorzero', 'llmgateway', 'portkey'):
            self.assertIsNone(found[kind].limits)
        self.assertEqual({kind: found[kind].port for kind in NEW},
                         {'onehub': 3000, 'donehub': 3000, 'gptload': 3001, 'uniapi': 8000, 'tensorzero': 3000,
                          'llmgateway': 4002, 'helicone': 443, 'agentgateway': 15000, 'portkey': 443})
        for kind in ('helicone', 'portkey'):
            self.assertTrue(found[kind].extra['placeholder'].startswith('https://'))
        self.assertIn('30 minutes', found['gptload'].token_hint)

    def test_private_helpers_are_not_kinds(self):
        found = routers()
        self.assertNotIn('_hub', found)
        self.assertNotIn('_gateway', found)


class PinnedHostTests(unittest.TestCase):
    def test_only_the_vendor_hosts_over_https(self):
        hosts = ('api.helicone.ai', 'eu.api.helicone.ai')
        self.assertEqual(pinned('X', 'https://api.helicone.ai/', hosts), 'https://api.helicone.ai')
        self.assertEqual(pinned('X', 'https://eu.api.helicone.ai', hosts), 'https://eu.api.helicone.ai')
        for bad in ('http://api.helicone.ai', 'https://api.helicone.ai.evil.example', 'https://evil.example',
                    'https://api.helicone.ai:8443', 'https://user:pw@api.helicone.ai', 'https://api.helicone.ai?k=1',
                    'http://localhost:8585', ''):
            with self.assertRaises(SourceError):
                pinned('X', bad, hosts)

    def test_hosted_kinds_never_contact_another_host(self):
        def boom(*args, **kwargs):
            raise AssertionError('no request may leave for a foreign host')
        with patch.object(routers_pkg._OPENER, 'open', side_effect=boom):
            for call in (lambda: helicone.limits('https://evil.example', 'sk-helicone-x'),
                         lambda: helicone.whoami('http://api.helicone.ai', 'sk-helicone-x'),
                         lambda: portkey.traffic('https://api.portkey.ai.evil.example', 'pk', '7d'),
                         lambda: portkey.whoami('https://evil.example', 'pk')):
                with self.assertRaises(SourceError) as caught:
                    call()
                self.assertNotIn('sk-helicone-x', str(caught.exception))


# One Hub / Done Hub -----------------------------------------------------------------------------

def hub_rows():
    """LogStatisticGroupModel rows: no JSON tags, so Go field names (one-hub model/log.go)."""
    return [
        {'Date': '2026-12-08', 'ModelName': 'gpt-4o', 'RequestCount': 3, 'Quota': 250000, 'PromptTokens': 300,
         'CompletionTokens': 100, 'RequestTime': 900},
        {'Date': '2026-12-09T00:00:00Z', 'ModelName': 'gpt-4o', 'RequestCount': 1, 'Quota': 250000,
         'PromptTokens': 50, 'CompletionTokens': 50, 'RequestTime': 100},
        {'Date': '2026-12-09', 'ModelName': 'claude-x', 'RequestCount': 2, 'Quota': 500000, 'CostQuota': 400000,
         'PromptTokens': 1000, 'CompletionTokens': 200, 'RequestTime': 700},
        {'Date': '2026-11-01', 'ModelName': 'old', 'RequestCount': 9, 'Quota': 9, 'PromptTokens': 9,
         'CompletionTokens': 9},
        'junk', {'Date': None, 'ModelName': 'x'}]


def hub_user(token):
    return {'success': True, 'message': '', 'data': {
        'id': 7, 'username': 'ada', 'display_name': 'Ada', 'role': 1, 'status': 1, 'email': 'ada@example.com',
        'access_token': token, 'quota': 1_000_000, 'used_quota': 250_000, 'request_count': 42, 'group': 'vip',
        'aff_code': 'abcd'}}


STATUS = {'success': True, 'message': '', 'data': {'quota_per_unit': 500000, 'system_name': 'Hub'}}


class HubTests(Shape):
    def test_dashboard_rows_by_day_and_model(self):
        for module, kind in ((onehub, 'onehub'), (donehub, 'donehub')):
            fake, patcher = serve(kind, {'/api/user/dashboard': {'success': True, 'message': '', 'data': hub_rows()},
                                         '/api/status': STATUS})
            with patcher:
                result = module.traffic('http://localhost:3000', 'tok123', '7d', '2026-12-03', '2026-12-09')
            self.assert_shape(result)
            self.assertEqual(fake.paths(), ['/api/user/dashboard', '/api/status'])
            self.assertEqual(fake.calls[0]['auth'], 'raw')
            self.assertEqual(fake.calls[1]['token'], '')                # the public status gets no key
            self.assertEqual(result['daily'], [
                {'day': '2026-12-08', 'tokens': 400, 'requests': 3, 'cost': 0.5},
                {'day': '2026-12-09', 'tokens': 1300, 'requests': 3, 'cost': 1.5}])
            summary = result['summary']
            self.assertEqual((summary['requests'], summary['tokens'], summary['prompt'], summary['completion']),
                             (6, 1700, 1350, 350))
            self.assertAlmostEqual(summary['cost'], 2.0)
            self.assertEqual([(item['name'], item['tokens']) for item in result['models']],
                             [('claude-x', 1200), ('gpt-4o', 500)])

    def test_admin_quota_unit_and_null_rows(self):
        fake, patcher = serve('onehub', {'/api/user/dashboard': {'success': True, 'message': '', 'data': None},
                                         '/api/status': {'success': True, 'data': {'quota_per_unit': 1000}}})
        with patcher:
            result = onehub.traffic('http://localhost:3000', 'tok', '30d', '2026-11-10', '2026-12-09')
        self.assert_shape(result)
        self.assertEqual(result['summary']['requests'], 0)
        self.assertEqual(result['daily'], [])

    def test_wrong_token_is_http_200_success_false_and_refused(self):
        bad = {'success': False, 'message': '无权进行此操作，access token 无效'}
        for module, kind in ((onehub, 'onehub'), (donehub, 'donehub')):
            fake, patcher = serve(kind, {'/api/user/dashboard': bad, '/api/user/self': bad, '/api/status': STATUS})
            with patcher:
                for call in (lambda: module.traffic('http://localhost:3000', 'tok-bad', '7d'),
                             lambda: module.limits('http://localhost:3000', 'tok-bad'),
                             lambda: module.whoami('http://localhost:3000', 'tok-bad')):
                    with self.assertRaises(SourceError) as caught:
                        call()
                    self.assert_refused(kind, 'tok-bad', caught.exception)

    def test_other_failures_are_not_refusals(self):
        fake, patcher = serve('donehub', {'/api/user/self': {'success': False, 'message': '用户已被封禁'}})
        with patcher:
            with self.assertRaises(SourceError) as caught:
                donehub.limits('http://localhost:3000', 'tok')
        self.assertIsNone(caught.exception.status)
        self.assertIn('用户已被封禁', str(caught.exception))

    def test_balance_never_carries_the_access_token(self):
        token = 'a' * 32
        for module, kind in ((onehub, 'onehub'), (donehub, 'donehub')):
            fake, patcher = serve(kind, {'/api/user/self': hub_user(token), '/api/status': STATUS})
            with patcher:
                report = module.limits('http://localhost:3000', token)
                described = module.whoami('http://localhost:3000', token)
            acct = report.accounts[0]
            self.assertEqual((acct.name, acct.workspace, acct.origin), ('Ada', 'vip', 'router'))
            self.assertEqual({item['label']: item['amount'] for item in acct.extras['balances']},
                             {'Balance': 2.0, 'Used': 0.5})
            self.assertEqual(acct.extras['requests'], 42)
            self.assertNotIn(token, repr(report))
            self.assertNotIn(token, described)
            self.assertEqual(described, 'ada · balance 2.00 USD')

    def test_malformed_answers(self):
        cases = [{'/api/user/dashboard': {'success': True, 'data': {'not': 'a list'}}, '/api/status': STATUS},
                 {'/api/user/dashboard': ['no', 'envelope'], '/api/status': STATUS},
                 {'/api/user/dashboard': 'text', '/api/status': STATUS}]
        for routes in cases:
            fake, patcher = serve('onehub', routes)
            with patcher:
                with self.assertRaises(SourceError):
                    onehub.traffic('http://localhost:3000', 'tok', '7d')
        fake, patcher = serve('onehub', {'/api/user/self': {'success': True, 'data': 'x'}})
        with patcher:
            with self.assertRaises(SourceError):
                onehub.limits('http://localhost:3000', 'tok')

    def test_real_client_sends_the_token_as_it_is_over_get(self):
        seen = []
        with opener(hub_user('t' * 32), seen):
            onehub.whoami('http://localhost:3000', 'tok-raw')
        self.assertEqual(seen[0].get_header('Authorization'), 'tok-raw')
        self.assertTrue(seen[0].full_url.startswith('http://localhost:3000/api/user/self'))


# gpt-load ---------------------------------------------------------------------------------------

def aggregate(requests, ok, uncached, cache_read, output, nano):
    return {'request_count': requests, 'success_count': ok, 'failure_count': requests - ok,
            'uncached_input_tokens': uncached, 'cache_read_tokens': cache_read, 'cache_write_5m_tokens': 0,
            'cache_write_1h_tokens': 0, 'cache_write_unknown_tokens': 0, 'output_tokens': output,
            'total_tokens': uncached + cache_read + output, 'estimated_cost_nano_usd': str(nano),
            'usage_missing_count': 0, 'partial_count': 0, 'unpriced_request_count': 0, 'pricing_partial_count': 0}


def ms(day, hours=0):
    return int(datetime.combine(day, clock.min, timezone.utc).timestamp() * 1000) + hours * 3_600_000


def usage_body(params, series, width, models, summary):
    def view(metric):
        return {'dimension': 'model', 'metric': metric,
                'items': [{'model': name, 'request_count': r, 'total_tokens': t, 'estimated_cost_nano_usd': str(c)}
                          for name, r, t, c in models],
                'other': {'request_count': 0, 'total_tokens': 0, 'estimated_cost_nano_usd': '0'}}
    return {'code': 0, 'message': 'ok', 'data': {
        'granularity': 'day' if width >= 86_400_000 else 'hour', 'bucket_width_ms': width,
        'from_ms': int(params['from_ms']), 'to_ms': int(params['to_ms']), 'observed_at_ms': 0,
        'summary': summary, 'series': series,
        'distributions': {'model': {metric: view(metric) for metric in ('requests', 'tokens', 'cost')}},
        'collection_health': {'scope': 'access_key', 'dropped_total': 0, 'write_failure_total': 0,
                              'last_write_failure_at_ms': None}}}


class GptLoadTests(Shape):
    def test_week_from_one_call_with_sub_day_buckets(self):
        start, end = date(2026, 12, 3), date(2026, 12, 9)
        series = [{'bucket_start_ms': ms(date(2026, 12, 8), 6), 'bucket_end_ms': 0,
                   **aggregate(2, 2, 100, 50, 20, 1_500_000_000)},
                  {'bucket_start_ms': ms(date(2026, 12, 8), 18), 'bucket_end_ms': 0,
                   **aggregate(1, 0, 10, 0, 5, 500_000_000)},
                  {'bucket_start_ms': ms(date(2026, 12, 9), 0), 'bucket_end_ms': 0,
                   **aggregate(4, 4, 400, 0, 100, 2_000_000_000)},
                  {'bucket_start_ms': 'junk'}, 'junk']
        summary = aggregate(7, 6, 510, 50, 125, 4_000_000_000)
        fake, patcher = serve('gptload', {'/api/usage': lambda p, _: usage_body(
            p, series, 6 * 3_600_000, [('gpt-x', 6, 600, 3_000_000_000), ('claude-y', 1, 85, 1_000_000_000)],
            summary)})
        with patcher:
            result = gptload.traffic('http://localhost:3001', 'ak-1', '7d', start.isoformat(), end.isoformat())
        self.assert_shape(result)
        self.assertEqual(fake.calls, [{'path': '/api/usage', 'auth': 'bearer', 'token': 'ak-1',
                                       'address': 'http://localhost:3001',
                                       'params': {'from_ms': ms(start), 'to_ms': ms(end + timedelta(days=1))}}])
        self.assertEqual(result['daily'], [
            {'day': '2026-12-08', 'tokens': 185, 'requests': 3, 'cost': 2.0},
            {'day': '2026-12-09', 'tokens': 500, 'requests': 4, 'cost': 2.0}])
        s = result['summary']
        self.assertEqual((s['requests'], s['tokens'], s['prompt'], s['completion'], s['cached']), (7, 685, 560, 125, 50))
        self.assertAlmostEqual(s['cost'], 4.0)
        self.assertAlmostEqual(s['success_rate'], 600 / 7)
        self.assertTrue(result['estimated'])
        self.assertEqual([(m['name'], m['tokens'], m['requests'], m['cost']) for m in result['models']],
                         [('gpt-x', 600, 6, 3.0), ('claude-y', 85, 1, 1.0)])

    def test_long_period_reads_daily_slices(self):
        def answer(params, _):
            start = datetime.fromtimestamp(params['from_ms'] / 1000, timezone.utc).date()
            end = datetime.fromtimestamp(params['to_ms'] / 1000, timezone.utc).date() - timedelta(days=1)
            span = (end - start).days + 1
            if span > 30:   # the whole-range call: multi-day buckets, never used for days
                return usage_body(params, [{'bucket_start_ms': ms(start), **aggregate(99, 99, 1, 0, 1, 0)}],
                                  3 * 86_400_000, [('m', 9, 9, 9)], aggregate(9, 9, 5, 0, 4, 9_000_000_000))
            series = [{'bucket_start_ms': ms(start + timedelta(days=offset)), **aggregate(1, 1, 10, 0, 0, 0)}
                      for offset in range(span)]
            return usage_body(params, series, 86_400_000, [], aggregate(span, span, 10 * span, 0, 0, 0))
        fake, patcher = serve('gptload', {'/api/usage': answer})
        with patcher:
            result = gptload.traffic('http://localhost:3001', 'admin', '90d', '2026-09-11', '2026-12-09')
        self.assert_shape(result)
        self.assertEqual(len(fake.calls), 1 + 3)
        self.assertEqual(len(result['daily']), 90)
        self.assertEqual(sum(day['requests'] for day in result['daily']), 90)
        self.assertEqual(result['summary']['requests'], 9)          # totals come from the whole-range call
        for call in fake.calls[1:]:
            self.assertLessEqual(call['params']['to_ms'] - call['params']['from_ms'], 30 * 86_400_000)

    def test_empty_key_is_never_sent(self):
        def boom(*args, **kwargs):
            raise AssertionError('an empty key must not be sent')
        with patch.object(routers_pkg._OPENER, 'open', side_effect=boom):
            for token in ('', '   ', None):
                with self.assertRaises(SourceError):
                    gptload.traffic('http://localhost:3001', token, '7d')
                with self.assertRaises(SourceError):
                    gptload.whoami('http://localhost:3001', token)

    def test_wrong_key_lock_and_forbidden(self):
        with opener(401):
            with self.assertRaises(SourceError) as caught:
                gptload.traffic('http://localhost:3001', 'wrong-key', '7d')
        self.assertIn('30', str(caught.exception))
        self.assert_refused('gptload', 'wrong-key', caught.exception)
        with opener(429):
            with self.assertRaises(SourceError) as caught:
                gptload.whoami('http://localhost:3001', 'k')
        self.assertEqual(caught.exception.status, 429)
        with opener(403):
            with self.assertRaises(SourceError) as caught:
                gptload.whoami('http://localhost:3001', 'k')
        self.assertEqual(caught.exception.status, 403)

    def test_session_and_malformed_answers(self):
        for principal, expected in (('admin', 'admin key · all traffic'), ('access_key', 'access key · its own traffic')):
            fake, patcher = serve('gptload', {'/api/auth/session': {'code': 0, 'message': 'ok', 'data': {
                'authenticated': True, 'principal_type': principal}}})
            with patcher:
                self.assertEqual(gptload.whoami('http://localhost:3001', 'k'), expected)
            self.assertEqual(fake.calls[0]['auth'], 'bearer')
        for body in ({'code': 'UNAUTHORIZED', 'message': 'x'}, {'code': 0, 'data': []}, [], 'x',
                     {'code': 0, 'data': {'authenticated': False, 'principal_type': 'admin'}}):
            fake, patcher = serve('gptload', {'/api/auth/session': body, '/api/usage': body})
            with patcher:
                with self.assertRaises(SourceError):
                    gptload.whoami('http://localhost:3001', 'k')
        fake, patcher = serve('gptload', {'/api/usage': {'code': 0, 'data': {'summary': 'x', 'series': 'y',
                                                                              'distributions': 3}}})
        with patcher:
            result = gptload.traffic('http://localhost:3001', 'k', '7d', '2026-12-03', '2026-12-09')
        self.assert_shape(result)
        self.assertEqual(result['summary']['requests'], 0)


# uni-api ----------------------------------------------------------------------------------------

def token_usage(*rows):
    return {'usage': [{'api_key_prefix': f'sk-abcd...{key}', 'model': model, 'total_prompt_tokens': p,
                       'total_completion_tokens': c, 'total_tokens': p + c, 'request_count': r}
                      for key, model, p, c, r in rows],
            'query_details': {'api_key_filter': None, 'model_filter': None, 'start_datetime': 1, 'end_datetime': 2}}


class UniApiTests(Shape):
    def test_models_summed_across_keys(self):
        body = token_usage(('wxyz', 'gpt-x', 100, 50, 3), ('qrst', 'gpt-x', 10, 5, 1), ('wxyz', 'claude-y', 1000, 0, 2))
        body['usage'].append('junk')
        fake, patcher = serve('uniapi', {'/v1/token_usage': body})
        with patcher:
            result = uniapi.traffic('http://localhost:8000', 'sk-admin', '7d', '2026-12-03', '2026-12-09')
        self.assert_shape(result)
        begin = int(datetime.combine(date(2026, 12, 3), clock.min).timestamp())
        finish = int(datetime.combine(date(2026, 12, 10), clock.min).timestamp())
        self.assertEqual(fake.calls[0]['params'], {'start_datetime': begin, 'end_datetime': finish})
        self.assertEqual(fake.calls[0]['auth'], 'bearer')
        self.assertEqual([(m['name'], m['requests'], m['tokens'], m['prompt']) for m in result['models']],
                         [('claude-y', 2, 1000, 1000), ('gpt-x', 4, 165, 110)])
        s = result['summary']
        self.assertEqual((s['requests'], s['tokens'], s['prompt'], s['completion'], s['cost']), (6, 1165, 1110, 55, None))
        self.assertEqual(result['daily'], [])
        self.assertNotIn('sk-abcd', repr(result))

    def test_disabled_database_is_empty(self):
        fake, patcher = serve('uniapi', {'/v1/token_usage': {'usage': [], 'query_details': {}}})
        with patcher:
            result = uniapi.traffic('http://localhost:8000', 'sk', '30d')
            self.assertEqual(uniapi.whoami('http://localhost:8000', 'sk'), 'admin key · 0 requests in 24 hours')
        self.assert_shape(result)
        self.assertEqual(fake.calls[1]['params'], {'last_n_days': 1})

    def test_403_is_a_refused_key(self):
        for code in (403, 401):
            with opener(code):
                with self.assertRaises(SourceError) as caught:
                    uniapi.traffic('http://localhost:8000', 'sk-user', '7d')
            self.assert_refused('uniapi', 'sk-user', caught.exception)
        with opener(503):
            with self.assertRaises(SourceError) as caught:
                uniapi.whoami('http://localhost:8000', 'sk')
        self.assertEqual(caught.exception.status, 503)

    def test_malformed(self):
        for body in ({'usage': 'x'}, [], {'stats': {}}, None):
            fake, patcher = serve('uniapi', {'/v1/token_usage': body})
            with patcher:
                with self.assertRaises(SourceError):
                    uniapi.traffic('http://localhost:8000', 'sk', '7d')


# TensorZero -------------------------------------------------------------------------------------

def tz_point(day, model, inp, out, count, cost=None):
    return {'period_start': f'{day}T00:00:00Z', 'model_name': model, 'input_tokens': inp, 'output_tokens': out,
            'count': count, 'cost': cost, 'count_with_cost': count if cost is not None else 0}


class TensorZeroTests(Shape):
    def test_days_are_filtered_to_the_range(self):
        data = [tz_point('2026-12-09', 'gpt-x', 100, 20, 2, 0.5), tz_point('2026-12-08', 'gpt-x', 10, 5, 1, 0.25),
                tz_point('2026-12-08', 'llama', 1000, 100, 4), tz_point('2026-11-01', 'old', 9, 9, 9, 9.0),
                {'period_start': 'junk', 'model_name': 'x'}, 'junk']
        fake, patcher = serve('tensorzero', {'/internal/models/usage': {'data': data}})
        with patcher:
            result = tensorzero.traffic('http://localhost:3000', '', '7d', '2026-12-03', '2026-12-09')
        self.assert_shape(result)
        today = datetime.now(timezone.utc).date()
        periods = max(1, min(366, (max(today, date(2026, 12, 9)) - date(2026, 12, 3)).days + 1))
        self.assertEqual(fake.calls[0]['params'], {'time_window': 'day', 'max_periods': periods})
        self.assertEqual(fake.calls[0]['token'], '')
        self.assertEqual(result['daily'], [
            {'day': '2026-12-08', 'tokens': 1115, 'requests': 5, 'cost': 0.25},
            {'day': '2026-12-09', 'tokens': 120, 'requests': 2, 'cost': 0.5}])
        self.assertAlmostEqual(result['summary']['cost'], 0.75)
        self.assertEqual([m['name'] for m in result['models']], ['llama', 'gpt-x'])
        self.assertIsNone(result['models'][0]['cost'])

    def test_unpriced_cost_is_none_and_errors(self):
        fake, patcher = serve('tensorzero', {'/internal/models/usage': {'data': [tz_point('2026-12-09', 'm', 1, 1, 1)]}})
        with patcher:
            result = tensorzero.traffic('http://localhost:3000', 'sk-t0-abc', '1d', '2026-12-09', '2026-12-09')
            self.assertIn('1 models', tensorzero.whoami('http://localhost:3000', 'sk-t0-abc'))
        self.assertIsNone(result['summary']['cost'])
        with opener(401):
            with self.assertRaises(SourceError) as caught:
                tensorzero.traffic('http://localhost:3000', 'sk-t0-bad', '7d')
        self.assert_refused('tensorzero', 'sk-t0-bad', caught.exception)
        with opener(404):
            with self.assertRaises(SourceError) as caught:
                tensorzero.whoami('http://localhost:3000', '')
        self.assertIn('/internal/models/usage', str(caught.exception))
        for body in ({'data': 'x'}, [], {'rows': []}):
            fake, patcher = serve('tensorzero', {'/internal/models/usage': body})
            with patcher:
                with self.assertRaises(SourceError):
                    tensorzero.traffic('http://localhost:3000', '', '7d')


# LLM Gateway ------------------------------------------------------------------------------------

def lg_row(day, model, provider, requests, errors, inp, out, cached, cost):
    return {'date': day, 'userId': None, 'userName': None, 'userEmail': None, 'projectId': None,
            'projectName': None, 'apiKeyId': None, 'apiKeyName': None, 'model': model, 'provider': provider,
            'requestCount': requests, 'errorCount': errors, 'inputTokens': inp, 'outputTokens': out,
            'totalTokens': inp + out, 'cachedTokens': cached, 'reasoningTokens': 0, 'cost': cost,
            'inputCost': cost / 2, 'outputCost': cost / 2}


class LlmGatewayTests(Shape):
    def test_pages_days_models_providers(self):
        pages = {0: {'from': '2026-12-03', 'to': '2026-12-09', 'granularity': 'day', 'groupBy': ['model', 'provider'],
                     'rows': [lg_row('2026-12-08', 'gpt-x', 'openai', 10, 1, 1000, 200, 100, 1.5), 'junk'],
                     'pagination': {'limit': 10000, 'offset': 0, 'hasMore': True}},
                 10000: {'rows': [lg_row('2026-12-09', 'gpt-x', 'azure', 5, 0, 500, 100, 0, 0.5),
                                  lg_row('2026-12-09', 'claude-y', 'anthropic', 5, 1, 3000, 300, 0, 2.0),
                                  lg_row(None, 'total', 'x', 1, 0, 1, 1, 0, 0.0)],
                         'pagination': {'limit': 10000, 'offset': 10000, 'hasMore': False}}}
        fake, patcher = serve('llmgateway', {'/v1/master/usage': lambda p, _: pages[p['offset']]})
        with patcher:
            result = llmgateway.traffic('https://internal.llmgateway.io', 'llmgmk_x', '7d', '2026-12-03', '2026-12-09')
        self.assert_shape(result)
        self.assertEqual(fake.calls[0]['params'], {'from': '2026-12-03', 'to': '2026-12-09', 'granularity': 'day',
                                                   'groupBy': 'model,provider', 'limit': 10000, 'offset': 0})
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(result['daily'], [{'day': '2026-12-08', 'tokens': 1200, 'requests': 10, 'cost': 1.5},
                                           {'day': '2026-12-09', 'tokens': 3900, 'requests': 10, 'cost': 2.5}])
        s = result['summary']
        self.assertEqual((s['requests'], s['tokens'], s['cached']), (20, 5100, 100))
        self.assertAlmostEqual(s['success_rate'], 90.0)
        self.assertEqual([m['name'] for m in result['models']], ['claude-y', 'gpt-x'])
        self.assertEqual([(p['name'], p['provider']) for p in result['providers']],
                         [('anthropic', 'anthropic'), ('openai', 'openai'), ('azure', 'azure')])

    def test_errors_and_whoami(self):
        fake, patcher = serve('llmgateway', {'/v1/master/usage': {'rows': [lg_row(None, None, None, 7, 0, 1, 1, 0, 0.1)],
                                                                  'pagination': {'hasMore': False}}})
        with patcher:
            self.assertEqual(llmgateway.whoami('http://localhost:4002', 'k'), 'master key · 7 requests in 7 days')
        self.assertEqual(fake.calls[0]['params']['groupBy'], '')
        self.assertEqual(fake.calls[0]['params']['granularity'], 'total')
        with opener(401):
            with self.assertRaises(SourceError) as caught:
                llmgateway.traffic('http://localhost:4002', 'llmgmk_bad', '7d')
        self.assert_refused('llmgateway', 'llmgmk_bad', caught.exception)
        with opener(403):
            with self.assertRaises(SourceError) as caught:
                llmgateway.whoami('http://localhost:4002', 'k')
        self.assertIn('Enterprise', str(caught.exception))
        for body in ({'rows': 'x'}, [], {'data': []}):
            fake, patcher = serve('llmgateway', {'/v1/master/usage': body})
            with patcher:
                with self.assertRaises(SourceError):
                    llmgateway.traffic('http://localhost:4002', 'k', '7d')

    def test_paging_is_capped(self):
        endless = {'rows': [], 'pagination': {'hasMore': True}}
        fake, patcher = serve('llmgateway', {'/v1/master/usage': endless})
        with patcher:
            llmgateway.traffic('http://localhost:4002', 'k', 'all', '2020-01-01', '2026-12-09')
        self.assertEqual(len(fake.calls), llmgateway.MAX_PAGES)
        self.assertEqual(fake.calls[0]['params']['from'], '2025-12-10')


# Helicone ---------------------------------------------------------------------------------------

class HeliconeTests(unittest.TestCase):
    def test_balance_in_usd(self):
        fake, patcher = serve('helicone', {'/v1/credits/balance': {
            'data': {'totalCreditsPurchased': 50.0, 'balance': 12.345}, 'error': None}})
        with patcher:
            report = helicone.limits('https://api.helicone.ai', 'sk-helicone-r')
            described = helicone.whoami('https://eu.api.helicone.ai/', 'sk-helicone-r')
        acct = report.accounts[0]
        self.assertEqual({b['label']: b['amount'] for b in acct.extras['balances']}, {'Balance': 12.345, 'Purchased': 50.0})
        self.assertEqual(acct.origin, 'router')
        self.assertEqual(described, 'credits 12.35 USD')
        self.assertEqual([c['address'] for c in fake.calls], ['https://api.helicone.ai', 'https://eu.api.helicone.ai'])
        self.assertEqual({c['auth'] for c in fake.calls}, {'bearer'})
        self.assertNotIn('sk-helicone-r', repr(report))

    def test_refusal_and_malformed(self):
        with opener(401):
            with self.assertRaises(SourceError) as caught:
                helicone.limits('https://api.helicone.ai', 'sk-helicone-bad')
        HubTests.assert_refused(self, 'helicone', 'sk-helicone-bad', caught.exception)
        for body in ({'data': None, 'error': 'Failed to fetch wallet state'}, {'data': 'x'}, [], {'data': {}, 'error': 'x'}):
            fake, patcher = serve('helicone', {'/v1/credits/balance': body})
            with patcher:
                with self.assertRaises(SourceError):
                    helicone.limits('https://api.helicone.ai', 'k')
        fake, patcher = serve('helicone', {'/v1/credits/balance': {'data': {'balance': 'x'}, 'error': None}})
        with patcher:
            with self.assertRaises(SourceError):
                helicone.whoami('https://api.helicone.ai', 'k')

    def test_real_request_goes_to_the_pinned_host(self):
        seen = []
        with opener({'data': {'totalCreditsPurchased': 1, 'balance': 1}, 'error': None}, seen):
            helicone.whoami('https://api.helicone.ai', 'sk-helicone-r')
        self.assertEqual(seen[0].full_url, 'https://api.helicone.ai/v1/credits/balance')
        self.assertEqual(seen[0].get_header('Authorization'), 'Bearer sk-helicone-r')


# agentgateway -----------------------------------------------------------------------------------

def budget(key, name, unit, amount, used, remaining, exceeded=False, end=1_800_000_000_000, duration=86_400_000,
           action='Block'):
    return {'apiKeyName': key, 'name': name, 'limit': {'unit': unit, 'amount': amount},
            'usage': {'used': used, 'remaining': remaining, 'exceeded': exceeded},
            'window': {'start': 1_700_000_000_000, 'end': end, 'durationMs': duration, 'expired': False},
            'onBudgetExceeded': action, 'updatedAt': 1_700_000_000_000}


class AgentGatewayTests(unittest.TestCase):
    def test_budgets_become_windows_per_key(self):
        body = {'observedAt': 1_765_000_000_000, 'budgets': [
            budget('team-a', 'daily', 'USD', '10', '2.5', '7.5'),
            budget('team-a', 'tokens', 'Tokens', '1000000', '1000000', '0', exceeded=True),
            budget('team-b', 'forever', 'USD', '100', '0', '100', end=None, duration=None), 'junk']}
        fake, patcher = serve('agentgateway', {'/api/budgets/status': body})
        with patcher:
            report = agentgateway.limits('http://localhost:15000', '')
            described = agentgateway.whoami('http://localhost:15000', '')
        self.assertEqual(described, '3 budgets for 2 API keys')
        self.assertEqual(fake.calls[0]['token'], '')
        accounts = {acct.name: acct for acct in report.accounts}
        a, b = accounts['team-a'], accounts['team-b']
        self.assertEqual([(w.label, w.minutes, w.general) for w in a.windows],
                         [('daily', 1440, False), ('tokens', 1440, False)])
        self.assertAlmostEqual(a.windows[0].remaining, 75.0)
        self.assertEqual(a.windows[0].reset, 1_800_000_000)
        self.assertTrue(a.extras['limit_reached'])
        self.assertIn('tokens', a.note)
        self.assertEqual({x['label']: x['amount'] for x in a.extras['balances']}, {'daily left': 7.5})
        self.assertEqual((b.windows[0].minutes, b.windows[0].reset), (None, None))

    def test_malformed(self):
        for body in ({'budgets': 'x'}, [], {'observedAt': 1}):
            fake, patcher = serve('agentgateway', {'/api/budgets/status': body})
            with patcher:
                with self.assertRaises(SourceError):
                    agentgateway.limits('http://localhost:15000', '')
        fake, patcher = serve('agentgateway', {'/api/budgets/status': {'budgets': [
            {'apiKeyName': 'k', 'limit': 'x', 'usage': None, 'window': 3}]}})
        with patcher:
            report = agentgateway.limits('http://localhost:15000', '')
        self.assertEqual(report.accounts[0].windows, [])
        self.assertTrue(report.accounts[0].note)

    def test_no_key_means_no_header(self):
        seen = []
        with opener({'observedAt': 0, 'budgets': []}, seen):
            agentgateway.whoami('http://localhost:15000', 'typed-by-mistake')
        self.assertIsNone(seen[0].get_header('Authorization'))
        self.assertEqual(seen[0].full_url, 'http://localhost:15000/api/budgets/status')


# Portkey ----------------------------------------------------------------------------------------

def graph(total, points, avg=None):
    out = {'summary': {'total': total}, 'data_points': [{'timestamp': t, 'total': v} for t, v in points],
           'object': 'analytics-graph'}
    if avg is not None:
        out['summary']['avg'] = avg
    return out


class PortkeyTests(Shape):
    def test_graphs_and_models(self):
        local = datetime(2026, 12, 8, 12, 0).astimezone().isoformat()
        later = datetime(2026, 12, 9, 12, 0).astimezone().isoformat()
        routes = {
            '/v1/analytics/graphs/requests': graph(7, [(local, 4), (later, 3), ('junk', 1)]),
            '/v1/analytics/graphs/tokens': graph(700, [(local, 400), (later, 300)], 100),
            '/v1/analytics/graphs/cost': graph(250, [(local, 150), (later, 100)], 35),
            '/v1/analytics/groups/ai-models': {'object': 'list', 'total': 2, 'data': [
                {'ai_model': 'gpt-x', 'requests': '5', 'object': 'analytics-group'},
                {'ai_model': 'claude-y', 'requests': '2', 'object': 'analytics-group'}, 'junk']}}
        fake, patcher = serve('portkey', routes)
        with patcher:
            result = portkey.traffic('https://api.portkey.ai/v1', 'pk-ws', '7d', '2026-12-03', '2026-12-09')
        self.assert_shape(result)
        self.assertEqual({c['address'] for c in fake.calls}, {'https://api.portkey.ai'})
        self.assertEqual({c['auth'] for c in fake.calls}, {'header:x-portkey-api-key'})
        params = fake.calls[0]['params']
        self.assertEqual(params['include_all_workspaces'], 'true')
        self.assertEqual(datetime.fromisoformat(params['time_of_generation_min']),
                         datetime.combine(date(2026, 12, 3), clock.min).astimezone())
        self.assertEqual(datetime.fromisoformat(params['time_of_generation_max']),
                         datetime.combine(date(2026, 12, 9), clock.max.replace(microsecond=0)).astimezone())
        s = result['summary']
        self.assertEqual((s['requests'], s['tokens']), (7, 700))
        self.assertAlmostEqual(s['cost'], 2.5)
        self.assertEqual(result['daily'], [{'day': '2026-12-08', 'tokens': 400, 'requests': 4, 'cost': 1.5},
                                           {'day': '2026-12-09', 'tokens': 300, 'requests': 3, 'cost': 1.0}])
        self.assertEqual([(m['name'], m['requests']) for m in result['models']], [('gpt-x', 5), ('claude-y', 2)])

    def test_coarse_buckets_keep_totals_but_no_days(self):
        week = [(datetime(2026, 11, 2).astimezone().isoformat(), 10),
                (datetime(2026, 11, 9).astimezone().isoformat(), 20)]
        single = [(datetime(2026, 11, 2).astimezone().isoformat(), 30)]
        for points in (week, single):
            routes = {'/v1/analytics/graphs/requests': graph(30, points), '/v1/analytics/graphs/tokens': graph(3000, points),
                      '/v1/analytics/graphs/cost': graph(500, points),
                      '/v1/analytics/groups/ai-models': {'object': 'list', 'total': 0, 'data': []}}
            fake, patcher = serve('portkey', routes)
            with patcher:
                result = portkey.traffic('https://api.portkey.ai', 'pk', '30d', '2026-11-01', '2026-11-30')
            self.assert_shape(result)
            self.assertEqual(result['daily'], [])
            self.assertEqual((result['summary']['requests'], result['summary']['tokens']), (30, 3000))
            self.assertAlmostEqual(result['summary']['cost'], 5.0)

    def test_refusal_and_malformed(self):
        for code in (401, 403):
            with opener(code):
                with self.assertRaises(SourceError) as caught:
                    portkey.whoami('https://api.portkey.ai', 'pk-bad')
            self.assert_refused('portkey', 'pk-bad', caught.exception)
        fake, patcher = serve('portkey', {'/v1/analytics/graphs/requests': {'summary': 'x', 'data_points': []}})
        with patcher:
            with self.assertRaises(SourceError):
                portkey.whoami('https://api.portkey.ai', 'pk')
        routes = {'/v1/analytics/graphs/requests': graph(1, []), '/v1/analytics/graphs/tokens': graph(2, []),
                  '/v1/analytics/graphs/cost': graph(3, []), '/v1/analytics/groups/ai-models': SourceError('x', status=500)}
        fake, patcher = serve('portkey', routes)
        with patcher:
            result = portkey.traffic('https://api.portkey.ai', 'pk', '7d')
        self.assert_shape(result)
        self.assertEqual(result['models'], [])

    def test_real_request_uses_the_header(self):
        seen = []
        with opener(graph(3, []), seen):
            self.assertEqual(portkey.whoami('https://api.portkey.ai', 'pk-ws'), '3 requests in 7 days')
        self.assertTrue(seen[0].full_url.startswith('https://api.portkey.ai/v1/analytics/graphs/requests?'))
        self.assertEqual(seen[0].get_header('X-portkey-api-key'), 'pk-ws')
        self.assertIsNone(seen[0].get_header('Authorization'))


if __name__ == '__main__':
    unittest.main()
