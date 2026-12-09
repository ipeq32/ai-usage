"""DeepSeek account balance, read with an API key.

CodexBar fb5adb1a, Sources/CodexBarCore/Providers/DeepSeek/DeepSeekUsageFetcher.swift:
  :8-30     {is_available, balance_infos[{currency, total_balance, granted_balance, topped_up_balance}]},
            amounts as decimal strings
  :306,:455 GET https://api.deepseek.com/user/balance, bearer
  :937-993  every amount must parse; an empty list means no balance; a funded currency is preferred
"""

import math

from . import LimitError, Provider, Report, account, balance, bearer, request_json


def _amount(value):
    if not isinstance(value, str):
        return None
    try:
        value = float(value)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def read(secret, options):
    options = options or {}
    data = request_json(PROVIDER, 'GET', 'https://api.deepseek.com/user/balance', bearer((secret or '').strip()))
    if not isinstance(data, dict) or not isinstance(data.get('balance_infos'), list):
        raise LimitError('http', 'unexpected response')
    rows = []
    for info in data['balance_infos']:
        if not isinstance(info, dict) or info.get('currency') not in ('USD', 'CNY'):
            continue
        amounts = [_amount(info.get(key)) for key in ('total_balance', 'granted_balance', 'topped_up_balance')]
        if None in amounts:
            raise LimitError('http', 'unexpected response')
        rows.append((info['currency'], *amounts))
    if data['balance_infos'] and not rows:
        raise LimitError('http', 'unexpected response')
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    funded = [item for item in rows if item[1] > 0]
    for currency, total, granted, topped_up in funded or rows:
        balance(row, 'Bakiye', total, currency)
        if funded and granted > 0:
            balance(row, 'Hediye bakiye', granted, currency)
        if funded and topped_up > 0:
            balance(row, 'Yüklenen bakiye', topped_up, currency)
    if not rows:
        row.note = 'Bakiye bildirilmedi.'
    elif data.get('is_available') is False:
        row.note = 'Bakiye API çağrıları için yetersiz.'
    return Report([row])


PROVIDER = Provider(
    id='deepseek', name='DeepSeek', kind='key', hosts=('api.deepseek.com',), read=read,
    key_hint='Create an API key at platform.deepseek.com under API keys.',
    verified=False,
    notes='Balance only, per currency (USD and/or CNY), with granted and topped-up parts; no quota windows.')
