import json
import io
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_usage.local import read_codex
from ai_usage.model import Account, Report, summary
from ai_usage.omni import omni_accounts, analytics, read_omni
from ai_usage.storage import Store, read_json


class IntegrationTests(unittest.TestCase):
    def test_codex_lists_saved_sessions_without_switching(self):
        calls = []
        class Stub:
            def __init__(self, *args): pass
            def send(self, *args): pass
            def close(self): pass
            def call(self, method, params=None):
                calls.append(method)
                return {
                    'initialize': {}, 'account/read': {'account': {'type': 'chatgpt', 'email': 'deniz@example.invalid', 'planType': 'plus'}},
                    'accountSession/list': {'sessions': [
                        {'sessionId': 'session1', 'isActive': True, 'selectedWorkspaceAccountId': 'a', 'email': 'deniz@example.invalid',
                         'workspaces': [{'accountId': 'a', 'name': 'Kişisel'}, {'accountId': 'b', 'name': 'Stüdyo'}]},
                        {'sessionId': 'session2', 'isActive': False, 'email': 'ada@example.invalid', 'workspaces': []}]},
                    'account/rateLimits/read': {'rateLimits': {'primary': {'usedPercent': 24, 'windowDurationMins': 300}}},
                    'account/usage/read': {'dailyUsageBuckets': [{'startDate': '2026-12-07', 'tokens': 213}]},
                }[method]
        with patch('ai_usage.local.Rpc', Stub):
            report = read_codex(Path('/example'), 'test-codex')
        self.assertEqual(len(report.accounts), 3)
        self.assertEqual(sum(bool(row.windows) for row in report.accounts), 1)
        self.assertTrue(report.accounts[0].identity)
        self.assertNotIn('accountSession/switch', calls)
        self.assertEqual(report.days[0][-1], 213)

    def test_partial_quota_is_not_full_and_wrong_duration_not_pooled(self):
        quota = {'session (5h)': {'remainingPercentage': 100, 'fractionReported': False},
                 'weekly': {'total': 100, 'used': 30, 'windowSeconds': 86400}}
        report = omni_accounts('http://localhost', [{'id': 'abc', 'provider': 'claude'}],
                               {'abc': {'fetchedAt': 10000, 'quotas': quota}})
        self.assertEqual(summary(report, 300, 10001)[0], None)
        self.assertEqual(summary(report, 10080, 10001)[0], None)

    def test_analytics_does_not_price_unpriced_positive_traffic(self):
        report = Report()
        analytics(report, 'https://router.invalid', {'dailyTrend': [{'date': '2026-12-01', 'totalTokens': 5, 'cost': 0}],
                  'includesFlatRateEstimates': True, 'dailyByModel': [{'date': '2026-12-01', 'Sonnet': 5}], 'modelNames': ['Sonnet']})
        self.assertEqual([row[1] for row in report.days], ['tokens', 'tokens'])

    def test_omni_request_contract_against_synthetic_responses(self):
        seen = []
        now = int(time.time())
        payloads = {'/api/providers': {'connections': [{'id': 'one', 'provider': 'codex',
                    'codexAccountPool': {'children': [{'key': {'scope': 'codex'}, 'quota': {'observedAt': now,
                    'windows': {'5h': {'usedPercentage': 25}}}}]}}]},
                    '/api/usage/provider-limits': {'caches': {'one': {'fetchedAt': now - 7200, 'quotas': {
                        'session': {'total': 100, 'used': 70}, 'weekly': {'total': 100, 'used': 10}}}}},
                    '/api/usage/analytics?range=365d&includeFlatRateEstimates=true': {'dailyTrend': [
                        {'date': '2026-12-07', 'totalTokens': 150, 'cost': .001}], 'includesFlatRateEstimates': True}}
        def respond(request, timeout):
            self.assertEqual(request.get_method(), 'GET')
            self.assertEqual(request.get_header('Authorization'), 'Bearer test-only')
            seen.append(request.selector)
            return io.BytesIO(json.dumps(payloads[request.selector]).encode())
        with patch('ai_usage.omni.OPENER') as opener:
            opener.open.side_effect = respond
            report = read_omni('http://127.0.0.1:20128', 'test-only')
        self.assertEqual(list(payloads), seen)
        self.assertEqual(summary(report.accounts, 300, now)[0], 75)
        self.assertIsNone(summary(report.accounts, 10080, now)[0])
        self.assertEqual(report.days[-1][1:], ('usd', '2026-12-07', .001))
