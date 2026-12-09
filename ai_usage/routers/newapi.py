"""New API (QuantumNous/new-api): the signed-in user's own usage and balance.

Checked against QuantumNous/new-api @6e40d9a:
- Port 3000 (common/init.go:L19). Auth: Authorization: Bearer <token> (middleware/auth.go:L206,
  L345-357). A personal access token (prefix nap_, model/user_access_token.go:L17) needs scope
  usage:read for /api/data/self and /api/log/self/stat, and profile:read for /api/user/self
  (middleware/access_token_routes.go:L66, L244, L254). Bad keys are HTTP 401
  (middleware/auth.go:L385-407).
- GET /api/data/self?start_timestamp&end_timestamp (unix seconds; router/api-router.go:L365;
  controller/usedata.go:L63-84) returns hourly buckets [{model_name, created_at, count,
  token_used, quota, cache_read_tokens}] (model/usedata.go:L13-28, L84-101, L162-171). They are
  written when DataExportEnabled, on by default (common/constants.go:L28).
- GET /api/log/self/stat (router/api-router.go:L335; controller/log.go:L230-262) returns
  {quota, rpm, tpm}: consumption over the range from the request log (model/log.go:L693-752).
  It is a separate table that can be cleaned up on its own, so it only supplies the cost when
  there are no buckets.
- GET /api/user/self (router/api-router.go:L100; controller/user.go:L467-525) returns quota
  (balance left), used_quota and request_count.
- Non-admin ranges are capped at max_range_days, 365 by default (controller/log.go:L42-55;
  setting/operation_setting/log_setting.go:L24).
- Handler errors are HTTP 200 with success:false (common/gin.go:L288-332).
- USD = quota / QuotaPerUnit, 500000 by default and changeable by the admin
  (common/constants.go:L22; model/option.go:L702-703); the public GET /api/status reports it as
  quota_per_unit (router/api-router.go:L28; controller/misc.go:L75), read without the key.
Never called: /api/channel/update_balance (it queries upstream and writes the database).
"""

import time
from datetime import date, datetime, time as clock, timedelta
from urllib.parse import urlsplit

from . import PERIOD_DAYS, Client, Router, SourceError, empty_traffic, number, ranked, row
from ..model import Account, Report, digest, timestamp
from ..quota import balance

NAME = 'New API'
QUOTA_PER_UNIT = 500_000.0
MAX_DAYS = 365             # the server's default max_range_days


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


def _data(client, path, params=None):
    """The ``data`` of a {success, message, data} reply; success:false becomes a SourceError."""
    body = client.get(path, params)
    if not isinstance(body, dict) or 'success' not in body:
        raise SourceError(f'{NAME}: beklenmeyen yanıt; adresi ve sürümü kontrol edin.')
    if body.get('success') is not True:
        message = str(body.get('message') or '')
        if client.token:
            message = message.replace(client.token, '…')
        raise SourceError(f'{NAME}: istek reddedildi: {message[:160] or "nedeni bildirilmedi"}')
    return body.get('data')


def quota_unit(address):
    """Quota units per USD: the server's own setting, or the default when it is not readable."""
    try:
        data = _data(Client(NAME, address, ''), '/api/status')
    except SourceError:
        data = None
    return (number(data.get('quota_per_unit')) if isinstance(data, dict) else None) or QUOTA_PER_UNIT


def _range(start, end):
    """Local midnight of ``start`` to the last second of ``end``, as unix seconds."""
    return (int(datetime.combine(start, clock.min).timestamp()),
            int(datetime.combine(end, clock.max).timestamp()))


def traffic(url, token, period='30d', first=None, last=None):
    """The user's hourly usage buckets, summed into local days and models."""
    client = Client(NAME, url, token)
    start, end = span(period, first, last)
    begin, finish = _range(start, end)
    buckets = _data(client, '/api/data/self', {'start_timestamp': begin, 'end_timestamp': finish})
    unit = quota_unit(client.address)
    days, models = {}, {}
    cached_known = False
    for item in buckets if isinstance(buckets, list) else []:
        stamp = timestamp(item.get('created_at')) if isinstance(item, dict) else None
        if stamp is None:
            continue
        day = datetime.fromtimestamp(stamp).date()
        if not start <= day <= end:
            continue
        cached_known = cached_known or number(item.get('cache_read_tokens')) is not None
        values = {'requests': number(item.get('count')) or 0, 'tokens': number(item.get('token_used')) or 0,
                  'cached': number(item.get('cache_read_tokens')) or 0, 'quota': number(item.get('quota')) or 0}
        for bucket in (days.setdefault(day.isoformat(), {}), models.setdefault(str(item.get('model_name') or '?'), {})):
            for key, value in values.items():
                bucket[key] = bucket.get(key, 0) + value
    total = {key: sum(day.get(key, 0) for day in days.values()) for key in ('requests', 'tokens', 'cached', 'quota')}
    cost = total['quota'] / unit
    if not days:   # buckets switched off (DataExportEnabled): the request log still has the spend
        try:
            stat = _data(client, '/api/log/self/stat', {'type': 2, 'start_timestamp': begin, 'end_timestamp': finish})
            if isinstance(stat, dict) and number(stat.get('quota')) is not None:
                cost = stat['quota'] / unit
        except SourceError:
            pass
    result = empty_traffic(client.address)
    result['summary'].update({'requests': total['requests'], 'tokens': total['tokens'], 'prompt': None,
                              'completion': None, 'cached': total['cached'] if cached_known else None, 'cost': cost})
    result['models'] = ranked([row(name, requests=item['requests'], cached=item['cached'], cost=item['quota'] / unit,
                                   tokens=item['tokens']) for name, item in models.items()])
    result['daily'] = [{'day': day, 'tokens': item['tokens'], 'requests': item['requests'], 'cost': item['quota'] / unit}
                       for day, item in sorted(days.items())]
    return result


def _self(client):
    try:
        data = _data(client, '/api/user/self')
    except SourceError as error:
        if '(HTTP 403)' in str(error):
            raise SourceError(f'{NAME}: bakiye için profile:read yetkili bir erişim anahtarı gerekiyor (HTTP 403).') from None
        raise
    if not isinstance(data, dict):
        raise SourceError(f'{NAME}: beklenmeyen kullanıcı yanıtı; sürümü kontrol edin.')
    return data


def limits(url, token):
    """The user's balance and what they have used, in USD at the server's quota rate."""
    client = Client(NAME, url, token)
    user = _self(client)
    unit = quota_unit(client.address)
    name = str(user.get('display_name') or user.get('username') or user.get('id') or 'user')
    acct = Account(digest('newapi', client.address, str(user.get('id') or name)), NAME, name,
                   str(user.get('group') or ''), f'New API · {urlsplit(client.address).netloc}', int(time.time()))
    acct.origin = 'router'
    for label, key in (('Balance', 'quota'), ('Used', 'used_quota')):
        value = number(user.get(key))
        balance(acct, label, None if value is None else value / unit, 'USD')
    if number(user.get('request_count')) is not None:
        acct.extras['requests'] = user['request_count']
    if not acct.extras.get('balances'):
        acct.note = 'Bakiye bilgisi yok'
    return Report(accounts=[acct])


def whoami(url, token):
    client = Client(NAME, url, token, timeout=6)
    try:
        user = _self(client)
    except SourceError as error:
        if 'profile:read' not in str(error):
            raise
        begin, finish = _range(date.today(), date.today())
        _data(client, '/api/log/self/stat', {'type': 2, 'start_timestamp': begin, 'end_timestamp': finish})
        return 'usage:read works · the balance needs profile:read'
    left = number(user.get('quota'))
    parts = [str(user.get('username') or 'user')]
    if left is not None:
        parts.append(f'balance {left / quota_unit(client.address):.2f} USD')
    return ' · '.join(parts)


ROUTER = Router(
    kind='newapi', name=NAME, port=3000, whoami=whoami, traffic=traffic, limits=limits, verified=False,
    token_hint='A personal access token (nap_…) from your New API security settings with scope usage:read '
               '(and profile:read for the balance); not an sk- relay key.',
    notes='Costs are quota divided by the server’s quota_per_unit (500000 per USD unless the admin changed it), '
          'days are local, and "all" reads the last 365 days.',
)
