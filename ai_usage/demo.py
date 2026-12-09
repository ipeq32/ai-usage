"""Synthetic data for screenshots and trying the app: no accounts, logs or network are touched."""

import math
import time
from datetime import date, timedelta

from . import agents as agent_info
from . import pricing, usage_view
from .model import Account, Report, Window
from .service import Service

PROJECTS = ['/home/demo/web-shop', '/home/demo/api', '/home/demo/mobile', '/home/demo/infra', '/home/demo/docs']
MODELS = [('claude', 'claude-opus-5-5', 'direct', 1.0), ('claude', 'claude-sonnet-5-5', 'direct', 0.18),
          ('codex', 'gpt-6.2-astra', 'direct', 0.22), ('codex', 'gpt-6.2-sol', 'direct', 0.12),
          ('codex', 'codex', 'omniroute', 0.05), ('gemini', 'gemini-3.5-pro', 'direct', 0.07),
          ('opencode', 'kimi-k3', 'openrouter', 0.04)]


def demo_rows(today=None, days=200):
    today = today or date.today()
    rows = []
    for back in range(days):
        day = today - timedelta(days=back)
        if back % 11 == 6:
            continue
        wave = 1.4 + math.sin(back * 0.31) + 0.5 * math.cos(back * 0.07)
        for index, (agent, model, route, weight) in enumerate(MODELS):
            for hour in (9, 11, 14, 16, 21):
                volume = int(2_000_000 * wave * weight * (1 + 0.3 * math.sin(hour + index + back)))
                if volume <= 0:
                    continue
                rows.append({'agent': agent, 'profile': 'demo', 'day': day.isoformat(), 'hour': hour, 'model': model,
                             'route': route, 'project': PROJECTS[(back + hour + index) % len(PROJECTS)],
                             'sidechain': 1 if (hour + index) % 3 == 0 and agent == 'claude' else 0,
                             'input': volume // 200, 'output': volume // 60, 'cache_read': int(volume * 0.9),
                             'cache_write': volume // 30, 'cache_write_1h': volume // 40,
                             'reasoning': volume // 200 if agent == 'codex' else 0, 'requests': max(1, volume // 90_000)})
    return rows


class DemoService(Service):
    def __init__(self, root):
        super().__init__(root, cfg=None)
        self.cfg.update(omni='http://127.0.0.1:20128', omni_traffic=True)
        self.rows = demo_rows()
        self.auto_aliases = {'codex': 'gpt-6.2-astra'}

    def limits(self, parts=('local', 'omni')):
        now = int(time.time())
        accounts = [
            Account('demo-claude', 'Claude', 'ada@example.com', 'Max 20x', 'Yerel · ~/.claude', now,
                    [Window('5 saat', 300, 58, now + 2 * 3600 + 900, kind='session'),
                     Window('Haftalık', 10080, 71, now + 4 * 86400, kind='weekly'),
                     Window('Haftalık · Fable', 10080, 96, now + 4 * 86400, general=False, kind='scoped', scope='Fable')],
                    agent='claude', plan='Max 20x',
                    extras={'breakdown': [{'key': 'claude_code', 'label': 'Claude Code', 'share': 92, 'of_limit': 27},
                                          {'key': 'chat', 'label': 'Chats', 'share': 6, 'of_limit': 2},
                                          {'key': 'cowork', 'label': 'Cowork', 'share': 2, 'of_limit': 1}]}),
            Account('demo-codex', 'Codex', 'deniz@example.com', 'Plus', 'Yerel · ~/.codex', now,
                    [Window('5 saat', 300, 100, None, kind='session'),
                     Window('Haftalık', 10080, 14, now + 36 * 3600, kind='weekly')], agent='codex', plan='Plus'),
            Account('demo-omni', 'claude', 'is@example.com', 'Pro', 'OmniRoute · 4f2a91c0', now - 1500,
                    [Window('session', 300, 83, now + 3 * 3600, kind='session'),
                     Window('weekly', 10080, 47, now + 5 * 86400, kind='weekly')],
                    agent='claude', plan='Pro', max_age=5100, extras={'speed': {'tps': 61.4, 'ttft_ms': 820}}),
        ]
        return Report([account for account in accounts
                       if ('omni' if account.source.startswith('OmniRoute') else 'local') in parts])

    def omni_traffic(self, period='30d', first=None, last=None):
        days = {'today': 1, '7d': 7, '30d': 30, 'month': date.today().day, '90d': 90, '365d': 200, 'all': 200}.get(period, 30)
        today = date.today()
        daily = []
        for back in range(days - 1, -1, -1):
            volume = int(9_000_000 * (1.3 + math.sin(back * 0.4)))
            daily.append({'day': (today - timedelta(days=back)).isoformat(), 'tokens': volume,
                          'requests': volume // 60_000, 'cost': volume / 1e6 * 0.9})
        total = sum(row['tokens'] for row in daily)
        split = [('gpt-6.2-astra', 'codex', 0.46), ('claude-sonnet-5-5', 'claude', 0.31),
                 ('gemini-3.5-pro', 'gemini', 0.15), ('kimi-k3', 'kimi', 0.08)]
        models = [{'name': name, 'provider': provider, 'requests': int(total * share) // 60_000,
                   'tokens': int(total * share), 'prompt': int(total * share * 0.3),
                   'completion': int(total * share * 0.05), 'cached': int(total * share * 0.65),
                   'cost': round(total * share / 1e6 * 0.9, 2)} for name, provider, share in split]
        accounts = [dict(model, name=label) for model, label in
                    zip(models, ['codex · team@example.com', 'claude · is@example.com', 'gemini · ada@example.com', 'kimi · api key'])]
        return {'address': self.cfg['omni'], 'estimated': True, 'daily': daily, 'models': models,
                'providers': [], 'accounts': accounts,
                'summary': {'requests': sum(row['requests'] for row in daily), 'tokens': total,
                            'prompt': int(total * 0.3), 'completion': int(total * 0.05), 'cached': int(total * 0.65),
                            'cost': round(total / 1e6 * 0.9, 2), 'success_rate': 99.2, 'latency_ms': 1840,
                            'fallbacks': 37, 'accounts': 4}}

    def scan(self, progress=None):
        return 0

    def load_prices(self, online=False):
        self.prices = pricing.Prices({}, pricing.SNAPSHOT_DATE, {**self.auto_aliases, **(self.cfg.get('aliases') or {})})
        return self.prices

    def token_report(self, period='30d', agent='all', route='all', today=None):
        prices = self.prices or self.load_prices()
        first_day = min(row['day'] for row in self.rows)
        known = ['claude', 'codex', 'gemini', 'opencode']
        slot_map = agent_info.slots(known)
        report = usage_view.build(self.rows, prices, period, agent, route, today, first_day, slot_map)
        report['first_scan_day'] = first_day
        report['known'] = [{'id': name, 'name': agent_info.name(name), 'slot': slot_map.get(name)} for name in known]
        report['names'] = {name: agent_info.name(name) for name in known}
        return report
