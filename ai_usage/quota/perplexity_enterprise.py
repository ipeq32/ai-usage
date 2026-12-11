"""Perplexity Enterprise organization credit usage this month and today, read with the Analytics API key.

Vendor docs, read 2026-12-11:
  https://docs.perplexity.ai/docs/admin/computer-analytics-api.md
      For Perplexity Enterprise organizations; an org admin turns on Analytics API under Computer settings and
      generates the key: "Analytics-only — the key authenticates analytics endpoints only; it cannot call other
      Perplexity APIs and has no billing attached"; one active key per organization. Bearer auth.
      GET https://api.perplexity.ai/v1/analytics/computer/usage: dataset (credit_usage counts Credits, 1d or 1h),
      start_time (unix s, UTC, inclusive, snapped down), end_time (optional, defaults to now), bucket_width 1d
      (default) | 1h, limit (1d: max 31; 1h: max 168), page. Only complete UTC buckets: "With bucket_width=1d,
      today's bucket is not included; use 1h for intraday data"; a window with no complete bucket returns 200 with
      empty data. Response {categories, data[{start_time, end_time, count, by_categories}], has_more, next_page};
      buckets without data carry count 0. Errors 401 unauthorized, 404 feature_disabled, 429 per-organization rate
      limit; windows up to 90 days; "Analytics requests are free and don't consume API credits".
Not a Perplexity API (Sonar) credit balance: the API portal documents no endpoint for that.
"""

from . import LimitError, Provider, Report, account, bearer, request_json
from . import _spend

URL = 'https://api.perplexity.ai/v1/analytics/computer/usage?dataset=credit_usage'


def _credits(answer):
    """(sum of count over the buckets, complete) from one answer."""
    if not isinstance(answer, dict) or not isinstance(answer.get('data'), list):
        raise LimitError('http', 'unexpected response')
    total = 0.0
    for bucket in answer['data']:
        count = _spend.money(bucket.get('count')) if isinstance(bucket, dict) else None
        if count is None or count < 0 or isinstance(bucket.get('count'), str):
            raise LimitError('http', 'unexpected response')
        total += count
    return total, answer.get('has_more') is not True


def read(secret, options):
    options = options or {}
    headers = bearer((secret or '').strip())
    current, month, today, _ = _spend.utc_bounds()
    try:
        days, complete = (_credits(request_json(PROVIDER, 'GET', f'{URL}&bucket_width=1d&limit=31'
                                                f'&start_time={int(month.timestamp())}', headers))
                          if today > month else (0.0, True))
    except LimitError as error:
        if error.code == 'http' and error.detail == '404':
            raise LimitError('unsupported', 'Analytics API not enabled for this organization') from None
        raise
    hours = None
    if (current - today).total_seconds() >= 3600:
        try:
            hours, whole = _credits(request_json(PROVIDER, 'GET', f'{URL}&bucket_width=1h&limit=24'
                                                 f'&start_time={int(today.timestamp())}', headers))
            hours = hours if whole else None
        except LimitError:
            hours = None                               # today's hours are optional
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    if not complete:
        row.note = 'Kredi listesi eksik geldi; bu ayın toplamı gösterilmiyor.'
    elif hours is None:
        _spend.add_spend(row, 'Bu ay (düne kadar)', days, 'credits')
    else:
        _spend.add_spend(row, 'Bu ay', days + hours, 'credits')
    if hours is not None:
        _spend.add_spend(row, 'Bugün (UTC)', hours, 'credits')
    if not row.note:
        row.note = 'Kuruluşun kullandığı Perplexity kredileri; yalnızca tamamlanan saatler sayılır.'
    return Report([row])


PROVIDER = Provider(
    id='perplexity_enterprise', name='Perplexity Enterprise', kind='key', hosts=('api.perplexity.ai',), read=read,
    key_hint='Perplexity Enterprise only: an org admin turns on Analytics API in the Perplexity web app under the '
             "organization's Computer settings and generates the read-only analytics key.",
    verified=False,
    notes='Organization credit usage this UTC month and today (complete hours only) from the free Analytics API. '
          'Not the Perplexity API (Sonar) credit balance, which has no documented endpoint.')
