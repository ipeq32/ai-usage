"""LiteLLM proxy: the key's own daily activity and budget.

Checked against BerriAI/litellm @85ddfb0 (paths under litellm/):
- Port 4000 (proxy/proxy_cli.py:L1139). Auth: Authorization: Bearer <master or virtual key>.
- GET /user/daily/activity, start_date/end_date YYYY-MM-DD (required), page, page_size <= 1000
  (proxy/management_endpoints/internal_user_endpoints.py:L3330-3434). Non-admin keys may call it
  (proxy/_types.py:L976; proxy/auth/route_checks.py:L470) and see only their own user; a key
  without user_id gets 403 (internal_user_endpoints.py:L3304-3313;
  proxy/management_endpoints/common_utils.py:L198-222).
- Response: results[{date, metrics, breakdown{models, providers, ...}}] and metadata{total_*,
  page, total_pages, has_more} (types/proxy/management_endpoints/common_daily_activity.py:
  L21-51 metrics, L117-138 breakdown, L140-190 metadata). Pages cut the stored daily rows, and
  metadata totals only the rows of that page (proxy/management_endpoints/
  common_daily_activity.py:L648-695, L1084-1086), so days, breakdowns and totals are summed
  across pages here.
- GET /key/info with no ?key= reads the caller's own key: {key, info{key_alias, spend,
  max_budget, budget_duration, budget_reset_at, models, user_id, ...}}
  (proxy/management_endpoints/key_management_endpoints.py:L5748-5887; proxy/schema.prisma:L718).
  A key missing from the key table is 404 (L5845), which is how a master key outside the
  database answers.
UNVERIFIED: the budget_duration parser is not in the clone; s/m/h/d/w/mo units are assumed.
"""

import re
import time
from datetime import date, timedelta
from urllib.parse import urlsplit

from . import PERIOD_DAYS, Client, Router, SourceError, empty_traffic, number, ranked, row
from ..model import Account, Report, digest
from ..quota import balance, window

NAME = 'LiteLLM'
PAGE_SIZE = 1000
MAX_PAGES = 20             # a huge instance must not stall a refresh
MAX_DAYS = 365             # 'all' and long custom ranges read the last year

# metadata key -> metrics key, so page totals and day metrics add up the same way
META = {'total_spend': 'spend', 'total_prompt_tokens': 'prompt_tokens',
        'total_completion_tokens': 'completion_tokens', 'total_tokens': 'total_tokens',
        'total_cache_read_input_tokens': 'cache_read_input_tokens', 'total_api_requests': 'api_requests',
        'total_successful_requests': 'successful_requests', 'total_failed_requests': 'failed_requests',
        'total_response_time_ms': 'total_response_time_ms', 'total_timed_requests': 'timed_requests'}
METRICS = tuple(META.values())


def span(period, first, last, limit=MAX_DAYS):
    """Inclusive (start, end) dates: ``first``..``last`` when valid, else the period's length;
    never more than ``limit`` days ending on ``last`` ('all' becomes the last year)."""
    end = _date(last) or date.today()
    start = _date(first)
    if start is None or start > end:
        start = end - timedelta(days=PERIOD_DAYS.get(period, 30) - 1)
    return max(start, end - timedelta(days=limit - 1)), end


def _date(text):
    try:
        return date.fromisoformat(text) if isinstance(text, str) else None
    except ValueError:
        return None


def _add(total, source, keys=None):
    """Add the numeric fields of ``source`` into ``total``; fields the router left out stay absent."""
    if not isinstance(source, dict):
        return total
    for key, target in (keys or {name: name for name in METRICS}).items():
        value = number(source.get(key))
        if value is not None:
            total[target] = total.get(target, 0) + value
    return total


def _entries(mapping):
    return [(str(name), entry) for name, entry in mapping.items() if isinstance(entry, dict)] \
        if isinstance(mapping, dict) else []


def _requests(metrics):
    if metrics.get('api_requests'):
        return metrics['api_requests']
    return (metrics.get('successful_requests') or 0) + (metrics.get('failed_requests') or 0)


def _tokens(metrics):
    if metrics.get('total_tokens'):
        return metrics['total_tokens']
    return (metrics.get('prompt_tokens') or 0) + (metrics.get('completion_tokens') or 0)


def _latency(metrics):
    timed = metrics.get('timed_requests')
    return metrics['total_response_time_ms'] / timed if timed and 'total_response_time_ms' in metrics else None


def _row(name, metrics):
    return row(name, requests=_requests(metrics), prompt=metrics.get('prompt_tokens'),
               completion=metrics.get('completion_tokens'), cached=metrics.get('cache_read_input_tokens'),
               cost=metrics.get('spend'), tokens=_tokens(metrics), latency_ms=_latency(metrics))


def _activity(client, params):
    try:
        body = client.get('/user/daily/activity', params)
    except SourceError as error:
        if '(HTTP 403)' in str(error):
            raise SourceError('LiteLLM: bu anahtar bir kullanıcıya bağlı değil (user_id yok) ya da bu rotaya '
                              'izni yok; günlük kullanım için kullanıcıya bağlı bir anahtar veya yönetici '
                              'anahtarı girin (HTTP 403).') from None
        raise
    if not isinstance(body, dict) or not isinstance(body.get('results'), list):
        raise SourceError('LiteLLM: beklenmeyen günlük kullanım yanıtı; sürümü kontrol edin.')
    return body


def traffic(url, token, period='30d', first=None, last=None):
    """Daily spend, tokens and requests the key's user (or, for an admin key, everyone) sent."""
    client = Client(NAME, url, token)
    start, end = span(period, first, last)
    days, models, providers, totals = {}, {}, {}, {}
    for page in range(1, MAX_PAGES + 1):
        body = _activity(client, {'start_date': start.isoformat(), 'end_date': end.isoformat(),
                                  'page': page, 'page_size': PAGE_SIZE})
        for item in body['results']:
            if not isinstance(item, dict) or _date(str(item.get('date'))[:10]) is None:
                continue
            _add(days.setdefault(str(item['date'])[:10], {}), item.get('metrics'))
            breakdown = item.get('breakdown') if isinstance(item.get('breakdown'), dict) else {}
            for name, entry in _entries(breakdown.get('models')):
                _add(models.setdefault(name, {}), entry.get('metrics'))
            for name, entry in _entries(breakdown.get('providers')):
                _add(providers.setdefault(name, {}), entry.get('metrics'))
        meta = body.get('metadata') if isinstance(body.get('metadata'), dict) else {}
        _add(totals, meta, META)
        if meta.get('has_more') is not True:
            break
    if not totals:                          # an older proxy without metadata: the days add up the same
        for metrics in days.values():
            _add(totals, metrics)
    result = empty_traffic(client.address)
    succeeded, failed = totals.get('successful_requests'), totals.get('failed_requests')
    result['summary'].update({
        'requests': _requests(totals), 'tokens': _tokens(totals), 'prompt': totals.get('prompt_tokens'),
        'completion': totals.get('completion_tokens'), 'cached': totals.get('cache_read_input_tokens'),
        'cost': totals.get('spend'), 'latency_ms': _latency(totals),
        'success_rate': 100 * succeeded / (succeeded + failed)
        if succeeded is not None and failed is not None and succeeded + failed else None})
    result['models'] = ranked([_row(name, metrics) for name, metrics in models.items()])
    result['providers'] = ranked([_row(name, metrics) for name, metrics in providers.items()])
    result['daily'] = [{'day': day, 'tokens': _tokens(metrics), 'requests': _requests(metrics),
                        'cost': metrics.get('spend')} for day, metrics in sorted(days.items())]
    return result


def _key_info(client):
    body = client.get('/key/info')         # never ?key=: the key stays out of URLs and access logs
    info = body.get('info') if isinstance(body, dict) else None
    if not isinstance(info, dict):
        raise SourceError('LiteLLM: beklenmeyen /key/info yanıtı; sürümü kontrol edin.')
    return info


UNITS = {'s': 1 / 60, 'm': 1, 'h': 60, 'd': 1440, 'w': 10080, 'mo': 43200}


def minutes(duration):
    """'30d' -> 43200, '1h' -> 60; None for anything else (the format is not confirmed)."""
    match = re.fullmatch(r'\s*(\d+)\s*(mo|s|m|h|d|w)\s*', duration) if isinstance(duration, str) else None
    if not match:
        return None
    value = int(match.group(1)) * UNITS[match.group(2)]
    return int(value) if value >= 1 else None


def limits(url, token):
    """The key's own budget: a share used when it has a max_budget, else the spend alone."""
    client = Client(NAME, url, token)
    try:
        info = _key_info(client)
    except SourceError as error:
        if '(HTTP 404)' in str(error):
            return Report(notes=['LiteLLM: anahtar veritabanında yok (ana anahtar olabilir); bütçe bilgisi yok.'])
        raise
    alias = str(info.get('key_alias') or '')
    acct = Account(digest('litellm', client.address, alias, str(info.get('user_id') or '')), NAME,
                   alias or 'API key', '', f'LiteLLM · {urlsplit(client.address).netloc}', int(time.time()))
    acct.origin = 'router'
    spend, cap = number(info.get('spend')), number(info.get('max_budget'))
    if spend is not None and cap:
        # a money budget, not a subscription window: kept out of the 5-hour/weekly icon
        item = window('Budget', minutes(info.get('budget_duration')), info.get('budget_reset_at'),
                      used=min(100.0, 100.0 * spend / cap), general=False)
        if item:
            acct.windows.append(item)
        balance(acct, 'Budget', cap, 'USD')
    balance(acct, 'Spend', spend, 'USD')
    if info.get('blocked') is True or info.get('status') in ('expired', 'revoked', 'deleted'):
        acct.note = f'Anahtar kullanılamıyor ({info.get("status") or "blocked"})'
    elif not acct.windows:
        acct.note = 'Bu anahtarın bütçe sınırı yok'
    return Report(accounts=[acct])


def whoami(url, token):
    client = Client(NAME, url, token, timeout=6)
    try:
        info = _key_info(client)
    except SourceError as error:
        if '(HTTP 404)' not in str(error):
            raise
        today = date.today().isoformat()     # a master key is not in the key table: check it can read activity
        _activity(client, {'start_date': today, 'end_date': today, 'page': 1, 'page_size': 1})
        return 'admin key · no key budget'
    models = info.get('models') if isinstance(info.get('models'), list) else []
    spend, cap = number(info.get('spend')), number(info.get('max_budget'))
    parts = [str(info.get('key_alias') or 'key'), f'{len(models)} models' if models else 'all models']
    if cap:
        parts.append(f'budget {spend or 0:.2f}/{cap:g} USD')
    elif spend is not None:
        parts.append(f'spent {spend:.2f} USD')
    if not info.get('user_id'):
        parts.append('no user_id: daily activity needs a user-bound key')
    return ' · '.join(parts)


ROUTER = Router(
    kind='litellm', name=NAME, port=4000, whoami=whoami, traffic=traffic, limits=limits, verified=False,
    token_hint='A LiteLLM virtual key (sk-…) that belongs to a user, or the proxy master key for '
               'everyone’s traffic; a key without a user_id cannot read daily activity.',
    notes='Daily activity is per user (all users with an admin key), and the "all" period reads the last 365 days.',
)
