"""The service side of the pluggable sources: quota readers are paced and isolated, routers
and API keys are kept apart from their secrets, and agent toggles reach the scanner."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_usage import service
from ai_usage.limits import LimitError
from ai_usage.model import Account, Report, Window
from ai_usage.quota import Provider
from ai_usage.routers import Router


def report_with(name='ada@example.com', remaining=40.0):
    account = Account('reader-key', 'Fake', name, '', 'API anahtarı', int(time.time()),
                      [Window('Haftalık', 10080, remaining, None, kind='weekly')], agent='fake', plan='Pro')
    account.extras = {'balances': [{'label': 'Balance', 'amount': 12.5, 'unit': 'USD'}]}
    return Report([account])


class QuotaJob(unittest.TestCase):
    def setUp(self):
        service._quota_asked.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cache = service.LimitCache(self.root / 'limits-cache.json')
        self.pacer = service.Pacer(self.root / 'pacing.json')

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_key_is_asked_at_most_every_five_minutes_and_keeps_its_numbers(self):
        calls = []

        def read(secret, options):
            calls.append((secret, options))
            return report_with()
        provider = Provider('fake', 'Fake', 'key', ('api.example.com',), read, options=(('region', ('a', 'b')),))
        now = int(time.time())
        first = service.quota_job(provider, {'id': 'c1', 'label': 'iş', 'options': {'region': 'b'}}, 'sk-secret',
                                  self.cache, now, self.pacer, 60)
        self.assertEqual(calls, [('sk-secret', {'region': 'b', 'id': 'c1'})])
        account = first.accounts[0]
        self.assertEqual((account.origin, account.workspace), ('api', 'iş'))
        self.assertEqual(account.extras['balances'][0]['amount'], 12.5)
        again = service.quota_job(provider, {'id': 'c1', 'label': 'iş'}, 'sk-secret', self.cache, now + 120, self.pacer, 60)
        self.assertEqual(len(calls), 1)                         # within five minutes: not asked again
        self.assertFalse(again.accounts[0].stale)
        self.assertEqual(again.accounts[0].windows[0].remaining, 40.0)
        self.assertEqual(again.accounts[0].next_check, now + service.QUOTA_EVERY)
        self.assertEqual(again.accounts[0].workspace, 'iş')     # the label is not repeated
        service.quota_job(provider, {'id': 'c1'}, 'sk-secret', self.cache, now + service.QUOTA_EVERY + 1, self.pacer, 60)
        self.assertEqual(len(calls), 2)

    def test_a_rate_limit_rests_the_key_and_a_reader_bug_stays_inside_its_card(self):
        def limited(secret, options):
            raise LimitError('http', '429', 900)
        provider = Provider('fake', 'Fake', 'key', ('api.example.com',), limited)
        now = int(time.time())
        rested = service.quota_job(provider, {'id': 'c2'}, 'k', self.cache, now, self.pacer, 60).accounts[0]
        self.assertEqual(rested.error, 'rate_limited')
        self.assertGreaterEqual(rested.next_check, now + 900)

        def broken(options):
            raise KeyError('quota')
        local = Provider('broken', 'Broken', 'local', (), broken)
        account = service.quota_job(local, {'id': 'broken'}, '', self.cache, now, self.pacer, 60).accounts[0]
        self.assertEqual((account.error, account.note, account.origin), ('unknown', 'KeyError', 'local'))

    def test_a_rejected_key_is_not_sent_again_until_it_is_replaced(self):
        calls = []

        def rejected(secret, options):
            calls.append(secret)
            raise LimitError('bad_credentials', '401')
        provider = Provider('fake', 'Fake', 'key', ('api.example.com',), rejected)
        now = int(time.time())
        for step in range(4):                    # an hour of refreshes, nothing cached: one request
            account = service.quota_job(provider, {'id': 'c3'}, 'sk-old', self.cache, now + step * 1200,
                                        self.pacer, 60).accounts[0]
            self.assertEqual(account.error, 'bad_credentials')
        self.assertEqual(calls, ['sk-old'])
        service.quota_job(provider, {'id': 'c3'}, 'sk-new', self.cache, now + 4000, self.pacer, 60)
        self.assertEqual(calls, ['sk-old', 'sk-new'])

    def test_a_failure_after_success_keeps_showing_until_the_next_ask(self):
        answers = [report_with(), LimitError('network', 'down'), LimitError('network', 'down')]
        calls = []

        def flaky(options):
            calls.append(1)
            answer = answers[len(calls) - 1]
            if isinstance(answer, Exception):
                raise answer
            return answer
        provider = Provider('flaky', 'Flaky', 'local', (), flaky)
        now = int(time.time())
        ok = service.quota_job(provider, {'id': 'flaky'}, '', self.cache, now, self.pacer, 60).accounts[0]
        self.assertEqual(ok.error, '')
        later = now + service.QUOTA_EVERY + 1
        down = service.quota_job(provider, {'id': 'flaky'}, '', self.cache, later, self.pacer, 60).accounts[0]
        self.assertEqual((down.error, down.stale, down.windows[0].remaining), ('network', True, 40.0))
        again = service.quota_job(provider, {'id': 'flaky'}, '', self.cache, later + 60, self.pacer, 60).accounts[0]
        self.assertEqual((again.error, len(calls)), ('network', 2))   # still the error, not asked again
        self.assertEqual(again.next_check, later + service.QUOTA_EVERY)
        service.quota_job(provider, {'id': 'flaky'}, '', self.cache, later + service.QUOTA_EVERY, self.pacer, 60)
        self.assertEqual(len(calls), 3)                                # a local login is retried after the floor

    def test_an_app_that_is_closed_keeps_its_last_numbers(self):
        """Antigravity-style readers only answer while their app runs: 'not_running' shows the
        last good numbers, marked stale, and the app is asked again after the floor."""
        answers = [report_with(), LimitError('not_running', '')]
        calls = []

        def app(options):
            calls.append(1)
            answer = answers[min(len(calls), len(answers)) - 1]
            if isinstance(answer, Exception):
                raise answer
            return answer
        provider = Provider('ide', 'Some IDE', 'local', (), app)
        now = int(time.time())
        service.quota_job(provider, {'id': 'ide'}, '', self.cache, now, self.pacer, 60)
        later = now + service.QUOTA_EVERY + 1
        closed = service.quota_job(provider, {'id': 'ide'}, '', self.cache, later, self.pacer, 60).accounts[0]
        self.assertEqual((closed.error, closed.stale, closed.windows[0].remaining), ('not_running', True, 40.0))
        self.assertEqual(closed.next_check, later + service.QUOTA_EVERY)

    def test_collect_limits_reads_keys_local_logins_and_router_limits(self):
        key_reader = Provider('fake', 'Fake', 'key', ('api.example.com',), lambda secret, options: report_with())
        local_reader = Provider('loc', 'Local tool', 'local', (), lambda options: report_with('me@example.com', 70.0),
                                detect=lambda: True)
        router_account = Account('rk', 'LiteLLM', 'budget', '', '', int(time.time()),
                                 [Window('Budget', 43200, 80.0, None)], agent='litellm')
        router = Router('fakerouter', 'Fake Router', 4000, whoami=lambda url, token: 'ok',
                        limits=lambda url, token: Report([router_account]))
        cfg = {**service.DEFAULTS, 'claude': False, 'codex': False, 'local': False, 'omni': '',
               'api_accounts': [{'id': 'c1', 'provider': 'fake', 'label': ''}], 'local_quota': ['loc', 'missing'],
               'routers': [{'id': 'r1', 'kind': 'fakerouter', 'url': 'http://127.0.0.1:4000', 'traffic': True}]}
        secrets = {'api_tokens': {'c1': 'sk-1'}, 'router_tokens': {'r1': 'rt'}}
        with patch('ai_usage.quota.providers', return_value={'fake': key_reader, 'loc': local_reader}), \
                patch('ai_usage.routers.routers', return_value={'fakerouter': router}):
            report = service.collect_limits(cfg, self.root, secrets)
        origins = sorted((account.agent, account.origin) for account in report.accounts)
        self.assertEqual(origins, [('fake', 'api'), ('fake', 'local'), ('litellm', 'router')])
        self.assertEqual(report.notes, [])


class RefusedKeys(unittest.TestCase):
    def test_a_refused_router_key_is_not_sent_again_until_it_changes(self):
        from ai_usage.local import SourceError
        from ai_usage.routers import forget_refusal
        calls = []

        def limits(url, token):
            calls.append(token)
            raise SourceError('Fake: anahtar reddedildi (HTTP 401).', status=401)
        router = Router('fakerouter', 'Fake Router', 8317, whoami=lambda url, token: 'ok', limits=limits)
        item = {'id': 'refused-test', 'kind': 'fakerouter', 'url': 'http://127.0.0.1:8317'}
        forget_refusal('refused-test')
        for _ in range(4):                       # four refreshes: one request, never five (a ban)
            with self.assertRaises(SourceError):
                service.router_limits_job(router, item, 'wrong')
        self.assertEqual(calls, ['wrong'])
        with self.assertRaises(SourceError):
            service.router_limits_job(router, item, 'new-key')         # a new key is tried once
        self.assertEqual(calls, ['wrong', 'new-key'])
        forget_refusal('refused-test')


class SettingsSlots(unittest.TestCase):
    def test_routers_keys_and_toggles_keep_secrets_apart_and_reach_the_scanner(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from ai_usage.backend import Backend
        from ai_usage.service import Service, load_settings
        router = Router('fakerouter', 'Fake Router', 4000, whoami=lambda url, token: f'ok {len(token)}',
                        traffic=lambda *args: None)
        key_reader = Provider('fake', 'Fake', 'key', ('api.example.com',), lambda secret, options: report_with(),
                              options=(('region', ('global', 'china')),))
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / 'home'
            env = {'HOME': str(home), 'XDG_CONFIG_HOME': str(home / '.config'), 'XDG_DATA_HOME': str(home / '.local/share'),
                   'CLAUDE_CONFIG_DIR': '', 'CODEX_HOME': '', 'AI_USAGE_OMNI_TOKEN': ''}
            with patch.dict(os.environ, env), patch('ai_usage.pricing.fetch', side_effect=OSError('offline')), \
                    patch('ai_usage.routers.routers', return_value={'fakerouter': router}), \
                    patch('ai_usage.quota.providers', return_value={'fake': key_reader}), \
                    patch('ai_usage.logs.sources', return_value={}), \
                    patch('ai_usage.backend.Backend.refresh'), patch('ai_usage.backend.Backend.refresh_tokens'):
                root = Path(tmp) / 'data'
                backend = Backend(Service(root))
                backend.timer.stop()
                secrets = root / 'secrets.json'

                backend.addRouter('fakerouter', 'http://example.com', 'tok')       # remote plain HTTP refused
                self.assertEqual(load_settings(root)['routers'], [])
                self.assertFalse(backend.router_tests['fakerouter']['ok'])
                backend.addRouter('nope', 'http://127.0.0.1:1', 'tok')              # unknown kind refused
                self.assertEqual(load_settings(root)['routers'], [])
                backend.addRouter('fakerouter', 'http://127.0.0.1:4000/', 'router-secret')
                saved = load_settings(root)['routers']
                self.assertEqual([(r['kind'], r['url']) for r in saved], [('fakerouter', 'http://127.0.0.1:4000')])
                rid = saved[0]['id']
                self.assertEqual(json.loads(secrets.read_text())['router_tokens'][rid], 'router-secret')
                self.assertEqual(secrets.stat().st_mode & 0o777, 0o600)
                self.assertNotIn('router-secret', (root / 'settings.json').read_text())
                state = json.loads(backend.state_text())
                self.assertTrue(state['settings']['routers'][0]['hasToken'])
                self.assertNotIn('router-secret', backend.state_text())
                backend.testRouter('fakerouter', 'http://127.0.0.1:4000', '')       # the saved key is used
                deadline = time.monotonic() + 5
                while backend.router_tests['fakerouter'].get('busy') and time.monotonic() < deadline:
                    app.processEvents()
                    time.sleep(0.01)
                self.assertEqual(backend.router_tests['fakerouter'], {'ok': True, 'message': 'ok 13'})
                backend.removeRouter(rid)
                self.assertEqual(load_settings(root)['routers'], [])
                self.assertNotIn(rid, json.loads(secrets.read_text()).get('router_tokens', {}))

                backend.addApiKey('fake', ' iş ', 'sk-key-secret', json.dumps({'region': 'china', 'evil': 'x'}))
                accounts = load_settings(root)['api_accounts']
                self.assertEqual([(a['provider'], a['label'], a['options']) for a in accounts], [('fake', 'iş', {'region': 'china'})])
                self.assertEqual(json.loads(secrets.read_text())['api_tokens'][accounts[0]['id']], 'sk-key-secret')
                self.assertNotIn('sk-key-secret', backend.state_text())
                backend.addApiKey('unknown', '', 'sk', '{}')
                self.assertEqual(len(load_settings(root)['api_accounts']), 1)
                backend.removeApiKey(accounts[0]['id'])
                self.assertEqual(load_settings(root)['api_accounts'], [])
                self.assertNotIn(accounts[0]['id'], json.loads(secrets.read_text()).get('api_tokens', {}))

                backend.setLocalQuota('cursor', True)
                backend.setLocalQuota('cursor', True)
                self.assertEqual(load_settings(root)['local_quota'], ['cursor'])
                backend.setLocalQuota('cursor', False)
                self.assertEqual(load_settings(root)['local_quota'], [])
                backend.setAgentLogs('pi', False)
                self.assertEqual(load_settings(root)['agents_off'], ['pi'])
                backend.setOption('routers', [])                                    # lists are not set as plain options
                with patch('ai_usage.logs.sources', return_value={'pi': object(), 'gemini': object()}), \
                        patch.object(backend.service.tokens, 'scan', return_value=None) as scan:
                    backend.service.scan()
                self.assertEqual(set(scan.call_args.kwargs['sources']), {'gemini'})
                backend.setAgentLogs('pi', True)
                self.assertEqual(load_settings(root)['agents_off'], [])


class HiddenAgents(unittest.TestCase):
    def test_an_agent_turned_off_is_hidden_but_keeps_its_history_and_colour(self):
        from datetime import date
        from ai_usage.logs import Record, Source
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / 'pi.log'
            log.write_text('x')
            day = date.today().isoformat()

            def parse(path, offset, state):
                return [Record('m1', day, 10, 'glm-5', [100, 50, 0, 0, 0, 0])], 1, {}
            fake = Source('pi', 'Pi', lambda: [(log, root)], parse)
            svc = service.Service(root / 'data')
            svc.cfg.update({'claude_profiles': [], 'codex_profiles': [], 'agents_off': []})
            with patch('ai_usage.logs.sources', return_value={'pi': fake}), \
                    patch('ai_usage.service.profiles', return_value=[]):
                svc.scan()
                shown = svc.token_report('7d')
                svc.cfg['agents_off'] = ['pi']
                hidden = svc.token_report('7d', agent='pi')
                svc.cfg['agents_off'] = []
                back = svc.token_report('7d')
            self.assertEqual((shown['totals']['tokens'], hidden['totals']['tokens'], back['totals']['tokens']), (150, 0, 150))
            self.assertIn('pi', [a['id'] for a in shown['known']])
            self.assertNotIn('pi', [a['id'] for a in hidden['known']])
            self.assertEqual(hidden['agent'], 'all')


if __name__ == '__main__':
    unittest.main()
