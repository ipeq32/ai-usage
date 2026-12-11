"""OpenAI API organization spend this month and today, plus the monthly hard spend limit, read with an Admin key.

Vendor docs, read 2026-12-11 (platform.openai.com/docs/api-reference/usage/costs redirects here):
  https://developers.openai.com/api/reference/resources/organization/subresources/audit_logs/subresources/usage/methods/costs.md
      GET https://api.openai.com/v1/organization/costs, Authorization: Bearer $OPENAI_ADMIN_KEY; start_time (Unix
      seconds, inclusive, required), end_time optional, bucket_width only "1d", limit 1-180 buckets (default 7).
      Response {object "page", data[{object "bucket", start_time, end_time, results[{object
      "organization.costs.result", amount{value (number), currency ("usd")}, line_item, project_id, ...}]}],
      has_more, next_page}; the example bucket starts at 1796256000, a UTC midnight.
  https://developers.openai.com/api/reference/resources/admin/subresources/organization/subresources/spend_limit.md
      GET https://api.openai.com/v1/organization/spend_limit -> {object "organization.spend_limit",
      threshold_amount (integer, cents), currency "USD", interval "month", enforcement{status}}.
  https://developers.openai.com/api/docs/guides/admin-apis.md and .../admin_api_keys/methods/create.md
      Admin keys are made at platform.openai.com/settings/organization/admin-keys, cannot call non-admin
      endpoints, and offer no scopes: only an optional expiry (expires_in_seconds).
UNVERIFIED: whether the bucket of the current, unfinished UTC day is returned (today's spend is shown only when
it is); the answer for an organization without a spend limit (any error there is ignored); whether the spend
limit's month is the UTC calendar month (the limit window therefore has no reset time).
"""

from . import MONTH, LimitError, Provider, Report, account, balance, bearer, fraction_window, request_json
from . import _spend

BASE = 'https://api.openai.com/v1/organization'


def _spent(answer, today):
    """({currency: month total}, {currency: today's total} or None, complete) from one costs page."""
    if not isinstance(answer, dict) or not isinstance(answer.get('data'), list):
        raise LimitError('http', 'unexpected response')
    month, day, seen_today = {}, {}, False
    for bucket in answer['data']:
        results = bucket.get('results') if isinstance(bucket, dict) else None
        start = bucket.get('start_time') if isinstance(bucket, dict) else None
        if not isinstance(results, list) or isinstance(start, bool) or not isinstance(start, int):
            raise LimitError('http', 'unexpected response')
        seen_today = seen_today or start == today
        for item in results:
            amount = item.get('amount') if isinstance(item, dict) else None
            value = _spend.money(amount.get('value')) if isinstance(amount, dict) else None
            currency = amount.get('currency') if isinstance(amount, dict) else None
            if value is None or not isinstance(currency, str) or not currency.strip():
                raise LimitError('http', 'unexpected response')
            currency = currency.strip().upper()
            month[currency] = month.get(currency, 0.0) + value
            if start == today:
                day[currency] = day.get(currency, 0.0) + value
    return month, (day or {'USD': 0.0}) if seen_today else None, answer.get('has_more') is not True


def read(secret, options):
    options = options or {}
    headers = bearer((secret or '').strip())
    _, month_start, today_start, _ = _spend.utc_bounds()
    answer = request_json(PROVIDER, 'GET', f'{BASE}/costs?start_time={int(month_start.timestamp())}&limit=31', headers)
    month, day, complete = _spent(answer, int(today_start.timestamp()))
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    if not complete:
        row.note = 'Maliyet listesi eksik geldi; bu ayın toplamı gösterilmiyor.'
    else:
        for currency, total in sorted((month or {'USD': 0.0}).items()):
            _spend.add_spend(row, 'Bu ay', total, currency)
    for currency, total in sorted((day or {}).items()):
        _spend.add_spend(row, 'Bugün (UTC)', total, currency)

    try:
        limit = request_json(PROVIDER, 'GET', f'{BASE}/spend_limit', headers, timeout=5)
    except LimitError:
        limit = None                                    # optional: no limit set, or not readable
    cents = limit.get('threshold_amount') if isinstance(limit, dict) else None
    if (complete and isinstance(cents, int) and not isinstance(cents, bool) and 0 < cents < 2**53
            and limit.get('interval') == 'month' and str(limit.get('currency') or 'USD').upper() == 'USD'):
        spent = month.get('USD', 0.0)
        item = fraction_window('Aylık harcama limiti', MONTH, spent, cents / 100, scope='Kuruluş')
        if item is not None:
            row.windows.append(item)
        balance(row, 'Harcama limitinden kalan', max(0.0, cents / 100 - spent), 'USD')
    elif not row.note:
        row.note = 'Aylık harcama limiti yok ya da okunamadı; yalnızca harcama gösteriliyor.'
    return Report([row])


PROVIDER = Provider(
    id='openai_admin', name='OpenAI API (Admin)', kind='key', hosts=('api.openai.com',), read=read,
    key_hint='Create an Admin key at platform.openai.com under Organization settings, Admin keys (organization '
             'owners only). OpenAI offers no read-only admin key: give it a short expiry.',
    verified=False,
    notes='Organization API spend this UTC month and today from the Costs API, and the monthly hard spend limit '
          'if one is set (shown as a monthly window with no reset time).',
    extra={'admin': True})
