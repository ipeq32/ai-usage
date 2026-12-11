"""NanoGPT account balance and subscription token quotas, read with an API key.

Vendor docs (read 2026-12-11):
  https://docs.nano-gpt.com/api-reference/endpoint/check-balance
    POST /check-balance on https://api.nano-gpt.com/api, header "x-api-key: <key>", no body; a read-only query
    ("Check the account balance"). BalanceResponse {usd_balance: string "Account balance in USD" (e.g.
    "129.46956147"), nano_balance: string "Account balance in Nano", nanoDepositAddress: string (not read)}.
  https://docs.nano-gpt.com/api-reference/endpoint/subscription-usage
    GET https://api.nano-gpt.com/api/subscription/v1/usage, "Authorization: Bearer <api_key>" (inference key).
    Required: active (bool), state (active / grace / inactive), limits {dailyInputTokens, weeklyInputTokens,
    dailyImages: number or null}, and dailyInputTokens / weeklyInputTokens / dailyImages: null (not configured) or
    {used, remaining, percentUsed, resetAt (all number or null), degraded (bool)}. "percentUsed is a fraction and
    may exceed 1"; resetAt is UNIX epoch milliseconds; null counters with degraded=true mean unknown.
Not read: /api/v1/usage spend history, the management-token endpoints.
"""

from . import LimitError, Provider, Report, account, balance, bearer, request_json, window
from ._platforms import clamp_percent, finite, key_header, obj, unexpected

BASE = 'https://api.nano-gpt.com/api'
QUOTAS = (('dailyInputTokens', 'Günlük girdi token', 1440), ('weeklyInputTokens', 'Haftalık girdi token', 10080),
          ('dailyImages', 'Günlük görsel', 1440))


def _quota(raw, label, minutes):
    if not isinstance(raw, dict) or raw.get('degraded') is True:
        return None
    used, left, fraction = finite(raw.get('used')), finite(raw.get('remaining')), finite(raw.get('percentUsed'))
    if used is not None and left is not None and used + left > 0:
        percent = 100 * used / (used + left)
    elif fraction is not None:
        percent = 100 * fraction
    else:
        return None
    reset = finite(raw.get('resetAt'))           # epoch milliseconds; window() converts
    return window(label, minutes, int(reset) if reset and reset > 0 else None, used=clamp_percent(percent))


def read(secret, options):
    options = options or {}
    token = (secret or '').strip()
    data = obj(request_json(PROVIDER, 'POST', BASE + '/check-balance', key_header('x-api-key', token)))
    usd, nano = finite(data.get('usd_balance'), strings=True), finite(data.get('nano_balance'), strings=True)
    if usd is None and nano is None:
        raise unexpected()
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    balance(row, 'USD bakiye', usd, 'USD')
    if nano:
        balance(row, 'Nano bakiye', nano, 'Nano')

    try:
        usage = request_json(PROVIDER, 'GET', BASE + '/subscription/v1/usage', bearer(token))
    except LimitError:              # optional: pay-as-you-go accounts have no subscription to show
        usage = None
    if isinstance(usage, dict) and usage.get('active') is True:
        row.plan = 'Abonelik' + (' (ek süre)' if usage.get('state') == 'grace' else '')
        for key, label, minutes in QUOTAS:
            item = _quota(usage.get(key), label, minutes)
            if item is not None:
                row.windows.append(item)
            elif isinstance(usage.get(key), dict) and usage[key].get('degraded') is True:
                row.note = 'Abonelik kotası şu an bilinmiyor.'
    return Report([row])


PROVIDER = Provider(
    id='nanogpt', name='NanoGPT', kind='key', hosts=('api.nano-gpt.com',), read=read,
    key_hint='Create an API key in your NanoGPT account (nano-gpt.com); it shows both the balance and the '
             'subscription.',
    verified=False,
    notes='USD and Nano balance; with a subscription, the daily and weekly input-token quotas and the daily image '
          'quota. The balance is read with a documented POST that changes nothing.')
