"""One API (songquanpeng/one-api): the signed-in user's last seven days and balance.

Checked against songquanpeng/one-api @8df4a26:
- Port 3000 (common/init.go:L14). Auth: the user's access token in Authorization, as is; a
  leading "Bearer " would be stripped (middleware/auth.go:L15-47; model/user.go:L337-347).
  A wrong token is HTTP 200 with success:false (middleware/auth.go:L39-45), and so are most
  handler errors (controller/user.go:L269-275).
- GET /api/user/dashboard (router/api.go:L43; controller/user.go:L262-283) covers a fixed
  window, today and the six days before it, per day and model. The rows have no JSON tags, so
  the keys are Go field names: Day, ModelName, RequestCount, Quota, PromptTokens,
  CompletionTokens (model/log.go:L216-249). No rows is JSON null.
- GET /api/user/self (router/api.go:L44; controller/user.go:L349-365) returns quota (balance
  left), used_quota and request_count; the access token is left out (model/user.go:L89-101).
- USD = quota / QuotaPerUnit, 500000 by default (common/config/config.go:L21); the public
  GET /api/status reports it as quota_per_unit (router/api.go:L17; controller/misc.go:L39),
  read without the key.
Never called: GET /api/user/token (it issues a new access token, router/api.go:L47) and
/api/channel/update_balance (it queries upstream and writes the database).
"""

import time
from datetime import date, timedelta
from urllib.parse import urlsplit

from . import PERIOD_DAYS, Client, Router, SourceError, empty_traffic, number, ranked, row
from ..model import Account, Report, digest
from ..quota import balance

NAME = 'One API'
QUOTA_PER_UNIT = 500_000.0


def span(period, first, last, limit=365):
    """Inclusive (start, end) dates: ``first``..``last`` when valid, else the period's length."""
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


def _data(client, path):
    """The ``data`` of a {success, message, data} reply; success:false becomes a SourceError."""
    body = client.get(path)
    if not isinstance(body, dict) or 'success' not in body:
        raise SourceError(f'{NAME}: beklenmeyen yanıt; adresi ve sürümü kontrol edin.')
    if body.get('success') is not True:
        message = str(body.get('message') or '')
        if client.token:
            message = message.replace(client.token, '…')
        if 'access token' in message:          # 无权进行此操作，access token 无效 / 未提供 access token
            raise SourceError(f'{NAME}: erişim anahtarı geçersiz ya da eksik; Ayarlar > Hesap’taki '
                              'erişim anahtarını girin.')
        raise SourceError(f'{NAME}: istek reddedildi: {message[:160] or "nedeni bildirilmedi"}')
    return body.get('data')


def quota_unit(address):
    """Quota units per USD: the server's own setting, or the default when it is not readable."""
    try:
        data = _data(Client(NAME, address, ''), '/api/status')
    except SourceError:
        data = None
    return (number(data.get('quota_per_unit')) if isinstance(data, dict) else None) or QUOTA_PER_UNIT


def traffic(url, token, period='30d', first=None, last=None):
    """Per-day, per-model usage; One API only reports the last seven days, so longer periods are cut."""
    client = Client(NAME, url, token, auth='raw')
    start, end = span(period, first, last)
    rows = _data(client, '/api/user/dashboard')
    if rows is not None and not isinstance(rows, list):
        raise SourceError(f'{NAME}: beklenmeyen pano yanıtı; sürümü kontrol edin.')
    unit = quota_unit(client.address)
    days, models = {}, {}
    for item in rows or []:
        day = _date(item.get('Day')) if isinstance(item, dict) else None
        if day is None or not start <= day <= end:
            continue
        values = {'requests': number(item.get('RequestCount')) or 0, 'prompt': number(item.get('PromptTokens')) or 0,
                  'completion': number(item.get('CompletionTokens')) or 0, 'quota': number(item.get('Quota')) or 0}
        for bucket in (days.setdefault(day.isoformat(), {}), models.setdefault(str(item.get('ModelName') or '?'), {})):
            for key, value in values.items():
                bucket[key] = bucket.get(key, 0) + value
    total = {key: sum(day[key] for day in days.values()) for key in ('requests', 'prompt', 'completion', 'quota')}
    result = empty_traffic(client.address)
    result['summary'].update({'requests': total['requests'], 'tokens': total['prompt'] + total['completion'],
                              'prompt': total['prompt'], 'completion': total['completion'], 'cached': None,
                              'cost': total['quota'] / unit})
    result['models'] = ranked([row(name, requests=item['requests'], prompt=item['prompt'],
                                   completion=item['completion'], cost=item['quota'] / unit)
                               for name, item in models.items()])
    result['daily'] = [{'day': day, 'tokens': item['prompt'] + item['completion'], 'requests': item['requests'],
                        'cost': item['quota'] / unit} for day, item in sorted(days.items())]
    return result


def _self(client):
    user = _data(client, '/api/user/self')
    if not isinstance(user, dict):
        raise SourceError(f'{NAME}: beklenmeyen kullanıcı yanıtı; sürümü kontrol edin.')
    return user


def limits(url, token):
    """The user's balance and what they have used, in USD at the server's quota rate."""
    client = Client(NAME, url, token, auth='raw')
    user = _self(client)
    unit = quota_unit(client.address)
    name = str(user.get('display_name') or user.get('username') or user.get('id') or 'user')
    acct = Account(digest('oneapi', client.address, str(user.get('id') or name)), NAME, name,
                   str(user.get('group') or ''), f'One API · {urlsplit(client.address).netloc}', int(time.time()))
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
    client = Client(NAME, url, token, auth='raw', timeout=6)
    user = _self(client)
    left = number(user.get('quota'))
    parts = [str(user.get('username') or 'user')]
    if left is not None:
        parts.append(f'balance {left / quota_unit(client.address):.2f} USD')
    return ' · '.join(parts)


ROUTER = Router(
    kind='oneapi', name=NAME, port=3000, whoami=whoami, traffic=traffic, limits=limits, verified=False,
    token_hint='The system access token from your One API personal settings (Generate access token), '
               'not an sk- relay key.',
    notes='One API reports only the last 7 days per model, so longer periods show those 7 days, '
          'and costs use the server’s quota_per_unit (500000 per USD by default).',
)
