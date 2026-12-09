"""Turns aggregated token rows into the report the Tokens view and the CLI show."""

import os
import re
from collections import defaultdict
from datetime import date, timedelta

from . import agents as agent_info

PERIODS = ('today', '7d', '30d', 'month', '90d', '365d', 'all')
TOKEN_FIELDS = ('input', 'output', 'cache_read', 'cache_write', 'cache_write_1h')

CLAUDE_NEW = re.compile(r'^claude-([a-z]+)-(\d+(?:-\d{1,2})?)(?:-\d{8})?$')
CLAUDE_OLD = re.compile(r'^claude-(\d+(?:-\d{1,2})?)-([a-z]+)(?:-\d{8})?$')


def pretty_model(model):
    tail = model.rsplit('/', 1)[-1]
    tail = re.sub(r'\[[^\]]*\]$', '', tail)
    match = CLAUDE_NEW.match(tail)
    if match:
        return f'{match.group(1).capitalize()} {match.group(2).replace("-", ".")}'
    match = CLAUDE_OLD.match(tail)
    if match:
        return f'{match.group(2).capitalize()} {match.group(1).replace("-", ".")}'
    if tail.startswith('gpt-'):
        return 'GPT-' + tail[4:]
    return tail


def period_range(period, today, first_day=None):
    """Inclusive (first, last) ISO days and the chart granularity for a period key."""
    last = today
    if period == 'today':
        first, step = today, 'hour'
    elif period == '7d':
        first, step = today - timedelta(days=6), 'day'
    elif period == '30d':
        first, step = today - timedelta(days=29), 'day'
    elif period == 'month':
        first, step = today.replace(day=1), 'day'
    elif period == '90d':
        first, step = today - timedelta(days=89), 'week'
    elif period == '365d':
        first, step = today - timedelta(days=364), 'month'
    else:
        start = date.fromisoformat(first_day) if first_day else today - timedelta(days=364)
        first = min(start, today)
        span = (today - first).days
        step = 'day' if span <= 45 else 'week' if span <= 120 else 'month'
    return first, last, step


def bucket_start(day, step):
    if step == 'week':
        return day - timedelta(days=day.weekday())
    if step == 'month':
        return day.replace(day=1)
    return day


def buckets(first, last, step):
    if step == 'hour':
        return [(f'{hour:02d}', hour) for hour in range(24)]
    out, cursor = [], bucket_start(first, step)
    while cursor <= last:
        out.append((cursor.isoformat(), cursor))
        if step == 'day':
            cursor += timedelta(days=1)
        elif step == 'week':
            cursor += timedelta(days=7)
        else:
            cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
    return out


def project_name(path):
    if not path:
        return ''
    trimmed = path.rstrip('/\\')
    return os.path.basename(trimmed) or trimmed


def row_tokens(row):
    return sum(row[name] for name in TOKEN_FIELDS)


def build(rows, prices, period='30d', agent='all', route='all', today=None, first_day=None, slot_map=None):
    """Report for rows already limited to the period (or a superset of it).

    ``agent`` is 'all' or an agent id, ``route`` is 'all', 'direct' or a router id such
    as 'omniroute'. Tokens of models without a known price are counted, never priced.
    ``slot_map`` ({agent: colour slot}, see agents.slots) decides which agents get a chart
    series of their own; the rest share the ``other`` series.
    """
    today = today or date.today()
    first, last, step = period_range(period, today, first_day)
    first_iso, last_iso = first.isoformat(), last.isoformat()
    if slot_map is None:
        slot_map = agent_info.slots({row['agent'] for row in rows})
    slots = buckets(first, last, step)
    index = {key: i for i, (key, _) in enumerate(slots)}
    chart = [{'key': key, 'cost': 0.0} for key, _ in slots]
    totals = defaultdict(float)
    for field in TOKEN_FIELDS + ('reasoning', 'requests', 'tokens', 'cost', 'unpriced'):
        totals[field] = 0   # every key present even for an empty period
    by_agent = defaultdict(lambda: defaultdict(float))
    models, projects, routes = {}, {}, defaultdict(float)
    daily = defaultdict(int)
    hours = [0] * 24
    heat = [[0] * 24 for _ in range(7)]
    sidechain = 0
    for row in rows:
        if not (first_iso <= row['day'] <= last_iso):
            continue
        if agent != 'all' and row['agent'] != agent:
            continue
        if route != 'all' and row['route'] != route:
            continue
        tokens = row_tokens(row)
        rates, resolved = prices.lookup(row['model'])
        cost = prices.cost(rates, **{name: row[name] for name in TOKEN_FIELDS}) if rates else None
        name = row['agent']
        for field in TOKEN_FIELDS + ('reasoning', 'requests'):
            totals[field] += row[field]
            by_agent[name][field] += row[field]
        totals['tokens'] += tokens
        by_agent[name]['tokens'] += tokens
        routes[row['route']] += tokens
        if cost is None:
            totals['unpriced'] += tokens
            by_agent[name]['unpriced'] += tokens
        else:
            totals['cost'] += cost
            by_agent[name]['cost'] += cost
        day = date.fromisoformat(row['day'])
        key = f'{row["hour"]:02d}' if step == 'hour' else bucket_start(day, step).isoformat()
        if key in index:
            slot = chart[index[key]]
            series_key = name if name in slot_map else agent_info.OTHER
            slot[series_key] = slot.get(series_key, 0) + tokens
            slot['cost'] += cost or 0.0
        daily[row['day']] += tokens
        hours[row['hour']] += tokens
        heat[day.weekday()][row['hour']] += tokens
        if row['sidechain']:
            sidechain += tokens
        mkey = (name, row['model'], row['route'])
        model = models.setdefault(mkey, {'model': row['model'], 'name': pretty_model(row['model']), 'agent': name,
                                         'route': row['route'], 'tokens': 0, 'cost': 0.0, 'unpriced': 0,
                                         'requests': 0, 'priced_as': resolved, 'alias': False,
                                         **{field: 0 for field in TOKEN_FIELDS}})
        model['tokens'] += tokens
        model['requests'] += row['requests']
        for field in TOKEN_FIELDS:
            model[field] += row[field]
        if cost is None:
            model['unpriced'] += tokens
        else:
            model['cost'] += cost
        model['alias'] = row['model'].lower() in prices.aliases
        pkey = row['project']
        project = projects.setdefault(pkey, {'path': pkey, 'name': project_name(pkey), 'tokens': 0, 'cost': 0.0,
                                             'unpriced': 0, 'agents': {}, 'requests': 0})
        project['tokens'] += tokens
        project['agents'][name] = project['agents'].get(name, 0) + tokens
        project['requests'] += row['requests']
        if cost is None:
            project['unpriced'] += tokens
        else:
            project['cost'] += cost
    model_list = sorted(models.values(), key=lambda item: item['tokens'], reverse=True)
    for item in model_list:
        item['cost'] = None if item['unpriced'] >= item['tokens'] else round(item['cost'], 4)
        item['partial'] = 0 < item['unpriced'] < item['tokens']
        item['share'] = item['tokens'] / totals['tokens'] if totals['tokens'] else 0
    project_list = sorted(projects.values(), key=lambda item: item['tokens'], reverse=True)
    for item in project_list:
        item['cost'] = round(item['cost'], 4)
        item['agents'] = [{'agent': key, 'tokens': value}
                          for key, value in sorted(item['agents'].items(), key=lambda kv: -kv[1]) if value]
        item['share'] = item['tokens'] / totals['tokens'] if totals['tokens'] else 0
    days = (last - first).days + 1
    active = [value for value in daily.values() if value]
    busiest = max(daily.items(), key=lambda item: item[1]) if daily else None
    prompt = totals['input'] + totals['cache_read'] + totals['cache_write'] + totals['cache_write_1h']
    insights = {
        'days': days,
        'active_days': len(active),
        'avg_per_active_day': (totals['tokens'] / len(active)) if active else 0,
        'cost_per_day': totals['cost'] / days if days else 0,
        'busiest_day': {'day': busiest[0], 'tokens': busiest[1]} if busiest and busiest[1] else None,
        'cache_hit_rate': totals['cache_read'] / prompt if prompt else None,
        'subagent_share': sidechain / totals['tokens'] if totals['tokens'] else 0,
        'output_share': totals['output'] / totals['tokens'] if totals['tokens'] else 0,
        'reasoning': int(totals['reasoning']),
    }
    present = [name for name, values in by_agent.items() if values['tokens'] or values['requests']]
    series = agent_info.series(present, slot_map)
    for item in chart:
        item['total'] = sum(item.get(key, 0) for key in series)
        item['cost'] = round(item['cost'], 4)
    return {
        'period': period, 'first': first_iso, 'last': last_iso, 'step': step, 'agent': agent, 'route': route,
        'totals': {key: (round(value, 4) if key == 'cost' else int(value)) for key, value in totals.items()}
        | {'tokens': int(totals['tokens']), 'cost': round(totals['cost'], 4), 'unpriced': int(totals['unpriced'])},
        'agents': {name: {'tokens': int(values['tokens']), 'cost': round(values['cost'], 4),
                          'unpriced': int(values['unpriced']), 'requests': int(values['requests'])}
                   for name, values in sorted(by_agent.items(), key=lambda kv: -kv[1]['tokens'])
                   if values['tokens'] or values['requests']},
        'series': series,
        'routes': [{'route': key, 'name': agent_info.route_name(key), 'tokens': int(value)}
                   for key, value in sorted(routes.items(), key=lambda kv: -kv[1])],
        'route_names': {key: agent_info.route_name(key) for key in routes},
        'chart': chart,
        'models': model_list,
        'projects': project_list[:50],
        'project_count': len(project_list),
        'hours': hours,
        'heat': heat,
        'insights': insights,
        'prices_as_of': prices.as_of,
    }
