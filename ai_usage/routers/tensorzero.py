"""TensorZero gateway (tensorzero/tensorzero): daily tokens, inferences and cost per model.

Checked against tensorzero/tensorzero @62eb8f6 (paths under crates/):
- Port 3000 (gateway/src/main.rs:L636-646).
- Auth is off unless gateway.auth.enabled; then every route but /status, /health and
  /internal/autopilot/status needs Authorization: Bearer sk-t0-<public_id>-<long_key>, and any
  failure is HTTP 401 (gateway/src/router.rs:L68-86, L110-115; tensorzero-auth/src/middleware.rs:
  L81-110, L195-215, L225-250; tensorzero-auth/src/key.rs:L60-80). With auth off the key field
  stays empty and no header is sent.
- GET /internal/models/usage (gateway/src/routes/internal.rs:L226-229;
  tensorzero-core/src/endpoints/internal/models/mod.rs:L38-53) takes time_window (snake_case:
  minute, hour, day, week, month, cumulative; tensorzero-core/src/db/mod.rs:L74-85) and
  max_periods, and returns {data: [{period_start, model_name, input_tokens, output_tokens, count,
  cost, count_with_cost}]} (endpoints/internal/models/types.rs:L20-33; db/mod.rs:L114-130).
  The periods count back from the newest period in the statistics table, not from now
  (db/clickhouse/model_inferences.rs:L124-201: period_start formatted as UTC
  "%Y-%m-%dT%H:%i:%SZ"; db/postgres/model_inferences.rs:L347-397), so rows are filtered to the
  asked days here.
- Upstream says of these routes: "for internal use. They are unstable and might change without
  notice" (gateway/src/routes/internal.rs:L1-4). A version that dropped the route answers 404.
UNVERIFIED: the day boundary on the Postgres store (date_trunc in the database session's zone,
assumed UTC). Only this one GET is called.
"""

from datetime import datetime, timezone

from . import Client, Router, SourceError, empty_traffic, ranked, row
from ._gateway import add, amount, as_date, span

NAME = 'TensorZero'
PATH = '/internal/models/usage'
MAX_PERIODS = 366


def _client(url, token, timeout=10):
    return Client(NAME, url, token, timeout=timeout)


def _usage(client, max_periods):
    try:
        body = client.get(PATH, {'time_window': 'day', 'max_periods': max_periods})
    except SourceError as error:
        status = getattr(error, 'status', None)
        if status == 401:
            raise SourceError(f'{NAME}: kimlik doğrulama açık ve anahtar reddedildi (HTTP 401); sk-t0-… biçiminde '
                              'geçerli bir anahtar girin.', status=401) from None
        if status == 404:
            raise SourceError(f'{NAME}: {PATH} bulunamadı (HTTP 404); bu iç uç nokta bu sürümde yok.',
                              status=404) from None
        raise
    data = body.get('data') if isinstance(body, dict) else None
    if not isinstance(data, list):
        raise SourceError(f'{NAME}: beklenmeyen kullanım yanıtı; sürümü kontrol edin.')
    return [item for item in data if isinstance(item, dict)]


def _day(value):
    """The UTC day of an RFC 3339 period_start."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return as_date(value)
    return (moment.astimezone(timezone.utc) if moment.tzinfo else moment).date()


def traffic(url, token, period='30d', first=None, last=None):
    """Inferences, tokens and cost per UTC day and model."""
    client = _client(url, token)
    start, end = span(period, first, last)
    today = datetime.now(timezone.utc).date()
    periods = max(1, min(MAX_PERIODS, (max(today, end) - start).days + 1))
    days, models = {}, {}
    priced = False
    for item in _usage(client, periods):
        day = _day(item.get('period_start'))
        if day is None or not start <= day <= end:
            continue
        values = {'requests': item.get('count'), 'prompt': item.get('input_tokens'),
                  'completion': item.get('output_tokens'), 'cost': item.get('cost')}
        priced = priced or amount(item.get('cost')) is not None
        for bucket in (days.setdefault(day.isoformat(), {}), models.setdefault(str(item.get('model_name') or '?'), {})):
            for key, value in values.items():
                add(bucket, key, value)
    total = {key: sum(item.get(key, 0) for item in days.values()) for key in ('requests', 'prompt', 'completion', 'cost')}
    result = empty_traffic(client.address)
    result['summary'].update({'requests': total['requests'], 'tokens': total['prompt'] + total['completion'],
                              'prompt': total['prompt'], 'completion': total['completion'], 'cached': None,
                              'cost': total['cost'] if priced else None})
    result['models'] = ranked([row(name, requests=item.get('requests', 0), prompt=item.get('prompt', 0),
                                   completion=item.get('completion', 0), cost=item.get('cost'))
                               for name, item in models.items()])
    result['daily'] = [{'day': day, 'tokens': item.get('prompt', 0) + item.get('completion', 0),
                        'requests': item.get('requests', 0), 'cost': item.get('cost')}
                       for day, item in sorted(days.items())]
    return result


def whoami(url, token):
    rows = _usage(_client(url, token, timeout=6), 30)
    names = {str(item.get('model_name')) for item in rows if item.get('model_name')}
    inferences = sum(amount(item.get('count')) or 0 for item in rows)
    return f'{len(names)} models · {int(inferences)} inferences in the last 30 days of data'


ROUTER = Router(
    kind='tensorzero', name=NAME, port=3000, whoami=whoami, traffic=traffic, limits=None, verified=False,
    token_hint='Leave empty when gateway auth is off; with auth on, a TensorZero API key (sk-t0-…).',
    notes='Reads an internal endpoint upstream calls unstable, days are UTC, and "all" reads the last 365 days.',
)
