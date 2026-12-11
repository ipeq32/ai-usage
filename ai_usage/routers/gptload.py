"""gpt-load (tbphp/gpt-load): the gateway's usage statistics, per access key or for everyone.

Checked against tbphp/gpt-load @d22c083 (paths under internal/ unless noted):
- Port 3001 (platform/config/config.go:L24). Control API under /api (control/http_routes.go:L33-43).
- Auth: Authorization: Bearer <key>, either the admin AUTH_KEY or an access key
  (control/auth.go:L74-151). An access key may call only GET /api/auth/session, /api/home,
  /api/home/statistics, /api/models, /api/usage and /api/logs (control/auth.go:L56-64, L205-222).
  A key that is neither, an empty or malformed header included, counts as a failure for the
  caller's address; five failures within 30 minutes lock the address for 30 minutes
  (control/auth.go:L114-142; control/auth_limiter.go:L9-11, L40-76). A known access key that is
  expired or used from outside its allowed networks is refused without counting
  (control/auth.go:L115-124, L169-202). Codes: 401 refused, 403 route not allowed for an access
  key, 429 locked (platform/errors/errors.go:L38-40).
- GET /api/auth/session (control/http_routes.go:L54; control/auth.go:L45-50, L285-300) returns
  {authenticated, principal_type: "admin" | "access_key"}.
- GET /api/usage (control/http_routes.go:L193; control/usage.go:L113-143) takes exactly from_ms
  and to_ms (epoch ms; any other parameter is HTTP 400, control/usage.go:L145-187). An access key
  sees only its own traffic, with the model view only (control/usage.go:L124-131, L329-338).
  Replies are {code: 0, message, data} (platform/response/response.go:L14-18, L37-44); data is
  usageResponse (control/usage.go:L28-97): summary and series[] carry request_count,
  success_count, failure_count, uncached_input_tokens, cache_read_tokens, cache_write_5m_tokens,
  cache_write_1h_tokens, cache_write_unknown_tokens, output_tokens, total_tokens (the sum of all
  token fields, control/usage.go:L523-560) and estimated_cost_nano_usd as a decimal string;
  distributions.model.{requests,tokens,cost} each hold the top 5 items {model, request_count,
  total_tokens, estimated_cost_nano_usd} plus an "other" rest (control/usage.go:L22, L52-66,
  L373-440).
- Series buckets: up to 15 days give 1-12 hour buckets, 16-30 days give one day, longer spans
  give whole multiples of a day (requestlog/usage_query_window.go:L12-34). Bucket starts are
  bucket_start_ms - bucket_start_ms % width, i.e. UTC-aligned, clipped to from_ms
  (requestlog/usage_query_window.go:L65-91). So days are read in UTC slices of at most 30 days.
Nothing but these two GETs is called. Days are UTC.
"""

from datetime import datetime, timedelta, timezone

from . import Client, Router, SourceError, empty_traffic, ranked, row
from ._gateway import add, amount, span, utc_bounds

NAME = 'gpt-load'
DAY_MS = 86_400_000
SLICE_DAYS = 30            # 16-30 days give daily buckets; shorter slices give finer ones
MAX_SLICES = 13            # 365 days at most
NANO = 1e9


def _client(url, token, timeout=10):
    if not (token or '').strip():      # an empty key is a failed attempt too: never send one
        raise SourceError(f'{NAME}: anahtar gerekiyor; boş anahtar da hatalı deneme sayılır.')
    return Client(NAME, url, token, timeout=timeout)


def _get(client, path, params=None):
    try:
        body = client.get(path, params)
    except SourceError as error:
        status = getattr(error, 'status', None)
        if status == 401:
            raise SourceError(f'{NAME}: anahtar reddedildi (HTTP 401); 30 dakikada beş hatalı deneme bu adresi '
                              '30 dakika kilitler, anahtarı düzeltmeden yeniden denemeyin.', status=401) from None
        if status == 403:
            raise SourceError(f'{NAME}: bu erişim anahtarı bu bilgiyi okuyamıyor (HTTP 403).', status=403) from None
        if status == 429:
            raise SourceError(f'{NAME}: hatalı denemeler yüzünden bu adres geçici olarak kilitli (HTTP 429); '
                              'en fazla 30 dakika sonra yeniden deneyin.', status=429) from None
        raise
    if not isinstance(body, dict) or body.get('code') != 0 or not isinstance(body.get('data'), dict):
        raise SourceError(f'{NAME}: beklenmeyen yanıt; adresi ve sürümü kontrol edin.')
    return body['data']


def _ms(moment):
    return int(moment.timestamp() * 1000)


def _usage(client, first, last):
    begin, finish = utc_bounds(first, last)
    return _get(client, '/api/usage', {'from_ms': _ms(begin), 'to_ms': _ms(finish)})


def _slices(start, end):
    out, last = [], end
    while last >= start and len(out) < MAX_SLICES:
        first = max(start, last - timedelta(days=SLICE_DAYS - 1))
        out.append((first, last))
        last = first - timedelta(days=1)
    return out


def _series(body, start, end, days):
    """Add the series buckets of one reply into UTC ``days``; False when they are not day-sized or finer."""
    width = amount(body.get('bucket_width_ms'))
    if not width or width > DAY_MS or DAY_MS % width:
        return False
    for point in body.get('series') if isinstance(body.get('series'), list) else []:
        stamp = amount(point.get('bucket_start_ms')) if isinstance(point, dict) else None
        if stamp is None:
            continue
        day = datetime.fromtimestamp(stamp / 1000, timezone.utc).date()
        if not start <= day <= end:
            continue
        bucket = days.setdefault(day.isoformat(), {})
        add(bucket, 'requests', point.get('request_count'))
        add(bucket, 'tokens', point.get('total_tokens'))
        cost = amount(point.get('estimated_cost_nano_usd'))
        if cost is not None:
            bucket['cost'] = bucket.get('cost', 0) + cost / NANO
    return True


def _models(body):
    """Models from the three top-5 views (by requests, tokens and cost), each item once."""
    distributions = body.get('distributions') if isinstance(body.get('distributions'), dict) else {}
    views = distributions.get('model') if isinstance(distributions.get('model'), dict) else {}
    found = {}
    for metric in ('requests', 'tokens', 'cost'):
        view = views.get(metric)
        items = view.get('items') if isinstance(view, dict) else None
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and isinstance(item.get('model'), str):
                found.setdefault(item['model'], item)
    return [row(name, requests=item.get('request_count'), tokens=amount(item.get('total_tokens')),
                cost=None if amount(item.get('estimated_cost_nano_usd')) is None
                else amount(item['estimated_cost_nano_usd']) / NANO) for name, item in found.items()]


def traffic(url, token, period='30d', first=None, last=None):
    """Totals and the busiest models for the whole period, and UTC days read in slices."""
    client = _client(url, token)
    start, end = span(period, first, last)
    whole = _usage(client, start, end)
    days = {}
    if not _series(whole, start, end, days):
        for first_day, last_day in _slices(start, end):
            _series(_usage(client, first_day, last_day), first_day, last_day, days)
    summary = whole.get('summary') if isinstance(whole.get('summary'), dict) else {}
    requests = amount(summary.get('request_count')) or 0
    succeeded = amount(summary.get('success_count'))
    prompt = sum(amount(summary.get(key)) or 0 for key in (
        'uncached_input_tokens', 'cache_read_tokens', 'cache_write_5m_tokens', 'cache_write_1h_tokens',
        'cache_write_unknown_tokens'))
    completion = amount(summary.get('output_tokens'))
    tokens = amount(summary.get('total_tokens'))
    cost = amount(summary.get('estimated_cost_nano_usd'))
    result = empty_traffic(client.address)
    result['estimated'] = True       # gpt-load prices requests from its own table
    result['summary'].update({
        'requests': requests, 'tokens': tokens if tokens is not None else prompt + (completion or 0),
        'prompt': prompt, 'completion': completion, 'cached': amount(summary.get('cache_read_tokens')),
        'cost': None if cost is None else cost / NANO,
        'success_rate': 100 * succeeded / requests if succeeded is not None and requests else None})
    result['models'] = ranked(_models(whole))
    result['daily'] = [{'day': day, 'tokens': item.get('tokens', 0), 'requests': item.get('requests', 0),
                        'cost': item.get('cost')} for day, item in sorted(days.items())]
    return result


def whoami(url, token):
    client = _client(url, token, timeout=6)
    session = _get(client, '/api/auth/session')
    kind = session.get('principal_type')
    if session.get('authenticated') is not True or kind not in ('admin', 'access_key'):
        raise SourceError(f'{NAME}: beklenmeyen oturum yanıtı; sürümü kontrol edin.')
    return 'admin key · all traffic' if kind == 'admin' else 'access key · its own traffic'


ROUTER = Router(
    kind='gptload', name=NAME, port=3001, whoami=whoami, traffic=traffic, limits=None, verified=False,
    token_hint='A gpt-load access key for its own traffic, or the AUTH_KEY admin key for everyone’s; '
               'five wrong keys in 30 minutes lock this address for 30 minutes.',
    notes='Days are UTC, models are the top five by requests, tokens and cost, and "all" reads the last 365 days.',
)
