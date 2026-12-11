"""Shared reader for One Hub (MartialBE/one-hub) and its fork Done Hub (deanxv/done-hub).

Both are One API forks, but neither speaks New API's /api/data/self (no such route in either
router/api-router.go) and their dashboard rows differ from One API's: the date key is ``Date``
(not ``Day``) and the window is today plus the 7 days before it. See onehub.py and donehub.py
for the sources of each.
"""

import time
from urllib.parse import urlsplit

from . import Client, SourceError, empty_traffic, number, ranked, row
from ._gateway import as_date, span
from ..model import Account, Report, digest
from ..quota import balance

QUOTA_PER_UNIT = 500_000.0


def _data(name, client, path):
    """The ``data`` of a {success, message, data} reply. A rejected access token comes back as
    HTTP 200 with success:false; it is raised as a 401 so the refused-key guard stops resending it."""
    body = client.get(path)
    if not isinstance(body, dict) or 'success' not in body:
        raise SourceError(f'{name}: beklenmeyen yanıt; adresi ve sürümü kontrol edin.')
    if body.get('success') is not True:
        message = str(body.get('message') or '')
        if client.token:
            message = message.replace(client.token, '…')
        if 'access token' in message:          # 无权进行此操作，access token 无效
            raise SourceError(f'{name}: erişim anahtarı geçersiz; Ayarlar > Hesap’taki erişim anahtarını girin.',
                              status=401)
        raise SourceError(f'{name}: istek reddedildi: {message[:160] or "nedeni bildirilmedi"}')
    return body.get('data')


def _client(name, url, token, timeout=10):
    # The server strips one "Bearer " itself, so the token is sent as it is.
    return Client(name, url, token, auth='raw', timeout=timeout)


def quota_unit(name, address):
    """Quota units per USD from the public /api/status, or the default when it is not readable."""
    try:
        data = _data(name, Client(name, address, ''), '/api/status')
    except SourceError:
        data = None
    return (number(data.get('quota_per_unit')) if isinstance(data, dict) else None) or QUOTA_PER_UNIT


def traffic(name, url, token, period='30d', first=None, last=None):
    """Per-day, per-model usage of the last 8 days; longer periods are cut to them."""
    client = _client(name, url, token)
    start, end = span(period, first, last)
    rows = _data(name, client, '/api/user/dashboard')
    if rows is not None and not isinstance(rows, list):
        raise SourceError(f'{name}: beklenmeyen pano yanıtı; sürümü kontrol edin.')
    unit = quota_unit(name, client.address)
    days, models = {}, {}
    for item in rows or []:
        day = as_date(item.get('Date')) if isinstance(item, dict) else None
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
    result['models'] = ranked([row(model, requests=item['requests'], prompt=item['prompt'],
                                   completion=item['completion'], cost=item['quota'] / unit)
                               for model, item in models.items()])
    result['daily'] = [{'day': day, 'tokens': item['prompt'] + item['completion'], 'requests': item['requests'],
                        'cost': item['quota'] / unit} for day, item in sorted(days.items())]
    return result


def _self(name, client):
    user = _data(name, client, '/api/user/self')
    if not isinstance(user, dict):
        raise SourceError(f'{name}: beklenmeyen kullanıcı yanıtı; sürümü kontrol edin.')
    return user        # it carries access_token too: only the fields read below ever leave here


def limits(name, kind, url, token):
    """The user's balance and what they have used, in USD at the server's quota rate."""
    client = _client(name, url, token)
    user = _self(name, client)
    unit = quota_unit(name, client.address)
    label = str(user.get('display_name') or user.get('username') or user.get('id') or 'user')
    acct = Account(digest(kind, client.address, str(user.get('id') or label)), name, label,
                   str(user.get('group') or ''), f'{name} · {urlsplit(client.address).netloc}', int(time.time()))
    acct.origin = 'router'
    for caption, key in (('Balance', 'quota'), ('Used', 'used_quota')):
        value = number(user.get(key))
        balance(acct, caption, None if value is None else value / unit, 'USD')
    if number(user.get('request_count')) is not None:
        acct.extras['requests'] = user['request_count']
    if not acct.extras.get('balances'):
        acct.note = 'Bakiye bilgisi yok'
    return Report(accounts=[acct])


def whoami(name, url, token):
    client = _client(name, url, token, timeout=6)
    user = _self(name, client)
    left = number(user.get('quota'))
    parts = [str(user.get('username') or 'user')]
    if left is not None:
        parts.append(f'balance {left / quota_unit(name, client.address):.2f} USD')
    return ' · '.join(parts)
