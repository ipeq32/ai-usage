"""Bifrost (maximhq/bifrost): the gateway's own request log, admin only.

Checked against maximhq/bifrost @bfc0287 (paths under transports/bifrost-http/ unless noted):
- Port 8080 (server/server.go:L68). The /api surface takes no virtual keys. With dashboard auth
  on, Authorization: Basic <user:password> is checked against the admin account
  (handlers/middlewares.go:L2713-2754). Basic leaves the local-admin flag unset, but the
  /api/logs handlers never read it and the open-source store applies no row scope
  (framework/warp/scope.go:L111-125 is Warp's, not the logs'). With auth off, the open-source
  build locks /api until the X-Bifrost-Setup-Token header carries the configured setup token,
  and stops accepting that token once auth is on (handlers/middlewares.go:L2424-2426,
  L2505-2575). Enterprise RBAC is not covered.
- Time filters: start_time/end_time parsed as RFC3339; an unparsable value is silently dropped,
  which means all time (handlers/logging.go:L1813-1822). Times are sent in UTC with "Z".
- GET /api/logs/stats (handlers/logging.go:L563, L1409-1590) returns total_requests,
  user_facing_total_requests (fallback chains counted once), success_rate (0-100),
  average_latency (ms), prompt_tokens, completion_tokens, total_tokens, total_cost
  (framework/logstore/tables.go:L329-342; framework/logstore/rdb.go:L2267, L2336).
- GET /api/logs/histogram/cost honours bucket_size (seconds; logging.go:L1903-1927, L1652-1677)
  and returns buckets[{timestamp, total_cost, by_model}] (tables.go:L2766-2777).
- GET /api/logs/histogram/tokens and /histogram/models ignore bucket_size and pick the bucket
  from the range: daily for 7-31 days, finer below, 3-day/weekly/monthly above
  (logging.go:L1885-1950; framework/logstore/bucketsize.go:L14-37). So they are read in slices of
  at most 30 days, and buckets of a day or less are summed into UTC days; buckets start on UTC
  multiples of their size (framework/logstore/rdb.go:L152-170). Shapes: buckets[{timestamp,
  prompt_tokens, completion_tokens, total_tokens, cached_read_tokens}] and buckets[{timestamp,
  by_model{model: {total, success, error}}}] with group_by=model so one model served by two
  providers is not overwritten (tables.go:L2751-2799; rdb.go:L2992-3004; logging.go:L2192-2204).
- Per-model tokens and providers are in none of those; GET /api/logs/rankings (logging.go:L2207-2224)
  has them: rankings[{model, provider, total_requests, total_tokens, total_cost, avg_latency}]
  (tables.go:L3069-3114), at most 100 rows by default (framework/logstore/rdb.go:L48).
- No limits: /api/governance/users/me/limits is registered only with an Enterprise per-user
  reader and answers 404 for a request that acts for no user, as admin auth does
  (handlers/userlimits.go:L15-55).
"""

from datetime import date, datetime, timedelta, timezone

from . import PERIOD_DAYS, Client, Router, SourceError, empty_traffic, number, ranked, row
from ..model import timestamp

NAME = 'Bifrost'
DAY = 86400
SLICE_DAYS = 30            # 7-31 days gives daily buckets; shorter slices give finer ones
MAX_SLICES = 13            # 365 days at most: a big log must not stall a refresh
MAX_DAYS = 365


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


def auth_for(token):
    """'user:password' is the dashboard login (Basic); anything else is the setup token."""
    return 'basic' if ':' in (token or '') else 'header:X-Bifrost-Setup-Token'


def _client(url, token, timeout=10):
    return Client(NAME, url, token, auth=auth_for(token), timeout=timeout)


def _window(start, end):
    return {'start_time': f'{start.isoformat()}T00:00:00Z', 'end_time': f'{end.isoformat()}T23:59:59Z'}


def _get(client, path, params):
    try:
        body = client.get(path, params)
    except SourceError as error:
        if '(HTTP 403)' in str(error):
            raise SourceError(f'{NAME}: erişim reddedildi (HTTP 403): kurulum anahtarı (X-Bifrost-Setup-Token) '
                              'yanlış ya da tanımlı değil; panel girişi açıksa kullanıcı:şifre girin.') from None
        raise
    if not isinstance(body, dict):
        raise SourceError(f'{NAME}: beklenmeyen yanıt; sürümü kontrol edin.')
    return body


def _days(body, start, end):
    """(UTC day, bucket) pairs from a histogram whose buckets are a day or shorter."""
    size = number(body.get('bucket_size_seconds'))
    if not size or size > DAY or DAY % size:
        return []
    out = []
    for bucket in body.get('buckets') if isinstance(body.get('buckets'), list) else []:
        stamp = timestamp(bucket.get('timestamp')) if isinstance(bucket, dict) else None
        day = datetime.fromtimestamp(stamp, timezone.utc).date() if stamp else None
        if day and start <= day <= end:
            out.append((day.isoformat(), bucket))
    return out


def _slices(start, end):
    out, last = [], end
    while last >= start and len(out) < MAX_SLICES:
        first = max(start, last - timedelta(days=SLICE_DAYS - 1))
        out.append((first, last))
        last = first - timedelta(days=1)
    return out


def _mapping(value):
    return [(str(key), item) for key, item in value.items()] if isinstance(value, dict) else []


def _add(target, key, value):
    value = number(value)
    if value is not None:
        target[key] = target.get(key, 0) + value


def traffic(url, token, period='30d', first=None, last=None):
    """Bifrost's request log for the period: totals, UTC days and models."""
    client = _client(url, token)
    start, end = span(period, first, last)
    window = _window(start, end)
    stats = _get(client, '/api/logs/stats', window)
    days, model_requests, model_cost = {}, {}, {}
    cost = _get(client, '/api/logs/histogram/cost', {**window, 'bucket_size': DAY})
    for day, bucket in _days(cost, start, end):
        _add(days.setdefault(day, {}), 'cost', bucket.get('total_cost'))
        for model, value in _mapping(bucket.get('by_model')):
            _add(model_cost, model, value)
    cached = None
    for first_day, last_day in _slices(start, end):
        part = _window(first_day, last_day)
        for day, bucket in _days(_get(client, '/api/logs/histogram/tokens', part), first_day, last_day):
            total = number(bucket.get('total_tokens'))
            if total is None:
                total = (number(bucket.get('prompt_tokens')) or 0) + (number(bucket.get('completion_tokens')) or 0)
            _add(days.setdefault(day, {}), 'tokens', total)
            if number(bucket.get('cached_read_tokens')) is not None:
                cached = (cached or 0) + bucket['cached_read_tokens']
        models = _get(client, '/api/logs/histogram/models', {**part, 'group_by': 'model'})
        for day, bucket in _days(models, first_day, last_day):
            for model, usage in _mapping(bucket.get('by_model')):
                requests = number(usage.get('total')) if isinstance(usage, dict) else None
                _add(days.setdefault(day, {}), 'requests', requests)
                _add(model_requests, model, requests)
    try:
        rankings = _get(client, '/api/logs/rankings', window).get('rankings')
    except SourceError:
        rankings = None                         # an older Bifrost: models come from the histograms
    result = empty_traffic(client.address)
    total, rooted = number(stats.get('total_requests')) or 0, number(stats.get('user_facing_total_requests'))
    tokens = number(stats.get('total_tokens'))
    if tokens is None:
        tokens = (number(stats.get('prompt_tokens')) or 0) + (number(stats.get('completion_tokens')) or 0)
    result['summary'].update({
        'requests': total, 'tokens': tokens, 'prompt': number(stats.get('prompt_tokens')),
        'completion': number(stats.get('completion_tokens')), 'cached': cached, 'cost': number(stats.get('total_cost')),
        'success_rate': number(stats.get('success_rate')) if total else None,
        'latency_ms': number(stats.get('average_latency')) or None,
        # attempts beyond the first of each chain are fallbacks
        'fallbacks': total - rooted if rooted and rooted <= total else 0})
    if isinstance(rankings, list):
        rows = [row(entry.get('model'), entry.get('provider'), entry.get('total_requests'), cost=entry.get('total_cost'),
                    tokens=entry.get('total_tokens'), latency_ms=entry.get('avg_latency') or None)
                for entry in rankings if isinstance(entry, dict)]
        result['models'] = ranked(rows)
        providers = {}
        for item in rows:
            sums = providers.setdefault(item['provider'] or '?', {'requests': 0, 'tokens': 0, 'cost': None})
            sums['requests'] += item['requests']
            sums['tokens'] += item['tokens']
            if item['cost'] is not None:
                sums['cost'] = (sums['cost'] or 0) + item['cost']
        result['providers'] = ranked([row(name, name, **sums) for name, sums in providers.items()])
    else:   # request counts are keyed by canonical model, costs by wire model: cost only where they agree
        result['models'] = sorted([row(name, requests=count, cost=model_cost.get(name))
                                   for name, count in model_requests.items()], key=lambda item: item['requests'],
                                  reverse=True)
    result['daily'] = [{'day': day, 'tokens': item.get('tokens', 0), 'requests': item.get('requests', 0),
                        'cost': item.get('cost')} for day, item in sorted(days.items())]
    return result


def whoami(url, token):
    client = _client(url, token, timeout=6)
    today = date.today()
    stats = _get(client, '/api/logs/stats', _window(today - timedelta(days=29), today))
    requests = number(stats.get('total_requests'))
    if requests is None:
        raise SourceError(f'{NAME}: beklenmeyen istatistik yanıtı; sürümü kontrol edin.')
    return f'{int(requests)} requests in 30 days' + (' · setup token' if auth_for(token).startswith('header') else '')


ROUTER = Router(
    kind='bifrost', name=NAME, port=8080, whoami=whoami, traffic=traffic, limits=None, admin=True, verified=False,
    token_hint='The dashboard admin login as user:password, or, while dashboard auth is off, the setup token '
               '(setup_token or BIFROST_SETUP_TOKEN); a value with ":" is sent as the login.',
    notes='Days are UTC, per-model tokens need /api/logs/rankings (models fall back to request counts without it), '
          'and "all" reads the last 365 days.',
)
