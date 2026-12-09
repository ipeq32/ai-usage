import contextlib
import copy
import io
import time
import unittest
import urllib.error
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from ai_usage import routers as routers_pkg
from ai_usage.local import SourceError
from ai_usage.routers import Client, routers
from ai_usage.routers import bifrost, cliproxy, litellm, newapi, oneapi

TOP = {'address', 'summary', 'estimated', 'models', 'providers', 'accounts', 'daily'}
SUMMARY = {'requests', 'tokens', 'prompt', 'completion', 'cached', 'cost', 'success_rate', 'latency_ms',
           'fallbacks', 'accounts'}
ROW = {'name', 'provider', 'requests', 'tokens', 'prompt', 'completion', 'cached', 'cost', 'latency_ms', 'last_used'}
DAY = {'day', 'tokens', 'requests', 'cost'}

ALLOWED = {
    'litellm': {'/user/daily/activity', '/key/info'},
    'newapi': {'/api/data/self', '/api/log/self/stat', '/api/user/self', '/api/status'},
    'oneapi': {'/api/user/dashboard', '/api/user/self', '/api/status'},
    'cliproxy': {'/v0/management/auth-files'},
    'bifrost': {'/api/logs/stats', '/api/logs/histogram/cost', '/api/logs/histogram/tokens',
                '/api/logs/histogram/models', '/api/logs/rankings'},
}
FORBIDDEN = ('/usage-queue', 'update_balance', '/plugins/', '/api/user/token')


class Fake:
    """Stands in for Client.get: answers from ``routes`` and refuses any path off the allow-list."""

    def __init__(self, kind, routes):
        self.kind, self.routes, self.calls = kind, routes, []

    def __call__(self, client, path, params=None, limit=8_000_000):
        for word in FORBIDDEN:
            assert word not in path, f'forbidden path {path}'
        assert path in ALLOWED[self.kind], f'{self.kind}: path off the allow-list: {path}'
        self.calls.append({'path': path, 'params': dict(params or {}), 'auth': client.auth, 'token': client.token})
        answer = self.routes[path]
        if callable(answer):
            return answer(dict(params or {}), client)
        if isinstance(answer, Exception):
            raise answer
        return copy.deepcopy(answer)

    def paths(self):
        return [call['path'] for call in self.calls]


def serve(kind, routes):
    fake = Fake(kind, routes)
    return fake, patch.object(Client, 'get', autospec=True, side_effect=fake)


@contextlib.contextmanager
def http_error(code):
    """Make the real Client.get see an HTTP error, so its own message is what the reader parses."""
    raised = []

    def opener(request, timeout=None):
        assert request.get_method() == 'GET'
        raised.append(urllib.error.HTTPError(request.full_url, code, 'error', {}, io.BytesIO(b'{}')))
        raise raised[-1]
    try:
        with patch.object(routers_pkg._OPENER, 'open', side_effect=opener):
            yield
    finally:
        for error in raised:
            error.close()


class Shape(unittest.TestCase):
    def assert_shape(self, result):
        self.assertEqual(set(result), TOP)
        self.assertEqual(set(result['summary']), SUMMARY)
        for name in ('models', 'providers', 'accounts'):
            for item in result[name]:
                self.assertEqual(set(item), ROW)
            self.assertIsInstance(result[name], list)
        for item in result['daily']:
            self.assertEqual(set(item), DAY)
            date.fromisoformat(item['day'])
        days = [item['day'] for item in result['daily']]
        self.assertEqual(days, sorted(days))
        for key in ('requests', 'tokens', 'fallbacks', 'accounts'):
            self.assertIsInstance(result['summary'][key], (int, float))


class RegistryTests(unittest.TestCase):
    def test_all_five_kinds_are_discovered(self):
        found = routers()
        for kind in ('litellm', 'newapi', 'oneapi', 'cliproxy', 'bifrost'):
            self.assertIn(kind, found)
            router = found[kind]
            self.assertFalse(router.verified)
            self.assertTrue(router.token_hint)
            self.assertTrue(router.notes.endswith('.'))
            self.assertEqual(router.notes.count('. '), 0)          # one sentence
        self.assertIsNone(found['cliproxy'].traffic)
        self.assertTrue(found['cliproxy'].admin)
        self.assertIn('30 minutes', found['cliproxy'].token_hint)
        self.assertTrue(found['bifrost'].admin)
        self.assertIsNone(found['bifrost'].limits)
        self.assertIn('usage:read', found['newapi'].token_hint)
        self.assertEqual((found['litellm'].port, found['newapi'].port, found['oneapi'].port,
                          found['cliproxy'].port, found['bifrost'].port), (4000, 3000, 3000, 8317, 8080))

    def test_real_client_sends_get_only_and_reports_http_status(self):
        with http_error(401):
            with self.assertRaises(SourceError) as caught:
                Client('X', 'http://localhost:1', 'secret').get('/a')
        self.assertIn('(HTTP 401)', str(caught.exception))
        self.assertNotIn('secret', str(caught.exception))


def litellm_page(day_rows, page, has_more, meta):
    return {'results': day_rows, 'metadata': {**meta, 'page': page, 'total_pages': 2, 'has_more': has_more}}


def metrics(spend, prompt, completion, ok, failed, cached=0, ms=0, timed=0):
    return {'spend': spend, 'prompt_tokens': prompt, 'completion_tokens': completion,
            'total_tokens': prompt + completion, 'cache_read_input_tokens': cached, 'successful_requests': ok,
            'failed_requests': failed, 'api_requests': ok + failed, 'total_response_time_ms': ms,
            'timed_requests': timed}


def meta_of(*items):
    total = {}
    for item in items:
        for key, value in item.items():
            total[key] = total.get(key, 0) + value
    return {'total_spend': total['spend'], 'total_prompt_tokens': total['prompt_tokens'],
            'total_completion_tokens': total['completion_tokens'], 'total_tokens': total['total_tokens'],
            'total_api_requests': total['api_requests'], 'total_successful_requests': total['successful_requests'],
            'total_failed_requests': total['failed_requests'],
            'total_cache_read_input_tokens': total['cache_read_input_tokens'],
            'total_response_time_ms': total['total_response_time_ms'], 'total_timed_requests': total['timed_requests']}


class LiteLLMTests(Shape):
    def test_pages_split_a_day_and_are_merged(self):
        a = metrics(1.0, 100, 50, 3, 1, cached=10, ms=4000, timed=4)
        b = metrics(0.5, 40, 10, 1, 0, ms=1000, timed=1)
        c = metrics(2.0, 300, 100, 5, 0, cached=20, ms=5000, timed=5)
        page1 = litellm_page([{'date': '2026-12-02', 'metrics': a, 'breakdown': {
            'models': {'gpt-x': {'metrics': a, 'metadata': {}}}, 'providers': {'openai': {'metrics': a}}}}],
            1, True, meta_of(a))
        page2 = litellm_page([
            {'date': '2026-12-02', 'metrics': b, 'breakdown': {
                'models': {'gpt-x': {'metrics': b}}, 'providers': {'openai': {'metrics': b}}}},
            {'date': '2026-12-01', 'metrics': c, 'breakdown': {
                'models': {'claude-y': {'metrics': c}}, 'providers': {'anthropic': {'metrics': c}}}},
            'junk', {'date': None}], 2, False, meta_of(b, c))
        pages = {1: page1, 2: page2}
        fake, patcher = serve('litellm', {'/user/daily/activity': lambda params, _: pages[params['page']]})
        with patcher:
            result = litellm.traffic('http://localhost:4000', 'sk-user', '7d', '2026-11-30', '2026-12-06')
        self.assert_shape(result)
        self.assertEqual([call['params'] for call in fake.calls], [
            {'start_date': '2026-11-30', 'end_date': '2026-12-06', 'page': 1, 'page_size': 1000},
            {'start_date': '2026-11-30', 'end_date': '2026-12-06', 'page': 2, 'page_size': 1000}])
        self.assertEqual({call['auth'] for call in fake.calls}, {'bearer'})
        self.assertEqual(result['daily'], [
            {'day': '2026-12-01', 'tokens': 400, 'requests': 5, 'cost': 2.0},
            {'day': '2026-12-02', 'tokens': 200, 'requests': 5, 'cost': 1.5}])
        summary = result['summary']
        self.assertEqual((summary['requests'], summary['tokens'], summary['prompt'], summary['completion'],
                          summary['cached']), (10, 600, 440, 160, 30))
        self.assertAlmostEqual(summary['cost'], 3.5)
        self.assertAlmostEqual(summary['success_rate'], 90.0)
        self.assertAlmostEqual(summary['latency_ms'], 1000.0)
        self.assertEqual([(item['name'], item['tokens'], item['requests']) for item in result['models']],
                         [('claude-y', 400, 5), ('gpt-x', 200, 5)])
        self.assertEqual([item['name'] for item in result['providers']], ['anthropic', 'openai'])

    def test_pagination_is_capped(self):
        endless = litellm_page([], 1, True, {})
        fake, patcher = serve('litellm', {'/user/daily/activity': endless})
        with patcher:
            result = litellm.traffic('http://localhost:4000', 'sk', 'all', '2020-01-01', '2026-12-09')
        self.assertEqual(len(fake.calls), litellm.MAX_PAGES)
        self.assertEqual(fake.calls[0]['params']['start_date'], '2025-12-10')     # 'all' is the last 365 days
        self.assertIsNone(result['summary']['cost'])
        self.assertIsNone(result['summary']['success_rate'])
        self.assert_shape(result)

    def test_service_account_key_gets_an_explained_403(self):
        with http_error(403):
            with self.assertRaises(SourceError) as caught:
                litellm.traffic('http://localhost:4000', 'sk-svc', '30d', '2026-11-10', '2026-12-09')
        self.assertIn('user_id', str(caught.exception))
        self.assertIn('LiteLLM', str(caught.exception))

    def test_key_budget_becomes_a_window_kept_off_the_icon(self):
        reset = '2027-01-01T00:00:00Z'
        info = {'key': 'echoed', 'info': {'key_alias': 'laptop', 'spend': 12.5, 'max_budget': 50.0,
                                          'budget_duration': '30d', 'budget_reset_at': reset, 'user_id': 'u1',
                                          'models': ['a', 'b']}}
        fake, patcher = serve('litellm', {'/key/info': info})
        with patcher:
            report = litellm.limits('https://proxy.example', 'sk-user')
            described = litellm.whoami('https://proxy.example', 'sk-user')
        self.assertEqual([call['params'] for call in fake.calls], [{}, {}])     # never ?key=
        [acct] = report.accounts
        [item] = acct.windows
        self.assertEqual((item.minutes, item.remaining, item.general), (43200, 75.0, False))
        self.assertEqual(item.reset, int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp()))
        self.assertEqual(acct.origin, 'router')
        self.assertEqual({entry['label']: entry['amount'] for entry in acct.extras['balances']},
                         {'Budget': 50.0, 'Spend': 12.5})
        self.assertEqual(described, 'laptop · 2 models · budget 12.50/50 USD')
        self.assertEqual(litellm.minutes('1h'), 60)
        self.assertIsNone(litellm.minutes('soon'))

    def test_master_key_without_a_row(self):
        fake, patcher = serve('litellm', {'/key/info': SourceError('LiteLLM: uç nokta bulunamadı (HTTP 404); x'),
                                          '/user/daily/activity': litellm_page([], 1, False, {})})
        with patcher:
            report = litellm.limits('http://localhost:4000', 'sk-master')
            described = litellm.whoami('http://localhost:4000', 'sk-master')
        self.assertEqual(report.accounts, [])
        self.assertTrue(report.notes)
        self.assertEqual(described, 'admin key · no key budget')

    def test_malformed_answers_are_source_errors(self):
        for body in ([], {'results': 'x'}, 'text'):
            fake, patcher = serve('litellm', {'/user/daily/activity': body, '/key/info': {'info': None}})
            with patcher, self.assertRaises(SourceError):
                litellm.traffic('http://localhost:4000', 'sk', '7d', '2026-12-01', '2026-12-07')
            with patcher, self.assertRaises(SourceError):
                litellm.limits('http://localhost:4000', 'sk')


def local_noon(day):
    return int(datetime.combine(date.fromisoformat(day), datetime.min.time()).timestamp()) + 12 * 3600


class NewAPITests(Shape):
    def routes(self, buckets, stat=None, status=None):
        return {
            '/api/data/self': {'success': True, 'message': '', 'data': buckets},
            '/api/log/self/stat': stat or {'success': True, 'message': '', 'data': {'quota': 1_500_000, 'rpm': 0, 'tpm': 0}},
            '/api/status': status or {'success': True, 'data': {'quota_per_unit': 500000}},
            '/api/user/self': {'success': True, 'data': {'id': 7, 'username': 'ada', 'quota': 2_500_000,
                                                         'used_quota': 1_000_000, 'request_count': 42}},
        }

    def test_hourly_buckets_sum_to_local_days_and_models(self):
        stat = {'success': True, 'data': {'quota': 9_000_000}}      # a log that disagrees is not used
        buckets = [
            {'model_name': 'gpt-x', 'created_at': local_noon('2026-12-01'), 'count': 2, 'token_used': 300,
             'quota': 500_000, 'cache_read_tokens': 10},
            {'model_name': 'gpt-x', 'created_at': local_noon('2026-12-01') + 3600, 'count': 1, 'token_used': 100,
             'quota': 250_000, 'cache_read_tokens': 0},
            {'model_name': 'claude-y', 'created_at': local_noon('2026-12-02'), 'count': 4, 'token_used': 1000,
             'quota': 750_000},
            {'model_name': 'old', 'created_at': local_noon('2026-11-01'), 'count': 9, 'token_used': 9, 'quota': 9},
            {'model_name': 'ms', 'created_at': local_noon('2026-11-02') * 1000, 'count': 9, 'token_used': 9},
            'junk', {'created_at': None}, {'created_at': 'soon'}, {'created_at': 10 ** 20}]
        fake, patcher = serve('newapi', self.routes(buckets, stat=stat))
        with patcher:
            result = newapi.traffic('http://localhost:3000', 'nap_token', '7d', '2026-11-30', '2026-12-06')
        self.assert_shape(result)
        data_call = fake.calls[0]
        self.assertEqual(data_call['path'], '/api/data/self')
        self.assertEqual(data_call['params'], {
            'start_timestamp': int(datetime(2026, 11, 30).timestamp()),
            'end_timestamp': int(datetime(2026, 12, 6, 23, 59, 59).timestamp())})
        self.assertEqual(data_call['auth'], 'bearer')
        status = [call for call in fake.calls if call['path'] == '/api/status']
        self.assertEqual(status[0]['token'], '')               # the public status call carries no key
        self.assertEqual(result['daily'], [
            {'day': '2026-12-01', 'tokens': 400, 'requests': 3, 'cost': 1.5},
            {'day': '2026-12-02', 'tokens': 1000, 'requests': 4, 'cost': 1.5}])
        summary = result['summary']
        self.assertEqual((summary['requests'], summary['tokens'], summary['cached']), (7, 1400, 10))
        self.assertIsNone(summary['prompt'])
        self.assertIsNone(summary['success_rate'])
        self.assertAlmostEqual(summary['cost'], 3.0)                # the buckets, not the request log
        self.assertNotIn('/api/log/self/stat', fake.paths())
        self.assertEqual([item['name'] for item in result['models']], ['claude-y', 'gpt-x'])

    def test_request_log_fills_in_when_buckets_are_off(self):
        fake, patcher = serve('newapi', self.routes([]))
        with patcher:
            result = newapi.traffic('http://localhost:3000', 'nap', '7d', '2026-11-30', '2026-12-06')
        stat = [call for call in fake.calls if call['path'] == '/api/log/self/stat']
        self.assertEqual(stat[0]['params']['type'], 2)
        self.assertAlmostEqual(result['summary']['cost'], 3.0)
        self.assertEqual((result['daily'], result['summary']['requests']), ([], 0))

    def test_admin_quota_unit_is_used(self):
        fake, patcher = serve('newapi', self.routes(
            [{'model_name': 'm', 'created_at': local_noon('2026-12-01'), 'count': 1, 'token_used': 1, 'quota': 1000}],
            stat={'success': False, 'message': 'boom'}, status={'success': True, 'data': {'quota_per_unit': 1000}}))
        with patcher:
            result = newapi.traffic('http://localhost:3000', 'nap', '7d', '2026-11-30', '2026-12-06')
        self.assertAlmostEqual(result['summary']['cost'], 1.0)

    def test_success_false_and_scopes(self):
        routes = self.routes([])
        routes['/api/data/self'] = {'success': False, 'message': 'The time range cannot exceed 30 days nap_secret'}
        fake, patcher = serve('newapi', routes)
        with patcher, self.assertRaises(SourceError) as caught:
            newapi.traffic('http://localhost:3000', 'nap_secret', '90d', '2026-09-11', '2026-12-09')
        self.assertIn('30 days', str(caught.exception))
        self.assertNotIn('nap_secret', str(caught.exception))
        with http_error(403), self.assertRaises(SourceError) as caught:
            newapi.limits('http://localhost:3000', 'nap_usage_only')
        self.assertIn('profile:read', str(caught.exception))

    def test_balance_in_usd(self):
        fake, patcher = serve('newapi', self.routes([]))
        with patcher:
            report = newapi.limits('http://localhost:3000', 'nap')
            described = newapi.whoami('http://localhost:3000', 'nap')
        [acct] = report.accounts
        self.assertEqual({entry['label']: entry['amount'] for entry in acct.extras['balances']},
                         {'Balance': 5.0, 'Used': 2.0})
        self.assertEqual(acct.windows, [])
        self.assertEqual(described, 'ada · balance 5.00 USD')

    def test_malformed_answers(self):
        for body in ('x', {'data': []}, {'success': True, 'data': 'oops'}):
            fake, patcher = serve('newapi', {**self.routes([]), '/api/data/self': body})
            with patcher:
                try:
                    result = newapi.traffic('http://localhost:3000', 'nap', '7d', '2026-12-01', '2026-12-07')
                except SourceError:
                    continue
            self.assert_shape(result)
            self.assertEqual(result['daily'], [])


class OneAPITests(Shape):
    def dashboard(self):
        return {'success': True, 'message': '', 'data': [
            {'Day': '2026-12-03', 'ModelName': 'gpt-x', 'RequestCount': 3, 'Quota': 500_000,
             'PromptTokens': 100, 'CompletionTokens': 50},
            {'Day': '2026-12-03', 'ModelName': 'claude-y', 'RequestCount': 1, 'Quota': 250_000,
             'PromptTokens': 400, 'CompletionTokens': 100},
            {'Day': '2026-12-04', 'ModelName': 'gpt-x', 'RequestCount': 2, 'Quota': 250_000,
             'PromptTokens': 20, 'CompletionTokens': 30},
            {'Day': '2026-11-28', 'ModelName': 'gpt-x', 'RequestCount': 99, 'Quota': 1, 'PromptTokens': 1,
             'CompletionTokens': 1},
            {'Day': None}, 'junk']}

    def routes(self, dashboard=None):
        return {'/api/user/dashboard': dashboard or self.dashboard(),
                '/api/status': {'success': True, 'data': {'quota_per_unit': 500000}},
                '/api/user/self': {'success': True, 'data': {'id': 3, 'username': 'lin', 'quota': 1_000_000,
                                                             'used_quota': 500_000}}}

    def test_dashboard_rows_by_day_and_model(self):
        fake, patcher = serve('oneapi', self.routes())
        with patcher:
            result = oneapi.traffic('http://localhost:3000', 'raw-token', '7d', '2026-12-01', '2026-12-07')
        self.assert_shape(result)
        self.assertEqual({call['auth'] for call in fake.calls if call['token']}, {'raw'})
        self.assertEqual(fake.calls[0]['params'], {})
        self.assertEqual(result['daily'], [
            {'day': '2026-12-03', 'tokens': 650, 'requests': 4, 'cost': 1.5},
            {'day': '2026-12-04', 'tokens': 50, 'requests': 2, 'cost': 0.5}])
        summary = result['summary']
        self.assertEqual((summary['requests'], summary['tokens'], summary['prompt'], summary['completion']),
                         (6, 700, 520, 180))
        self.assertIsNone(summary['cached'])
        self.assertAlmostEqual(summary['cost'], 2.0)
        self.assertEqual([(item['name'], item['tokens']) for item in result['models']], [('claude-y', 500), ('gpt-x', 200)])

    def test_failed_auth_is_http_200_success_false(self):
        routes = self.routes({'success': False, 'message': '无权进行此操作，access token 无效'})
        fake, patcher = serve('oneapi', routes)
        with patcher, self.assertRaises(SourceError) as caught:
            oneapi.traffic('http://localhost:3000', 'bad', '7d', '2026-12-01', '2026-12-07')
        self.assertIn('One API', str(caught.exception))
        routes['/api/user/self'] = {'success': False, 'message': '无权进行此操作，权限不足'}
        fake, patcher = serve('oneapi', routes)
        with patcher, self.assertRaises(SourceError):
            oneapi.whoami('http://localhost:3000', 'bad')

    def test_no_logs_is_null_data(self):
        fake, patcher = serve('oneapi', self.routes({'success': True, 'message': '', 'data': None}))
        with patcher:
            result = oneapi.traffic('http://localhost:3000', 't', '30d', '2026-11-10', '2026-12-09')
        self.assert_shape(result)
        self.assertEqual((result['daily'], result['summary']['requests']), ([], 0))
        fake, patcher = serve('oneapi', self.routes({'success': True, 'data': {'not': 'a list'}}))
        with patcher, self.assertRaises(SourceError):
            oneapi.traffic('http://localhost:3000', 't', '30d', '2026-11-10', '2026-12-09')

    def test_balance(self):
        fake, patcher = serve('oneapi', self.routes())
        with patcher:
            [acct] = oneapi.limits('http://localhost:3000', 't').accounts
            described = oneapi.whoami('http://localhost:3000', 't')
        self.assertEqual({entry['label']: entry['amount'] for entry in acct.extras['balances']},
                         {'Balance': 2.0, 'Used': 1.0})
        self.assertEqual(described, 'lin · balance 2.00 USD')


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace('+00:00', 'Z')


class CLIProxyTests(unittest.TestCase):
    def files(self, now):
        observed = now - 60
        return {'observed_at': iso(now), 'files': [
            {'id': 'claude-a.json', 'auth_index': 'idx1', 'provider': 'claude', 'email': 'ada@example.invalid',
             'status': 'active', 'disabled': False, 'unavailable': False,
             'quota': {'observed_at': iso(observed), 'signals': {
                 'Anthropic-Ratelimit-Unified-5h-Utilization': '0.25',
                 'Anthropic-Ratelimit-Unified-5h-Reset': str(now + 3600),
                 'Anthropic-Ratelimit-Unified-7d-Utilization': '0.53',
                 'Anthropic-Ratelimit-Unified-7d-Reset': str(now + 86400),
                 'Anthropic-Ratelimit-Unified-Status': 'allowed',
                 'Anthropic-Ratelimit-Unified-Overage-Status': 'rejected'}}},
            {'id': 'codex-b.json', 'auth_index': 'idx2', 'provider': 'codex', 'email': 'lin@example.invalid',
             'status': 'active', 'id_token': {'chatgpt_account_id': 'acct-1', 'plan_type': 'pro'},
             'quota': {'observed_at': iso(observed), 'signals': {
                 'X-Codex-Plan-Type': 'plus',
                 'X-Codex-Primary-Used-Percent': '48', 'X-Codex-Primary-Window-Minutes': '10080',
                 'X-Codex-Primary-Reset-After-Seconds': '1000',
                 'X-Codex-Secondary-Used-Percent': '10', 'X-Codex-Secondary-Window-Minutes': '300',
                 'X-Codex-Secondary-Reset-At': str(now + 600),
                 'X-Codex-Primary-Over-Secondary-Limit-Percent': '5',
                 'X-Codex-Credits-Has-Credits': 'true', 'X-Codex-Credits-Balance': '12.5'}},
             'model_quotas': {'gpt-5.3-codex-spark': {'observed_at': iso(observed - 600), 'signals': {
                 'X-Codex-Primary-Used-Percent': '99', 'X-Codex-Primary-Window-Minutes': '10080',
                 'X-Codex-Additional-Gpt-5.3-Codex-Spark-Limit-Name': 'GPT-5.3-Codex-Spark',
                 'X-Codex-Additional-Gpt-5.3-Codex-Spark-Primary-Used-Percent': '63',
                 'X-Codex-Additional-Gpt-5.3-Codex-Spark-Primary-Window-Minutes': '10080',
                 'X-Codex-Additional-Gpt-5.3-Codex-Spark-Primary-Reset-At': str(now + 5000)}}}},
            {'id': 'gemini-c.json', 'auth_index': 'idx3', 'provider': 'gemini', 'email': 'g@example.invalid',
             'status': 'error', 'unavailable': True, 'status_message': 'quota exhausted',
             'next_retry_after': iso(now + 900), 'quota': {'signals': {}}},
            {'id': 'off.json', 'auth_index': 'idx4', 'provider': 'codex', 'disabled': True, 'status': 'disabled',
             'quota': {'observed_at': '0001-01-01T00:00:00Z', 'signals': None}, 'model_quotas': 'junk'},
            'junk', {'provider': 'claude'}]}

    def test_accounts_and_windows_from_passive_signals(self):
        now = int(time.time())
        fake, patcher = serve('cliproxy', {'/v0/management/auth-files': self.files(now)})
        with patcher:
            report = cliproxy.limits('https://cpa.example', 'mgmt-key')
            described = cliproxy.whoami('https://cpa.example', 'mgmt-key')
        self.assertEqual(fake.paths(), ['/v0/management/auth-files'] * 2)
        self.assertEqual([call['params'] for call in fake.calls], [{}, {}])      # no page parameters
        self.assertEqual({call['auth'] for call in fake.calls}, {'bearer'})
        claude, codex, gemini, off = report.accounts
        self.assertEqual((claude.provider, claude.agent, claude.origin), ('Claude', 'claude', 'router'))
        self.assertEqual(claude.seen, now - 60)
        windows = {item.label: item for item in claude.windows}
        self.assertEqual(set(windows), {'5h', '7d'})
        self.assertEqual((windows['5h'].minutes, windows['5h'].remaining, windows['5h'].reset, windows['5h'].general),
                         (300, 75.0, now + 3600, True))
        self.assertAlmostEqual(windows['7d'].remaining, 47.0)
        self.assertEqual(windows['7d'].kind, 'weekly')
        windows = {item.label: item for item in codex.windows}
        self.assertEqual(set(windows), {'7d', '5h', 'GPT-5.3-Codex-Spark 7d'})
        self.assertEqual((windows['7d'].remaining, windows['7d'].reset, windows['7d'].general), (52.0, now - 60 + 1000, True))
        self.assertEqual((windows['5h'].remaining, windows['5h'].reset), (90.0, now + 600))
        spark = windows['GPT-5.3-Codex-Spark 7d']
        self.assertEqual((spark.remaining, spark.general, spark.scope, spark.seen), (37.0, False, 'GPT-5.3-Codex-Spark', now - 660))
        self.assertEqual(codex.plan, 'Plus')
        self.assertTrue(codex.identity)
        self.assertEqual(codex.extras['balances'], [{'label': 'Credits', 'amount': 12.5, 'unit': 'credits'}])
        self.assertEqual(gemini.windows, [])
        self.assertEqual(gemini.note, 'quota exhausted')
        self.assertEqual(gemini.extras['rate_limited_until'], now + 900)
        self.assertEqual((off.windows, off.seen, off.note), ([], None, 'Hesap kapalı'))
        self.assertEqual(described, '5 accounts (2 claude, 2 codex, 1 gemini)')

    def test_empty_key_is_never_sent(self):
        fake, patcher = serve('cliproxy', {'/v0/management/auth-files': {'files': []}})
        with patcher, self.assertRaises(SourceError):
            cliproxy.limits('http://localhost:8317', '')
        self.assertEqual(fake.calls, [])

    def test_wrong_key_and_ban_messages(self):
        for code, word in ((401, '30 dakika'), (403, 'allow-remote')):
            with http_error(code), self.assertRaises(SourceError) as caught:
                cliproxy.whoami('http://localhost:8317', 'wrong')
            self.assertIn(word, str(caught.exception))
            self.assertNotIn('wrong', str(caught.exception))

    def test_malformed_answers(self):
        for body in ([], {'files': 'x'}, 'text'):
            fake, patcher = serve('cliproxy', {'/v0/management/auth-files': body})
            with patcher, self.assertRaises(SourceError):
                cliproxy.limits('http://localhost:8317', 'k')
        stale = int(time.time()) - 5 * 3600
        fake, patcher = serve('cliproxy', {'/v0/management/auth-files': {'files': [
            {'auth_index': 'x', 'provider': 'claude', 'quota': {'observed_at': iso(stale), 'signals': {
                'Anthropic-Ratelimit-Unified-5h-Utilization': 'nan', 'Anthropic-Ratelimit-Unified-7d-Utilization': '0.1',
                'Anthropic-Ratelimit-Unified-7d-Reset': 'soon'}}}]}})
        with patcher:
            [acct] = cliproxy.limits('http://localhost:8317', 'k').accounts
        self.assertTrue(acct.stale)
        self.assertEqual([(item.label, item.reset) for item in acct.windows], [('7d', None)])


class BifrostTests(Shape):
    def routes(self, rankings=True, token_bucket=86400):
        def tokens(params, _):
            start = datetime.fromisoformat(params['start_time'].replace('Z', '+00:00'))
            end = datetime.fromisoformat(params['end_time'].replace('Z', '+00:00'))
            buckets, at = [], start
            while at <= end:
                buckets.append({'timestamp': at.isoformat().replace('+00:00', 'Z'), 'prompt_tokens': 60,
                                'completion_tokens': 40, 'total_tokens': 100, 'cached_read_tokens': 5})
                at += timedelta(seconds=token_bucket)
            return {'buckets': buckets, 'bucket_size_seconds': token_bucket}

        def models(params, _):
            day = params['end_time'][:10]
            return {'buckets': [{'timestamp': f'{day}T00:00:00Z', 'by_model': {
                'gpt-x': {'total': 3, 'success': 3, 'error': 0}, 'claude-y': {'total': 1, 'success': 0, 'error': 1}}}],
                'bucket_size_seconds': 86400, 'models': ['gpt-x', 'claude-y']}

        routes = {
            '/api/logs/stats': {'total_requests': 12, 'user_facing_total_requests': 10, 'success_rate': 91.5,
                                'average_latency': 850.0, 'prompt_tokens': 600, 'completion_tokens': 400,
                                'total_tokens': 1000, 'total_cost': 1.25, 'has_previous_period': False},
            '/api/logs/histogram/cost': lambda params, _: {'buckets': [
                {'timestamp': params['end_time'][:10] + 'T00:00:00Z', 'total_cost': 0.8,
                 'by_model': {'gpt-x': 0.5, 'claude-y': 0.25, 'openai/gpt-x-wire': 0.05}}],
                'bucket_size_seconds': int(params['bucket_size'])},
            '/api/logs/histogram/tokens': tokens,
            '/api/logs/histogram/models': models,
            '/api/logs/rankings': {'rankings': [
                {'model': 'gpt-x', 'provider': 'openai', 'total_requests': 9, 'total_tokens': 700, 'total_cost': 0.9,
                 'avg_latency': 800.0},
                {'model': 'claude-y', 'provider': 'anthropic', 'total_requests': 3, 'total_tokens': 300,
                 'total_cost': 0.35, 'avg_latency': 0},
                {'model': 'gpt-x', 'provider': 'azure', 'total_requests': 1, 'total_tokens': 50, 'total_cost': None},
                'junk']},
        }
        if not rankings:
            routes['/api/logs/rankings'] = SourceError('Bifrost: uç nokta bulunamadı (HTTP 404); sürümü kontrol edin.')
        return routes

    def test_week_with_sub_day_buckets(self):
        fake, patcher = serve('bifrost', self.routes(token_bucket=8 * 3600))
        with patcher:
            result = bifrost.traffic('http://localhost:8080', 'admin:secret', '7d', '2026-12-01', '2026-12-07')
        self.assert_shape(result)
        self.assertEqual({call['auth'] for call in fake.calls}, {'basic'})
        stats = fake.calls[0]
        self.assertEqual(stats['params'], {'start_time': '2026-12-01T00:00:00Z', 'end_time': '2026-12-07T23:59:59Z'})
        cost = [call for call in fake.calls if call['path'] == '/api/logs/histogram/cost'][0]
        self.assertEqual(cost['params']['bucket_size'], 86400)
        models = [call for call in fake.calls if call['path'] == '/api/logs/histogram/models'][0]
        self.assertEqual(models['params']['group_by'], 'model')
        self.assertEqual(len(result['daily']), 7)
        self.assertEqual(result['daily'][0], {'day': '2026-12-01', 'tokens': 300, 'requests': 0, 'cost': None})
        self.assertEqual(result['daily'][-1], {'day': '2026-12-07', 'tokens': 300, 'requests': 4, 'cost': 0.8})
        summary = result['summary']
        self.assertEqual((summary['requests'], summary['tokens'], summary['prompt'], summary['completion'],
                          summary['fallbacks'], summary['cached']), (12, 1000, 600, 400, 2, 105))
        self.assertEqual((summary['success_rate'], summary['latency_ms'], summary['cost']), (91.5, 850.0, 1.25))
        self.assertEqual([(item['name'], item['provider'], item['tokens']) for item in result['models']],
                         [('gpt-x', 'openai', 700), ('claude-y', 'anthropic', 300), ('gpt-x', 'azure', 50)])
        self.assertEqual([(item['name'], item['tokens'], item['requests']) for item in result['providers']],
                         [('openai', 700, 9), ('anthropic', 300, 3), ('azure', 50, 1)])

    def test_year_is_read_in_capped_slices(self):
        fake, patcher = serve('bifrost', self.routes())
        with patcher:
            result = bifrost.traffic('http://localhost:8080', 'setup-token', 'all', '2019-01-01', '2026-12-09')
        self.assert_shape(result)
        self.assertEqual({call['auth'] for call in fake.calls}, {'header:X-Bifrost-Setup-Token'})
        self.assertEqual(fake.calls[0]['params'], {'start_time': '2025-12-10T00:00:00Z', 'end_time': '2026-12-09T23:59:59Z'})
        slices = [call['params'] for call in fake.calls if call['path'] == '/api/logs/histogram/tokens']
        self.assertEqual(len(slices), 13)
        self.assertEqual(slices[0], {'start_time': '2026-11-10T00:00:00Z', 'end_time': '2026-12-09T23:59:59Z'})
        self.assertEqual(slices[-1]['start_time'], '2025-12-10T00:00:00Z')
        for params in slices:
            first = date.fromisoformat(params['start_time'][:10])
            last = date.fromisoformat(params['end_time'][:10])
            self.assertLessEqual((last - first).days + 1, 30)
        self.assertEqual(len(result['daily']), 365)
        self.assertEqual(sum(item['tokens'] for item in result['daily']), 365 * 100)

    def test_coarse_buckets_are_ignored_and_models_fall_back(self):
        fake, patcher = serve('bifrost', self.routes(rankings=False, token_bucket=3 * 86400))
        with patcher:
            result = bifrost.traffic('http://localhost:8080', 'tok', '30d', '2026-11-10', '2026-12-09')
        self.assert_shape(result)
        self.assertEqual(sum(item['tokens'] for item in result['daily']), 0)
        self.assertIsNone(result['summary']['cached'])
        self.assertEqual([(item['name'], item['requests'], item['cost']) for item in result['models']],
                         [('gpt-x', 3, 0.5), ('claude-y', 1, 0.25)])
        self.assertEqual(result['providers'], [])

    def test_auth_choice_and_errors(self):
        self.assertEqual(bifrost.auth_for('admin:pw'), 'basic')
        self.assertEqual(bifrost.auth_for('abc123'), 'header:X-Bifrost-Setup-Token')
        with http_error(403), self.assertRaises(SourceError) as caught:
            bifrost.whoami('http://localhost:8080', 'abc123')
        self.assertIn('X-Bifrost-Setup-Token', str(caught.exception))
        fake, patcher = serve('bifrost', {**self.routes(), '/api/logs/stats': {'total_requests': 5}})
        with patcher:
            self.assertEqual(bifrost.whoami('http://localhost:8080', 'admin:pw'), '5 requests in 30 days')
        for body in ([], 'x'):
            fake, patcher = serve('bifrost', {**self.routes(), '/api/logs/stats': body})
            with patcher, self.assertRaises(SourceError):
                bifrost.traffic('http://localhost:8080', 'admin:pw', '7d', '2026-12-01', '2026-12-07')
        fake, patcher = serve('bifrost', {**self.routes(), '/api/logs/histogram/tokens': {'buckets': ['x', {'timestamp': 5}],
                                                                                           'bucket_size_seconds': 3600},
                                          '/api/logs/histogram/models': {'buckets': None, 'bucket_size_seconds': 'x'},
                                          '/api/logs/histogram/cost': {'buckets': 5, 'bucket_size_seconds': 86400}})
        with patcher:
            self.assert_shape(bifrost.traffic('http://localhost:8080', 'admin:pw', '7d', '2026-12-01', '2026-12-07'))


if __name__ == '__main__':
    unittest.main()
