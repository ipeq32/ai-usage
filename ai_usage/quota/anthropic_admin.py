"""Claude API (Anthropic Console) organization spend this month and today, read with an Admin API key.

Vendor docs, read 2026-12-11:
  https://platform.claude.com/docs/en/api/beta/organization/analytics/cost/list
      GET /v1/organizations/analytics/cost; headers anthropic-version and anthropic-beta:
      analytics-usage-cost-2026-08-24 (required, beta); "Requires an API key with the read:analytics scope, or an
      Admin API key". starting_at RFC 3339, inclusive, >= 2026-01-01 and within 365 days; ending_at optional
      without time_bucket_width and "defaults to the earlier of now and starting_at + 31 days"; with no
      group_by[] and no time_bucket_width "a single row aggregates the whole range", rounded down to the hour.
      Response {data[{starting_at, ending_at, group, cost{amount, list_amount, currency, requests}}],
      data_refreshed_at (null when no export covers the range, data then empty), has_more, next_page};
      cost.amount = "post-discount, pre-credit" in fractional cents as a string ("41280.000000" = $412.80),
      currency "Currently always USD". Errors: 400 for HIPAA-ready organizations.
  https://platform.claude.com/docs/en/manage-claude/usage-cost-analytics-api
      the beta header and anthropic-version 2026-10-21 on every request, x-api-key header; "Buckets with no
      usage or cost produce no rows"; data typically refreshes within 4 hours, up to 24 hours.
  https://platform.claude.com/docs/en/manage-claude/admin-api-keys
      Console Admin keys start sk-ant-admin01-, have no scopes and can manage the whole organization; a key
      also works in x-api-key; Claude Enterprise keys can hold only read:analytics (an "Analytics API key",
      sk-ant-api01-), the least-privilege choice where available; an individual account cannot make an Admin key.
Not used: the legacy GET /v1/organizations/cost_report (usage-cost-api page): it reports a UTC day only after
the day ends, so today's spend would need another source; the analytics endpoint gives both in two requests.
UNVERIFIED: the cost unit. The field says "fractional cents (minor units)" and the example agrees, so the amount
is divided by 100, but the same page's summary says "Get cost in USD"; a real answer would settle it.
UNVERIFIED: a starting_at less than an hour before now (an empty range after rounding) is not documented, so
that request is skipped; whether the 31-day default ending_at ever cuts a month short (a month is <= 31 days).
"""

from . import LimitError, Provider, Report, account, request_json
from . import _spend

URL = 'https://api.anthropic.com/v1/organizations/analytics/cost'
VERSION = '2026-10-21'
BETA = 'analytics-usage-cost-2026-08-24'


def _cents(answer):
    """Total cents in one ungrouped answer, None when no export covers the range yet."""
    if not isinstance(answer, dict) or not isinstance(answer.get('data'), list):
        raise LimitError('http', 'unexpected response')
    refreshed = answer.get('data_refreshed_at')
    if refreshed is not None and not isinstance(refreshed, str):
        raise LimitError('http', 'unexpected response')
    if not answer['data']:
        return (None if refreshed is None else 0.0), refreshed
    total = 0.0
    for item in answer['data']:
        cost = item.get('cost') if isinstance(item, dict) else None
        amount = _spend.money(cost.get('amount')) if isinstance(cost, dict) else None
        if amount is None or cost.get('currency', 'USD') != 'USD':
            raise LimitError('http', 'unexpected response')
        total += amount
    return total, refreshed


def _ask(headers, start):
    return _cents(request_json(PROVIDER, 'GET', f'{URL}?starting_at={_spend.rfc3339(start)}', headers))


def read(secret, options):
    options = options or {}
    headers = {**_spend.key_header('x-api-key', secret), 'anthropic-version': VERSION, 'anthropic-beta': BETA}
    current, month, today, _ = _spend.utc_bounds()
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    if (current - month).total_seconds() < 3600:
        row.note = 'Bu ayın maliyet verisi henüz yok.'
        return Report([row])
    month_cents, refreshed = _ask(headers, month)
    today_cents = None
    if today == month:
        today_cents = month_cents
    elif (current - today).total_seconds() >= 3600:
        try:
            today_cents, _ = _ask(headers, today)
        except LimitError:
            today_cents = None                         # the month total is still worth showing
    if month_cents is None:
        row.note = 'Bu ayın maliyet verisi henüz yok.'
        return Report([row])
    _spend.add_spend(row, 'Bu ay', month_cents / 100)
    if today_cents is not None:
        _spend.add_spend(row, 'Bugün (UTC)', today_cents / 100)
    stamp = refreshed[11:16] if len(refreshed or '') >= 16 and refreshed[13:14] == ':' else ''
    row.note = (f'Maliyet verisi {stamp} UTC itibarıyla; birkaç saat gecikebilir.' if stamp
                else 'Maliyet verisi birkaç saat gecikebilir.')
    return Report([row])


PROVIDER = Provider(
    id='anthropic_admin', name='Claude API (Admin)', kind='key', hosts=('api.anthropic.com',), read=read,
    key_hint='Create an Admin key at platform.claude.com/keys/admin-keys (sk-ant-admin01-; needs the admin role in an '
             'organization); on Claude Enterprise use a key with only the read:analytics scope instead.',
    verified=False,
    notes='Organization API spend in USD (after discounts, before credits) this UTC month and today, from the beta '
          'Usage and Cost Analytics API; data lags by up to several hours. No quota windows.',
    extra={'admin': True})
