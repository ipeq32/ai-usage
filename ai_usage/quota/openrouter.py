"""OpenRouter key budget, spend and credit balance, read with an API key.

CodexBar fb5adb1a, Sources/CodexBarCore/Resources/Plugins/openrouter.js:
  :33,:86-114  GET https://openrouter.ai/api/v1/key with the key (bearer, :5): data.{limit, limit_remaining,
               usage, usage_daily, usage_weekly, usage_monthly} finite numbers or null, limit_reset a string
  :58-85       GET /api/v1/credits: data.{total_credits, total_usage}, balance = total_credits - total_usage (USD)
  :287-326     used = limit - clamp(limit_remaining) first, else usage_<limit_reset>, else usage
docs/research/routers.md section 8: /credits needs a management key, so 401/403 there only means "not available".
The key's spending cap has no reset timestamp; it never drives the icon (as in the old providers.read_api).
"""

import math

from . import MONTH, LimitError, Provider, Report, account, balance, bearer, request_json, window

BASE = 'https://openrouter.ai/api/v1'
PERIODS = {'daily': (1440, 'Günlük'), 'weekly': (10080, 'Haftalık'), 'monthly': (MONTH, 'Aylık')}


def _finite(value):
    """A finite number, None for null; anything else is a broken response."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LimitError('http', 'unexpected response')
    try:
        value = float(value)
    except OverflowError:           # a JSON integer too large for a float
        value = math.inf
    if not math.isfinite(value):
        raise LimitError('http', 'unexpected response')
    return value


def read(secret, options):
    options = options or {}
    headers = bearer((secret or '').strip())
    payload = request_json(PROVIDER, 'GET', f'{BASE}/key', headers)
    info = payload.get('data') if isinstance(payload, dict) else None
    if not isinstance(info, dict):
        raise LimitError('http', 'unexpected response')
    values = {key: _finite(info.get(key)) for key in
              ('limit', 'limit_remaining', 'usage', 'usage_daily', 'usage_weekly', 'usage_monthly')}
    reset = info.get('limit_reset')
    if reset is not None and not isinstance(reset, str):
        raise LimitError('http', 'unexpected response')
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))

    cap = values['limit']
    if cap and cap > 0:
        left = values['limit_remaining']
        period = PERIODS.get((reset or '').strip())
        if left is not None:
            used = cap - min(cap, max(0.0, left))
        elif period and values[f'usage_{reset.strip()}'] is not None:
            used = values[f'usage_{reset.strip()}']
        else:
            used = values['usage']
        if used is not None and used >= 0:
            minutes, name = period or (None, '')
            label = 'Anahtar limiti' + (f' ({name.lower()})' if name else '')
            item = window(label, minutes, None, used=min(100.0, 100.0 * used / cap), general=False)
            if item is not None:
                item.kind, item.scope = 'scoped', 'API anahtarı'   # a spending cap, not a plan window
                row.windows.append(item)
            balance(row, 'Anahtar limitinden kalan', max(0.0, cap - used), 'USD')
    else:
        row.note = 'Anahtarda harcama limiti yok.'
    spend = [{'label': label, 'amount': round(values[key], 4), 'unit': 'USD'} for key, label in
             (('usage_daily', 'Bugün'), ('usage_weekly', 'Bu hafta'), ('usage_monthly', 'Bu ay'), ('usage', 'Toplam'))
             if values[key] is not None and values[key] >= 0]
    if spend:
        row.extras['spend'] = spend

    try:
        credits = request_json(PROVIDER, 'GET', f'{BASE}/credits', headers)
    except LimitError as error:
        if error.code != 'bad_credentials':     # 401/403: needs a management key, not an error
            row.note = (row.note + ' ' if row.note else '') + 'Kredi bakiyesi okunamadı.'
        credits = None
    data = credits.get('data') if isinstance(credits, dict) else None
    if isinstance(data, dict):
        try:
            total, used = _finite(data.get('total_credits')), _finite(data.get('total_usage'))
        except LimitError:
            total = used = None
        if total is not None and used is not None:
            balance(row, 'Kredi bakiyesi', max(0.0, total - used), 'USD')
    return Report([row])


PROVIDER = Provider(
    id='openrouter', name='OpenRouter', kind='key', hosts=('openrouter.ai',), read=read,
    key_hint='Create an API key at openrouter.ai/settings/keys; a management key also shows the credit balance.',
    verified=False,
    notes='Key spending cap (no reset time, never drives the icon) and daily/weekly/monthly spend. The credit '
          'balance needs a management key; with a regular key it is skipped.')
