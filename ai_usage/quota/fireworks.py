"""Fireworks AI account spend this month and today, and the monthly spend limit, read with an API key.

Vendor docs, read 2026-12-11:
  https://docs.fireworks.ai/api-reference/get-billing-summary.md (OpenAPI, server https://api.fireworks.ai, bearer key)
      GET /v1/accounts/{account_id}/billing/summary; startTime and endTime required (date-time, only the date part
      is used, endTime exclusive: "Costs for the end date are NOT included"), granularity GRANULARITY_UNSPECIFIED |
      DAILY. Response {lineItems[{category, ..., totalCost (Money)}], usageBuckets[{startTime, endTime,
      lineItems[]}] (only with a granularity)}; Money = {currencyCode, units (int64 string, whole units), nanos
      (int32, 1e-9 units)}.
  https://docs.fireworks.ai/accounts/exporting-usage-and-costs.md
      "send your Fireworks API key as a bearer token. Any key on the target account works"; the example asks for a
      whole calendar month (startTime 2026-05-01, endTime 2026-06-01, granularity DAILY); rated line items "may
      differ from the final invoice once credits or adjustments are applied".
  https://docs.fireworks.ai/api-reference/get-quota.md and list-quotas.md
      GET /v1/accounts/{account_id}/quotas/{quota_id} -> {name, value (int64 string, the enforced limit), maxValue,
      usage (double, "The usage of the quota"), updateTime}.
  https://docs.fireworks.ai/guides/quotas_usage/account-quotas.md
      the monthly spend limit is the quota "monthly-spend-usd" (firectl quota update monthly-spend-usd --value 200);
      for prepaid accounts it "tracks the dollar value of your usage regardless of whether credits pay for it".
Fields missing from a protobuf JSON answer (units, nanos, a bucket's lineItems) are read as zero; when the
top-level lineItems are missing or empty, the month is the sum of the daily buckets.
UNVERIFIED: that the top-level lineItems still carry the range totals when granularity=DAILY is set; that monthly-spend-usd's usage is this month's USD spend and its month is the UTC calendar month (the
window therefore has no reset time); that a Money without currencyCode is USD; that an "Inference user" key may
read billing.
"""

import re
from urllib.parse import quote

from . import MONTH, LimitError, Provider, Report, account, balance, bearer, fraction_window, request_json, timestamp
from . import _spend

BASE = 'https://api.fireworks.ai/v1/accounts/'
INT64 = re.compile(r'-?[0-9]{1,15}')


def _money(raw):
    """(currency, amount) from a Money object; a wrong type raises."""
    if raw is None:
        return 'USD', 0.0
    if not isinstance(raw, dict):
        raise LimitError('http', 'unexpected response')
    units, nanos = raw.get('units', '0'), raw.get('nanos', 0)
    if isinstance(units, int) and not isinstance(units, bool):
        units = str(units)
    if (not isinstance(units, str) or not INT64.fullmatch(units)
            or isinstance(nanos, bool) or not isinstance(nanos, int) or abs(nanos) >= 10**9):
        raise LimitError('http', 'unexpected response')
    currency = raw.get('currencyCode') or 'USD'
    if not isinstance(currency, str):
        raise LimitError('http', 'unexpected response')
    return currency.strip().upper() or 'USD', int(units) + nanos / 1e9


def _sum(items):
    if items is None:
        return {}
    if not isinstance(items, list):
        raise LimitError('http', 'unexpected response')
    totals = {}
    for item in items:
        if not isinstance(item, dict):
            raise LimitError('http', 'unexpected response')
        currency, amount = _money(item.get('totalCost'))
        totals[currency] = totals.get(currency, 0.0) + amount
    return totals


def read(secret, options):
    options = options or {}
    acct = options.get('account_id')
    acct = acct.strip() if isinstance(acct, str) else ''
    if not acct or '/' in acct or acct in ('.', '..'):
        raise LimitError('unsupported', 'account_id')
    headers = bearer((secret or '').strip())
    root = BASE + quote(acct, safe='')
    _, month, today, following = _spend.utc_bounds()
    answer = request_json(PROVIDER, 'GET', f'{root}/billing/summary?startTime={_spend.rfc3339(month)}'
                                           f'&endTime={_spend.rfc3339(following)}&granularity=DAILY', headers)
    if not isinstance(answer, dict):
        raise LimitError('http', 'unexpected response')
    month_total = _sum(answer.get('lineItems'))
    buckets = answer.get('usageBuckets')
    if buckets is not None and not isinstance(buckets, list):
        raise LimitError('http', 'unexpected response')
    day_total, start, by_day = None, int(today.timestamp()), {}
    for bucket in buckets or ():
        if not isinstance(bucket, dict):
            raise LimitError('http', 'unexpected response')
        totals = _sum(bucket.get('lineItems'))
        for currency, amount in totals.items():
            by_day[currency] = by_day.get(currency, 0.0) + amount
        if timestamp(bucket.get('startTime')) == start:
            day_total = totals
    if not month_total:
        month_total = by_day                            # the range totals were left out: add up the days
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    for currency, total in sorted((month_total or {'USD': 0.0}).items()):
        _spend.add_spend(row, 'Bu ay', total, currency)
    for currency, total in sorted((day_total or {}).items()):
        _spend.add_spend(row, 'Bugün (UTC)', total, currency)
    if day_total == {}:
        _spend.add_spend(row, 'Bugün (UTC)', 0.0)

    try:
        quota = request_json(PROVIDER, 'GET', f'{root}/quotas/monthly-spend-usd', headers, timeout=5)
    except LimitError:
        quota = None                                    # optional
    limit = quota.get('value') if isinstance(quota, dict) else None
    used = quota.get('usage') if isinstance(quota, dict) else None
    limit = int(limit) if isinstance(limit, str) and INT64.fullmatch(limit) else None
    used = _spend.money(used) if used is not None else 0.0
    if limit and limit > 0 and used is not None and used >= 0:
        item = fraction_window('Aylık harcama limiti', MONTH, used, limit, scope='Hesap')
        if item is not None:
            row.windows.append(item)
        balance(row, 'Harcama limitinden kalan', max(0.0, limit - used), 'USD')
    else:
        row.note = 'Aylık harcama limiti okunamadı; yalnızca harcama gösteriliyor.'
    return Report([row])


PROVIDER = Provider(
    id='fireworks', name='Fireworks AI', kind='key', hosts=('api.fireworks.ai',), read=read,
    options=('account_id',),
    key_hint='Create an API key at app.fireworks.ai/settings/users/api-keys and enter your account id (the account '
             'slug shown in the dashboard and by firectl).',
    verified=False,
    notes='Rated spend (USD) this UTC month and today from the billing summary, and the monthly spend limit '
          '(monthly-spend-usd) as a monthly window with no reset time. Needs the account id.')
