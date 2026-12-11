"""Together AI organization spend this month (through yesterday), read with an API key.

Vendor docs, read 2026-12-11:
  https://docs.together.ai/reference/billing-usage.md (OpenAPI for GET /v1/billing/usage, server https://api.together.ai)
      bearer key; query month (YYYY-MM, default the current month "through yesterday (daily)"), granularity day|hour
      (default day), limit (time windows per page, 1-1000, default 100), after (cursor), organization_id ("optional
      in beta but will be required at GA, so send it now"; marked deprecated in the schema). Beta and "enabled per
      organization ... Calls from an organization without access return a 404". "Any project's key can read it",
      and it returns usage for the key's entire organization. Response BillingUsageReport {object "list",
      organization_id, billing_period, earliest_window_start/latest_window_end (null when the month has no
      usage), currency "USD", data[{date, start_time, end_time, line_items[{type usage|fixed, product_name,
      cost (USD decimal string), ...}]}], next_cursor (null on the last page)}. Current-month data can be up to
      1 hour behind.
  https://docs.together.ai/docs/billing-spend-controls.md ("Monitor spend programmatically") and
  https://docs.together.ai/docs/billing-credits.md: the prepaid credit balance is shown in the billing settings
      only; no endpoint for it is documented.
Daily granularity on purpose: a month of hourly windows could exceed the response size limit.
"""

from urllib.parse import quote

from . import LimitError, Provider, Report, account, bearer, request_json
from . import _spend

URL = 'https://api.together.ai/v1/billing/usage'


def read(secret, options):
    options = options or {}
    headers = bearer((secret or '').strip())
    _, month, _, _ = _spend.utc_bounds()
    query = f'month={month:%Y-%m}&granularity=day&limit=31'
    org = options.get('organization_id')
    org = org.strip() if isinstance(org, str) else ''
    if org:
        query += '&organization_id=' + quote(org, safe='')
    try:
        answer = request_json(PROVIDER, 'GET', f'{URL}?{query}', headers)
    except LimitError as error:
        if error.code == 'http' and error.detail == '404':
            raise LimitError('unsupported', 'billing usage API not enabled for this organization') from None
        raise
    if not isinstance(answer, dict) or not isinstance(answer.get('data'), list):
        raise LimitError('http', 'unexpected response')
    if answer.get('currency', 'USD') != 'USD':
        raise LimitError('http', 'unexpected response')
    total = 0.0
    for day in answer['data']:
        items = day.get('line_items') if isinstance(day, dict) else None
        if not isinstance(items, list):
            raise LimitError('http', 'unexpected response')
        for item in items:
            cost = _spend.money(item.get('cost')) if isinstance(item, dict) else None
            if cost is None:
                raise LimitError('http', 'unexpected response')
            total += cost
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    if answer.get('next_cursor'):
        row.note = 'Kullanım listesi eksik geldi; bu ayın toplamı gösterilmiyor.'
        return Report([row])
    _spend.add_spend(row, 'Bu ay (düne kadar)', total)
    row.note = "Together günlük kullanımı UTC'ye göre dünün sonuna kadar bildirir."
    return Report([row])


PROVIDER = Provider(
    id='together', name='Together AI', kind='key', hosts=('api.together.ai',), read=read,
    options=('organization_id',),
    key_hint='Use a Together API key from api.together.ai (project settings, API keys); the billing usage API is in '
             'beta and Together support must enable it for your organization. The organization id is optional.',
    verified=False,
    notes="Organization spend (USD) this UTC month through yesterday, from the beta billing usage API (a 404 means it "
          'is not enabled for the organization). The prepaid credit balance has no documented endpoint.')
