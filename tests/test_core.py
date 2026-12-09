import json
import os
import re
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from ai_usage import i18n, limits, pricing, usage_view
from ai_usage.model import Account, Window, pace
from ai_usage.omni import OmniClient, combo_aliases, traffic
from ai_usage.scanner import TokenStore, parse_claude, parse_codex
from ai_usage.service import icon_value

QML = Path(__file__).resolve().parent.parent / 'ai_usage' / 'qml'


def jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a', encoding='utf-8') as handle:
        for record in records:
            handle.write(json.dumps(record) + '\n')


M1 = 'msg_01' + 'A' * 21 + '1'   # Anthropic-shaped ids: msg_01 + base62
M2 = 'msg_01' + 'B' * 21 + '2'


def claude_line(msg, req, output, model='claude-opus-5-5', stamp='2026-12-01T10:00:00Z', **usage):
    return {'type': 'assistant', 'timestamp': stamp, 'requestId': req, 'cwd': '/w/app', 'isSidechain': False,
            'message': {'id': msg, 'model': model, 'usage': {'input_tokens': 10, 'output_tokens': output,
                                                             'cache_read_input_tokens': 100,
                                                             'cache_creation_input_tokens': 50, **usage}}}


def codex_count(total, last, stamp='2026-12-01T10:00:00Z'):
    return {'timestamp': stamp, 'type': 'event_msg',
            'payload': {'type': 'token_count', 'info': {'total_token_usage': total, 'last_token_usage': last}}}


class Scanner(unittest.TestCase):
    def test_claude_blocks_of_one_response_count_once_with_max_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'a.jsonl'
            jsonl(path, [claude_line(M1, 'r1', 5), claude_line(M1, 'r1', 40), claude_line(M2, 'r2', 7),
                         claude_line('x', 'r3', 9, model='<synthetic>')])
            records, offset = parse_claude(str(path), 0)
            self.assertEqual(offset, path.stat().st_size)
            self.assertEqual(len(records), 2)
            self.assertEqual(records[M1 + ':r1']['comps'][1], 40)
            self.assertEqual(records[M1 + ':r1']['dims']['route'], 'direct')

    def test_paced_sources_learn_the_gap_and_keep_the_last_numbers(self):
        from ai_usage import limits, service
        from ai_usage.model import Account, Window
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp)
            cache = service.LimitCache(Path(tmp) / 'cache.json')
            pacer = service.Pacer(Path(tmp) / 'pacing.json')
            key = service.digest('claude-direct', str(profile))
            answers = []

            def fetch(path):
                answer = answers.pop(0)
                if isinstance(answer, Exception):
                    raise answer
                return Account(key, 'Claude', 'Claude Code', 'Max', 'Yerel', answer, agent='claude',
                               windows=[Window('5h', 300, 40.0, None, general=True)])

            def job(now):
                return service.claude_job(profile, cache, now, pacer=pacer, floor=60).accounts[0]
            with patch('ai_usage.limits.fetch_claude', side_effect=fetch):
                answers.append(1000)
                first = job(1000)
                self.assertFalse(first.error)
                self.assertIsNone(first.next_check)           # no gap learned: every refresh asks
                answers.append(limits.LimitError('http', '429'))
                limited = job(1060)
                # a rate limit is not an error card: the last numbers, still current, and when next
                self.assertEqual((limited.error, limited.stale, limited.next_check), ('', False, 1060 + 120))
                self.assertEqual(limited.windows[0].remaining, 40.0)
                job(1120)                                    # resting: not asked
                self.assertEqual(answers, [])
                answers.append(limits.LimitError('http', '429', retry_after=900))
                job(1181)
                self.assertEqual(pacer.data[key]['gap'], 900)  # the service's own word wins
                answers.append(1181 + 900)
                calm = job(1181 + 900)
                self.assertEqual(calm.next_check, 1181 + 900 + 900)   # now paced at the learned gap
            pacer.save()
            self.assertEqual(service.Pacer(Path(tmp) / 'pacing.json').data[key]['gap'], 900)  # kept on disk
            for step in range(service.Pacer.CALM * 30):     # calm answers shrink it back to the floor
                pacer.ok(key, 10_000 + step, 60)
            self.assertEqual(pacer.data[key]['gap'], 0)

    def test_retry_after_is_read_as_seconds_or_a_date(self):
        from email.utils import formatdate
        from ai_usage.limits import retry_after
        self.assertEqual(retry_after({'Retry-After': '120'}), 120)
        self.assertIn(retry_after({'Retry-After': formatdate(time.time() + 300, usegmt=True)}), range(295, 301))
        self.assertIsNone(retry_after({}))
        self.assertIsNone(retry_after({'Retry-After': 'soon'}))

    def test_claude_route_comes_from_the_message_id(self):
        from ai_usage.scanner import claude_route
        self.assertEqual(claude_route({'id': M1}, 'claude-opus-5-5'), 'direct')
        self.assertEqual(claude_route({'id': 'msg_bdrk_01' + 'C' * 22}, 'claude-opus-5-5'), 'bedrock')
        self.assertEqual(claude_route({'id': 'msg_vrtx_01' + 'D' * 22}, 'claude-opus-5-5'), 'vertex')
        # free-claude-code answers with msg_<uuid4> and may keep the Claude model name
        self.assertEqual(claude_route({'id': 'msg_3f1c2b9e-8a7d-4c6b-9e5f-0a1b2c3d4e5f'}, 'claude-opus-5-5'), 'proxy')
        self.assertEqual(claude_route({'id': 'msg_' + 'a' * 32}, 'claude-opus-5-5'), 'proxy')
        self.assertEqual(claude_route({'id': M1}, 'nvidia/nemotron-3-super'), 'proxy')

    def test_claude_proxy_route_and_partial_line_is_left_for_later(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'a.jsonl'
            jsonl(path, [claude_line('chatcmpl-9', 'r1', 5, model='omniroute/codex')])
            with open(path, 'a') as handle:
                handle.write('{"type": "assistant", "unfinished')
            records, offset = parse_claude(str(path), 0)
            self.assertEqual(list(records.values())[0]['dims']['route'], 'proxy')
            self.assertLess(offset, path.stat().st_size)

    def test_codex_cumulative_deltas_and_router_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 's.jsonl'
            usage = lambda i, o: {'input_tokens': i, 'cached_input_tokens': 0, 'output_tokens': o}
            jsonl(path, [{'timestamp': '2026-12-01T10:00:00Z', 'type': 'session_meta',
                          'payload': {'model_provider': 'omniroute', 'cwd': '/w/api'}},
                         {'timestamp': '2026-12-01T10:00:00Z', 'type': 'turn_context', 'payload': {'model': 'codex'}},
                         # resumed session: the first event carries the parent's running total
                         codex_count(usage(1000, 100), usage(30, 3)),
                         codex_count(usage(1200, 150), usage(200, 50)),
                         codex_count(usage(1200, 150), usage(0, 0))])
            contrib, _, state = parse_codex(str(path), 0, {})
            self.assertEqual(state['route'], 'omniroute')
            (key, slot), = contrib.items()
            self.assertEqual(key[2:4], ('codex', 'omniroute'))
            self.assertEqual(slot[0] + slot[1], 30 + 3 + 200 + 50)
            self.assertEqual(slot[-1], 2)

    def test_store_is_incremental_and_keeps_history_after_logs_are_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / 'claude'
            log = profile / 'projects' / 'p' / 'a.jsonl'
            jsonl(log, [claude_line(M1, 'r1', 5)])
            store = TokenStore(str(Path(tmp) / 'tok.sqlite3'))
            self.assertEqual(store.scan([str(profile)], []), 1)
            self.assertEqual(store.scan([str(profile)], []), 0)
            jsonl(log, [claude_line(M1, 'r1', 25), claude_line(M2, 'r2', 1)])
            os.utime(log, (time.time() + 5, time.time() + 5))
            self.assertEqual(store.scan([str(profile)], []), 1)
            rows = store.rows()
            self.assertEqual(sum(row['output'] for row in rows), 25 + 1)
            self.assertEqual(sum(row['requests'] for row in rows), 2)
            log.unlink()
            store.scan([str(profile)], [])
            self.assertEqual(sum(row['output'] for row in store.rows()), 26)


    def test_other_agents_count_once_add_deltas_and_never_break_the_scan(self):
        from ai_usage import logs
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'agent'
            folder.mkdir()
            good, bad = folder / 'good.json', folder / 'bad.json'
            good.write_text(json.dumps([{'id': 'a', 'out': 10}, {'id': 'b', 'out': 5}]))
            bad.write_text('{}')
            old_day = (date.today() - timedelta(days=500)).isoformat()

            def parse(path, offset, state):
                if path.endswith('bad.json'):
                    raise KeyError('format changed')
                rows = json.loads(Path(path).read_text())
                records = [logs.Record(row['id'], date.today().isoformat(), 9, 'm', logs.comps(output=row['out']))
                           for row in rows]
                records.append(logs.Record('ancient', old_day, 9, 'm', logs.comps(output=999)))
                total = sum(row['out'] for row in rows)       # a running total, as Droid keeps
                records.append(logs.Delta(date.today().isoformat(), 10, 'm', logs.comps(input=total - state.get('total', 0))))
                return records, 0, {'total': total}
            source = logs.Source('fake', 'Fake', files=lambda: [(str(good), str(folder)), (str(bad), str(folder))],
                                 parse=parse)
            claude = Path(tmp) / 'claude'
            jsonl(claude / 'projects' / 'p' / 'a.jsonl', [claude_line(M1, 'r1', 7)])
            store = TokenStore(str(Path(tmp) / 'tok.sqlite3'))
            self.assertEqual(store.scan([str(claude)], [], sources={'fake': source}), 3)
            totals = lambda agent: (sum(r['output'] for r in store.rows() if r['agent'] == agent),
                                    sum(r['input'] for r in store.rows() if r['agent'] == agent))
            self.assertEqual(totals('claude')[0], 7)                 # the broken file stopped nothing
            self.assertEqual(totals('fake'), (15, 15))               # the 500-day-old record is dropped
            # the file is rewritten whole: 'a' grew, 'b' is repeated, 'c' is new
            good.write_text(json.dumps([{'id': 'a', 'out': 12}, {'id': 'b', 'out': 5}, {'id': 'c', 'out': 1}]))
            os.utime(good, (time.time() + 5, time.time() + 5))
            self.assertEqual(store.scan([str(claude)], [], sources={'fake': source}), 1)   # bad.json waits for a change
            self.assertEqual(totals('fake'), (18, 18))
            self.assertEqual(sum(r['requests'] for r in store.rows() if r['agent'] == 'fake'), 3)
            self.assertEqual(store.scan([str(claude)], [], sources={}), 0)                 # turned off: nothing read
            self.assertEqual(set(store.agents()), {'claude', 'fake'})


class Pricing(unittest.TestCase):
    def test_candidates_normalise_router_and_date_forms(self):
        names = pricing.candidates('anthropic/claude-opus-4.6-20260101')
        self.assertIn('claude-opus-4-6', names)
        self.assertLess(names.index('claude-opus-4-6'), names.index('claude-opus-4.6'))

    def test_alias_and_unknown_models(self):
        prices = pricing.Prices({'gpt-6.2-astra': (1.0, 8.0, 0.1, 0.0, 0.0)}, aliases={'codex': 'gpt-6.2-astra'})
        rates, resolved = prices.lookup('codex')
        self.assertEqual(resolved, 'gpt-6.2-astra')
        self.assertAlmostEqual(prices.cost(rates, input=1_000_000, output=1_000_000), 9.0)
        self.assertEqual(prices.lookup('totally-unknown-model'), (None, None))


class Limits(unittest.TestCase):
    def test_claude_usage_windows_scopes_and_breakdown(self):
        data = {'five_hour': {'utilization': 42.0, 'resets_at': '2026-12-08T20:00:00Z'},
                'seven_day': {'utilization_precise': 71.5, 'resets_at': '2026-12-12T20:00:00Z'},
                'seven_day_opus': None,
                'limits': [{'kind': 'weekly_scoped', 'percent': 96, 'resets_at': '2026-12-12T20:00:00Z',
                            'scope': {'model': {'display_name': 'Fable'}}, 'severity': 'warning'}],
                'seven_day_breakdown': {'rows': [{'key': 'claude_code', 'display_name': 'Claude Code', 'percent': 92}]}}
        windows, extras = limits.parse_claude_usage(data)
        self.assertEqual([(w.kind, w.minutes, w.general) for w in windows],
                         [('session', 300, True), ('weekly', 10080, True), ('scoped', 10080, False)])
        self.assertAlmostEqual(windows[1].remaining, 28.5)
        self.assertEqual(windows[2].scope, 'Fable')
        self.assertEqual(extras['breakdown'][0]['share'], 92)
        self.assertEqual(extras['severity'], {'weekly_scoped': 'warning'})

    def test_codex_windows_classified_by_length_not_slot(self):
        data = {'rate_limit': {'primary_window': {'used_percent': 14, 'limit_window_seconds': 604800, 'reset_at': 2_000_000_000},
                               'secondary_window': {'used_percent': 0, 'limit_window_seconds': 18000, 'reset_at': 2_000_000_000}},
                'credits': {'has_credits': True, 'balance': '12.5'}}
        windows, extras = limits.parse_codex_usage(data)
        self.assertEqual([(w.kind, w.minutes) for w in windows], [('session', 300), ('weekly', 10080)])
        self.assertEqual(extras['credits']['balance'], '12.5')

    def test_pace_projects_exhaustion(self):
        now = 1_000_000
        window = Window('5 saat', 300, 20, now + 3 * 3600, kind='session')   # 80% used, 40% of the window gone
        info = pace(window, now)
        self.assertGreater(info['ratio'], 1)
        self.assertIsNotNone(info['exhausts'])
        self.assertLess(info['exhausts'], window.reset)


class Service(unittest.TestCase):
    def test_icon_uses_tightest_fresh_general_window(self):
        now = 10_000
        accounts = [Account('a', 'Claude', 'x', 'Max', 'Yerel', now,
                            [Window('5 saat', 300, 58, now + 100), Window('Haftalık', 10080, 71, now + 1000),
                             Window('Haftalık · Fable', 10080, 4, now + 1000, general=False)]),
                    Account('b', 'Codex', 'y', 'Plus', 'Yerel', now, [Window('Haftalık', 10080, 14, now + 1000)])]
        self.assertEqual(icon_value(accounts, now), 14)
        self.assertEqual(icon_value(accounts, now, excluded={'b'}), 58)
        self.assertIsNone(icon_value([], now))


class Omni(unittest.TestCase):
    def test_combo_alias_resolves_to_most_frequent_upstream(self):
        logs = [{'comboName': 'codex', 'model': 'gpt-6.2-astra'}] * 3 + [{'comboName': 'codex', 'model': 'gpt-6.2-sol'},
                                                                        {'requestedModel': 'fast', 'model': 'kimi-k3'},
                                                                        {'model': 'direct-model'}]
        with patch.object(OmniClient, 'get', return_value={'logs': logs}) as get:
            self.assertEqual(combo_aliases('http://127.0.0.1:20128', 'oma_x'), {'codex': 'gpt-6.2-astra', 'fast': 'kimi-k3'})
            self.assertIn('/api/usage/call-logs', get.call_args[0][0])

    def test_traffic_shape(self):
        data = {'summary': {'totalRequests': 10, 'totalTokens': 500, 'totalCost': 1.5, 'successRatePct': 90},
                'byModel': [{'model': 'm1', 'provider': 'codex', 'requests': 4, 'promptTokens': 100, 'completionTokens': 20},
                            {'model': 'm2', 'requests': 6, 'totalTokens': 380}],
                'dailyTrend': [{'date': '2026-12-01', 'totalTokens': 500, 'requests': 10}]}
        with patch.object(OmniClient, 'get', return_value=data) as get:
            result = traffic('http://127.0.0.1:20128', 'oma_x', '7d')
            self.assertIn('range=7d', get.call_args[0][0])
        self.assertEqual([m['name'] for m in result['models']], ['m2', 'm1'])
        self.assertEqual(result['models'][1]['tokens'], 120)
        self.assertEqual(result['summary']['tokens'], 500)
        with patch.object(OmniClient, 'get', return_value=data) as get:
            traffic('http://127.0.0.1:20128', 'oma_x', 'month', '2026-12-01', '2026-12-08')
            self.assertIn('startDate=2026-12-01&endDate=2026-12-08', get.call_args[0][0])


class UsageView(unittest.TestCase):
    def rows(self):
        base = {'profile': 'p', 'hour': 10, 'project': '/w/app', 'sidechain': 0, 'cache_write_1h': 0, 'reasoning': 0}
        return [dict(base, agent='claude', day='2026-12-07', model='claude-opus-5-5', route='direct', input=10,
                     output=1000, cache_read=9000, cache_write=0, requests=3),
                dict(base, agent='codex', day='2026-12-08', model='codex', route='omniroute', input=100, output=50,
                     cache_read=0, cache_write=0, requests=1, sidechain=1)]

    def test_totals_filters_and_unpriced(self):
        prices = pricing.Prices({'claude-opus-5-5': (5.0, 25.0, 0.5, 6.25, 10.0)})
        report = usage_view.build(self.rows(), prices, '7d', today=date(2026, 12, 8))
        self.assertEqual(report['totals']['tokens'], 10 + 1000 + 9000 + 150)
        self.assertEqual(report['totals']['unpriced'], 150)
        self.assertAlmostEqual(report['totals']['cost'], (10 * 5 + 1000 * 25 + 9000 * 0.5) / 1e6, delta=1e-4)
        self.assertEqual(len(report['chart']), 7)
        only = usage_view.build(self.rows(), prices, '7d', route='omniroute', today=date(2026, 12, 8))
        self.assertEqual(only['totals']['tokens'], 150)
        aliased = usage_view.build(self.rows(), pricing.Prices({'gpt-x': (1, 1, 0, 0, 0)}, aliases={'codex': 'gpt-x'}),
                                   '7d', agent='codex', today=date(2026, 12, 8))
        self.assertEqual(aliased['totals']['unpriced'], 0)
        self.assertTrue(aliased['models'][0]['alias'])


class Strings(unittest.TestCase):
    def test_every_key_used_by_the_interface_exists_in_both_languages(self):
        used = set()
        for path in QML.glob('*.qml'):
            used |= set(re.findall(r'I18n\.t\("([a-z]+\.[A-Za-z0-9.]*[A-Za-z0-9])"', path.read_text(encoding='utf-8')))
        used |= {f'period.{p}' for p in usage_view.PERIODS} | {f'tokens.title.{p}' for p in usage_view.PERIODS}
        used |= {f'step.{s}' for s in ('hour', 'day', 'week', 'month')} | {f'unit.{u}' for u in 'KMBT'}
        used |= {f'err.{code}' for code in ('claude_no_login', 'claude_expired', 'bad_credentials', 'codex_no_login',
                                            'codex_expired', 'codex_api_key', 'http', 'network', 'unknown')}
        self.assertEqual(sorted(used - set(i18n.TR)), [])
        self.assertEqual(sorted(set(i18n.TR) ^ set(i18n.EN)), [])
        for key in i18n.TR:
            self.assertEqual(sorted(re.findall(r'%\d(?!\d)', i18n.TR[key])), sorted(re.findall(r'%\d(?!\d)', i18n.EN[key])), key)

    def test_language_choice(self):
        self.assertEqual(i18n.language('en'), 'en')
        with patch.dict(os.environ, {'LC_ALL': '', 'LC_MESSAGES': '', 'LANG': 'tr_TR.UTF-8'}):
            self.assertEqual(i18n.language('auto'), 'tr')


class Interface(unittest.TestCase):
    def test_qml_loads_and_renders_demo_without_warnings(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtQuickControls2 import QQuickStyle
        from PySide6.QtWidgets import QApplication
        QQuickStyle.setStyle('Basic')
        app = QApplication.instance() or QApplication([])
        from ai_usage.demo import DemoService
        from ai_usage.backend import Backend
        from ai_usage.gui import quick
        # Qt writes QML warnings to stderr; a Python message handler would deadlock with the QML loader thread
        log = tempfile.TemporaryFile()
        saved = os.dup(2)
        os.dup2(log.fileno(), 2)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                backend = Backend(DemoService(Path(tmp)), demo=True)
                backend.timer.stop()
                views = [quick(backend, True), quick(backend, False)]
                for view in views:
                    view.resize(440, 700)
                    view.show()
                    self.assertEqual([e.toString() for e in view.errors()], [])
                backend.refresh()
                deadline = time.monotonic() + 10
                while (backend.status['busy'] or backend.tokens is None) and time.monotonic() < deadline:
                    app.processEvents()
                    time.sleep(0.01)
                for tab in ('tokens', 'settings', 'limits'):
                    backend.showTab.emit(tab)
                    app.processEvents()
                    for view in views:
                        self.assertFalse(view.grabFramebuffer().isNull())
                state = json.loads(backend.state_text())
                self.assertEqual(len(state['accounts']), 3)
                self.assertGreater(state['tokens']['totals']['tokens'], 0)
                self.assertIn('traffic', state['omni'])
        finally:
            os.dup2(saved, 2)
            os.close(saved)
        log.seek(0)
        problems = log.read().decode(errors='replace').splitlines()
        log.close()
        self.assertEqual([p for p in problems if 'qml' in p.lower() or 'TypeError' in p or 'ReferenceError' in p], [])


    def test_application_starts_in_demo_mode(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from ai_usage.demo import DemoService
        from ai_usage.gui import App
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'WAYLAND_DISPLAY': ''}):
            main = App(app, DemoService(Path(tmp)), demo=True, mode="window")
            main.backend.timer.stop()
            deadline = time.monotonic() + 10
            while (main.backend.status['busy'] or main.backend.tokens is None) and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            self.assertEqual(main._icon[0], 14)        # tightest demo window
            self.assertIn('Codex', main._icon[1])
            self.assertTrue(main.window.isVisible())
            main.toggle_panel(main.tray.geometry())
            self.assertTrue(main.panel.isVisible())
            main.toggle_panel(main.tray.geometry())
            self.assertFalse(main.panel.isVisible())
            main.window.close()


    def test_service_mode_has_no_icon_and_serves_the_widget(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from ai_usage import bus
        from ai_usage.demo import DemoService
        from ai_usage.daemon import ServiceApp
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'WAYLAND_DISPLAY': ''}):
            main = ServiceApp(app, DemoService(Path(tmp)), demo=True)
            main.backend.timer.stop()
            main.backend.refresh()
            deadline = time.monotonic() + 10
            while (main.backend.status['busy'] or main.backend.tokens is None) and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            self.assertIsNone(main.tray)
            self.assertIsNone(main.window)                 # a D-Bus start never pops a window
            state = json.loads(main.backend.state_text())
            self.assertEqual(state['icon']['value'], 14)
            self.assertTrue(any('Codex' in line for line in state['icon']['lines']))
            self.assertEqual(state['rev'], main.backend.rev)
            backend = main.backend
            self.assertTrue(bus.dispatch(backend, 'quit', '[]').startswith('error'))          # not reachable
            self.assertTrue(bus.dispatch(backend, 'setIncluded', '["x"]').startswith('error'))
            self.assertTrue(bus.dispatch(backend, 'setIncluded', '[1, true]').startswith('error'))
            self.assertTrue(bus.dispatch(backend, 'setOption', '["theme", {"a": 1}]').startswith('error'))
            before = backend.rev
            self.assertEqual(bus.dispatch(backend, 'setOption', '["theme", "light"]'), 'ok')
            self.assertEqual(backend.cfg['theme'], 'light')
            core = json.loads(backend.state_text(strings=False))     # what the bus serves
            self.assertGreater(backend.rev, before)
            self.assertNotIn('strings', core)
            self.assertEqual(core['lang'], backend.lang())
            self.assertIn('tab.limits', json.loads(backend.strings_text(core['lang'])))
            # a folder picked in the window client must exist
            self.assertEqual(bus.dispatch(backend, 'addProfilePath', json.dumps(['claude', tmp])), 'ok')
            self.assertIn(str(Path(tmp).resolve()), backend.cfg['claude_profiles'])
            bus.dispatch(backend, 'addProfilePath', json.dumps(['claude', tmp + '/missing']))
            self.assertEqual(len(backend.cfg['claude_profiles']), 1)
            self.assertTrue(bus.dispatch(backend, 'addProfilePath', '["gemini", "/tmp"]') in ('ok',) and
                            'gemini_profiles' not in backend.cfg)
            # changes that land together become one revision
            rev = backend.rev
            backend.publish(); backend.publish(); backend.publish()
            backend.state_text()
            self.assertEqual(backend.rev, rev + 1)


    def test_interface_slots_change_settings_and_secrets(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from ai_usage import autostart
        from ai_usage.backend import Backend
        from ai_usage.service import Service, load_settings
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / 'home'
            env = {'HOME': str(home), 'XDG_CONFIG_HOME': str(home / '.config'), 'XDG_DATA_HOME': str(home / '.local/share'),
                   'CLAUDE_CONFIG_DIR': '', 'CODEX_HOME': '', 'AI_USAGE_OMNI_TOKEN': ''}
            # other agents' logs and logins are never looked for here, whatever the real environment says
            with patch.dict(os.environ, env), patch('ai_usage.backend.whoami', return_value={'connections': 3, 'scope': 'read'}), \
                    patch('ai_usage.pricing.fetch', side_effect=OSError('offline in tests')), \
                    patch('ai_usage.logs.sources', return_value={}), patch('ai_usage.quota.providers', return_value={}):
                root = Path(tmp) / 'data'
                backend = Backend(Service(root))
                backend.timer.stop()

                def settle():
                    deadline = time.monotonic() + 15
                    while (backend._pending_parts or backend._busy_tokens or backend._busy_omni) and time.monotonic() < deadline:
                        app.processEvents()
                        time.sleep(0.01)
                    app.processEvents()

                backend.setOmni('http://example.com', 'oma_x')            # remote plain HTTP is refused
                self.assertFalse(backend.omni_test['ok'])
                self.assertEqual(load_settings(root)['omni'], '')
                backend.setOmni('http://127.0.0.1:9/', 'oma_secret')       # nothing listens: fails fast
                settle()
                self.assertEqual(load_settings(root)['omni'], 'http://127.0.0.1:9')
                secrets = root / 'secrets.json'
                self.assertEqual(json.loads(secrets.read_text())['omni_token'], 'oma_secret')
                self.assertEqual(secrets.stat().st_mode & 0o777, 0o600)
                self.assertNotIn('oma_secret', (root / 'settings.json').read_text())
                self.assertTrue(any('OmniRoute' in note for note in backend.notes))
                backend.testOmni('', '')
                deadline = time.monotonic() + 5
                while backend.omni_test.get('busy') and time.monotonic() < deadline:
                    app.processEvents()
                self.assertTrue(backend.omni_test['ok'])
                backend.setOmni('', '')                                    # disconnect forgets the token
                settle()
                self.assertNotIn('omni_token', json.loads(secrets.read_text()))

                backend.setAlias('Codex', 'gpt-6.2-astra')
                backend.setTokenFilter('7d', 'codex', 'omniroute')
                backend.setIncluded('acct-1', False)
                settle()
                cfg = load_settings(root)
                self.assertEqual(cfg['aliases'], {'codex': 'gpt-6.2-astra'})
                self.assertEqual((cfg['period'], cfg['agent'], cfg['route']), ('7d', 'codex', 'omniroute'))
                self.assertEqual(cfg['excluded'], ['acct-1'])
                self.assertEqual(backend.tokens['period'], '7d')
                backend.setIncluded('acct-1', True)
                self.assertEqual(load_settings(root)['excluded'], [])

                extra = home / 'work-claude'
                extra.mkdir(parents=True)
                backend.cfg['claude_profiles'] = [str(extra)]
                backend.removeProfile('claude', str(extra.resolve()))
                settle()
                self.assertEqual(load_settings(root)['claude_profiles'], [])

                if sys.platform.startswith('linux'):
                    backend.setAutostart(True)
                    self.assertTrue((home / '.config/autostart' / f'{autostart.APP_ID}.desktop').exists())
                    self.assertTrue(json.loads(backend.state_text())['settings']['autostart'])
                    backend.setAutostart(False)
                    self.assertFalse(autostart.enabled())


if __name__ == '__main__':
    unittest.main()
