"""uni-api (yym68686/uni-api, the Rust rewrite): token totals per model, admin key only.

Checked against yym68686/uni-api @aed16d9 (paths under src/):
- Port 8000 (app.rs:L8). The statistics database is on unless DISABLE_DATABASE=true
  (app.rs:L9); a disabled one answers {"usage": [], "query_details": {}}
  (storage/database.rs:L210-219).
- Auth: x-api-key, or Authorization "<scheme> <key>" (routing/access.rs:L551-566). Before the
  handler runs, GET /v1/token_usage passes a catalog check that admits only the first key in the
  config or a key whose role is admin (api/platform.rs:L92-121; routing/access.rs:L307-315;
  routing/catalog.rs:L22-29). An unknown key and a non-admin key both get HTTP 403, so this
  reader treats any 403 as a refused key (raised as 401) and does not resend it.
- GET /v1/token_usage (api/platform.rs:L248, L837-857): start_datetime/end_datetime accept unix
  seconds (api/platform.rs:L921-948); the end is exclusive. With an admin key and no
  api_key_param it covers every key. The reply is {usage: [{api_key_prefix, model,
  total_prompt_tokens, total_completion_tokens, total_tokens, request_count}], query_details}
  grouped by key and model over the whole range, with no day split and no cost
  (storage/database.rs:L540-576, L682-720). api_key_prefix is a masked key and is never shown.
Never called: /v1/channel-balances (it queries upstream providers, api/platform.rs:L369-400) and
/v1/generate-api-key. Only GET /v1/token_usage is used.
"""

from datetime import datetime, time as clock, timedelta

from . import Client, Router, SourceError, empty_traffic, ranked, row
from ._gateway import add, span

NAME = 'uni-api'


def _client(url, token, timeout=10):
    return Client(NAME, url, token, timeout=timeout)


def _usage(client, params):
    try:
        body = client.get('/v1/token_usage', params)
    except SourceError as error:
        status = getattr(error, 'status', None)
        if status in (401, 403):
            raise SourceError(f'{NAME}: anahtar reddedildi (HTTP {status}); kullanım için yapılandırmadaki ilk anahtar '
                              'ya da admin rollü bir anahtar gerekiyor.', status=401) from None
        if status == 503:
            raise SourceError(f'{NAME}: sunucu hazır değil ya da istatistik veritabanı okunamadı (HTTP 503).',
                              status=503) from None
        raise
    usage = body.get('usage') if isinstance(body, dict) else None
    if not isinstance(usage, list):
        raise SourceError(f'{NAME}: beklenmeyen token_usage yanıtı; sürümü kontrol edin.')
    return [item for item in usage if isinstance(item, dict)]


def traffic(url, token, period='30d', first=None, last=None):
    """Requests and tokens per model over the period, summed across keys; no days, no cost."""
    client = _client(url, token)
    start, end = span(period, first, last)
    begin = int(datetime.combine(start, clock.min).timestamp())
    finish = int(datetime.combine(end + timedelta(days=1), clock.min).timestamp())
    models = {}
    for item in _usage(client, {'start_datetime': begin, 'end_datetime': finish}):
        bucket = models.setdefault(str(item.get('model') or '?'), {})
        add(bucket, 'requests', item.get('request_count'))
        add(bucket, 'prompt', item.get('total_prompt_tokens'))
        add(bucket, 'completion', item.get('total_completion_tokens'))
        add(bucket, 'tokens', item.get('total_tokens'))
    result = empty_traffic(client.address)
    rows = [row(name, requests=item.get('requests', 0), prompt=item.get('prompt', 0),
                completion=item.get('completion', 0), tokens=item.get('tokens')) for name, item in models.items()]
    result['models'] = ranked(rows)
    result['summary'].update({'requests': sum(item['requests'] for item in rows),
                              'tokens': sum(item['tokens'] for item in rows),
                              'prompt': sum(item['prompt'] for item in rows),
                              'completion': sum(item['completion'] for item in rows), 'cached': None, 'cost': None})
    return result


def whoami(url, token):
    rows = _usage(_client(url, token, timeout=6), {'last_n_days': 1})
    requests = sum(item.get('request_count') or 0 for item in rows
                   if isinstance(item.get('request_count'), int) and not isinstance(item.get('request_count'), bool))
    return f'admin key · {requests} requests in 24 hours'


ROUTER = Router(
    kind='uniapi', name=NAME, port=8000, whoami=whoami, traffic=traffic, limits=None, admin=True, verified=False,
    token_hint='The first API key in your uni-api config, or a key with role admin; other keys cannot read usage.',
    notes='Shows requests and tokens per model for the whole period, without days or costs, since uni-api reports no more.',
)
