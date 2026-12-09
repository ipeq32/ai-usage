"""Ollama cloud usage windows and credit balance, read with an API key.

CodexBar fb5adb1a, Sources/CodexBarCore/Resources/Plugins/ollama-api.ts:
  :4-9    GET https://ollama.com/api/balance, bearer
  :27-31  amounts are numbers or numeric strings
  :44-61  included.session / included.weekly: {remaining_percent (REMAINING, 0-100), resets_at ISO} -> 5 h / weekly;
          purchased.balance_usd is the credit balance
  :62-75  otherwise included.{allowance_usd, balance_usd, period.until}: a monthly allowance, used = allowance - balance
"""

import math
import re

from . import MONTH, LimitError, Provider, Report, account, balance, bearer, request_json, timestamp, window

DECIMAL = re.compile(r'^-?\d+(?:\.\d+)?$')


def _amount(value):
    if isinstance(value, str) and DECIMAL.match(value.strip()):
        value = float(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LimitError('http', 'unexpected response')
    try:
        value = float(value)
    except OverflowError:           # a JSON integer too large for a float
        value = math.inf
    if not math.isfinite(value):
        raise LimitError('http', 'unexpected response')
    return value


def _reset(value):
    if value is None:
        return None
    reset = timestamp(value) if isinstance(value, str) else None
    if reset is None:
        raise LimitError('http', 'unexpected response')
    return reset


def _legacy(row, entry, label, minutes):
    if entry is None:
        return
    if not isinstance(entry, dict):
        raise LimitError('http', 'unexpected response')
    left = _amount(entry.get('remaining_percent'))          # REMAINING share
    if not 0 <= left <= 100:
        raise LimitError('http', 'unexpected response')
    item = window(label, minutes, _reset(entry.get('resets_at')), left=left)
    if item is not None:
        row.windows.append(item)


def read(secret, options):
    options = options or {}
    data = request_json(PROVIDER, 'GET', 'https://ollama.com/api/balance', bearer((secret or '').strip()))
    if not isinstance(data, dict):
        raise LimitError('http', 'unexpected response')
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    purchased = data.get('purchased')
    if purchased is not None:
        if not isinstance(purchased, dict):
            raise LimitError('http', 'unexpected response')
        balance(row, 'Satın alınan kredi', _amount(purchased.get('balance_usd')), 'USD')
    included = data.get('included')
    if isinstance(included, dict) and (included.get('session') is not None or included.get('weekly') is not None):
        _legacy(row, included.get('session'), '5 saat', 300)
        _legacy(row, included.get('weekly'), 'Haftalık', 10080)
    elif included is not None:
        if not isinstance(included, dict):
            raise LimitError('http', 'unexpected response')
        allowance, left = _amount(included.get('allowance_usd')), _amount(included.get('balance_usd'))
        if allowance < 0:
            raise LimitError('http', 'unexpected response')
        period = included.get('period')
        if period is not None and not isinstance(period, dict):
            raise LimitError('http', 'unexpected response')
        reset = _reset((period or {}).get('until'))
        if allowance > 0:
            used = max(0.0, allowance - left)
            item = window('Aylık', MONTH, reset, used=min(100.0, 100.0 * used / allowance))
            if item is not None:
                row.windows.append(item)
        balance(row, 'Aylık dahil kredi', left, 'USD')
    if not row.windows and not row.extras.get('balances'):
        raise LimitError('http', 'unexpected response')
    return Report([row])


PROVIDER = Provider(
    id='ollama', name='Ollama', kind='key', hosts=('ollama.com',), read=read,
    key_hint='Create an API key at ollama.com/settings/keys.',
    verified=False,
    notes='5-hour and weekly cloud windows, or a monthly included allowance, plus purchased credits (USD). '
          'Ollama documents the key as access-only; the balance endpoint is from CodexBar.')
