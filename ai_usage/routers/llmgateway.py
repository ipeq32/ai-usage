"""LLM Gateway (theopenco/llmgateway): an organization's usage and cost per day, model and provider.

Checked against theopenco/llmgateway @4d5a6ee and its docs
(apps/docs/content/(gateway)/features/master-keys.mdx, "Usage and cost reporting", L429-509):
- The platform API listens on 4002 (apps/api/src/serve.ts:L43); the hosted one is
  https://internal.llmgateway.io (apps/api/src/index.ts:L72-78; master-keys.mdx:L57).
- Auth: Authorization: Bearer <master key> (llmgmk_…). Missing or unknown keys are HTTP 401;
  a non-Enterprise organization, a deleted one, or a key whose creator is no longer owner/admin
  is HTTP 403 (apps/api/src/routes/v1-master.ts:L150-205; master-keys.mdx:L40-46). A master key
  can also create and delete projects and keys, so it is an admin key. Each authenticated call
  also stamps the key's lastUsedAt (v1-master.ts:L213-219); nothing else is written.
- GET /v1/master/usage (v1-master.ts:L2747-2888): from/to as YYYY-MM-DD, inclusive, at most 366
  days, in the timezone parameter (UTC by default; apps/api/src/lib/date-range.ts:L17-70);
  granularity hour|day|total (day by default); groupBy any of user, model, provider, project,
  apiKey (user,model by default, an empty value for organization totals); limit 1-10000
  (1000 by default) and offset. The reply is {from, to, granularity, groupBy, rows,
  pagination{limit, offset, hasMore}}; each row has date (YYYY-MM-DD for daily buckets, null for
  total), model, provider, requestCount, errorCount, inputTokens, outputTokens, totalTokens,
  cachedTokens, reasoningTokens, cost, inputCost, outputCost, all numbers
  (apps/api/src/lib/usage-report.ts:L22-58, L243-274). cost blends credit-billed and own-key
  (BYOK) traffic (master-keys.mdx, the paragraph after the response example).
Only GET /v1/master/usage is called; never the project, key, budget or member endpoints.
Paging stops after MAX_PAGES pages of 10000 rows: past that (over 100000 day x model x provider
rows) the totals would be partial, which this reader does not flag.
"""

from datetime import date, timedelta

from . import Client, Router, SourceError, empty_traffic, ranked, row
from ._gateway import add, as_date, span

NAME = 'LLM Gateway'
PATH = '/v1/master/usage'
PAGE = 10_000
MAX_PAGES = 10


def _client(url, token, timeout=10):
    return Client(NAME, url, token, timeout=timeout)


def _page(client, params):
    try:
        body = client.get(PATH, params)
    except SourceError as error:
        status = getattr(error, 'status', None)
        if status == 401:
            raise SourceError(f'{NAME}: ana anahtar (master key) reddedildi (HTTP 401).', status=401) from None
        if status == 403:
            raise SourceError(f'{NAME}: erişim reddedildi (HTTP 403): ana anahtarlar yalnızca Enterprise planda çalışır, '
                              'anahtarı oluşturan artık sahip/yönetici olmayabilir ya da kuruluş kapalı olabilir.',
                              status=403) from None
        raise
    rows = body.get('rows') if isinstance(body, dict) else None
    if not isinstance(rows, list):
        raise SourceError(f'{NAME}: beklenmeyen kullanım yanıtı; sürümü kontrol edin.')
    pagination = body.get('pagination') if isinstance(body.get('pagination'), dict) else {}
    more = pagination.get('hasMore') is True
    return [item for item in rows if isinstance(item, dict)], more


def traffic(url, token, period='30d', first=None, last=None):
    """The organization's daily rows grouped by model and provider (UTC days)."""
    client = _client(url, token)
    start, end = span(period, first, last)
    days, models, providers = {}, {}, {}
    total = {}
    for page in range(MAX_PAGES):
        rows, more = _page(client, {'from': start.isoformat(), 'to': end.isoformat(), 'granularity': 'day',
                                    'groupBy': 'model,provider', 'limit': PAGE, 'offset': page * PAGE})
        for item in rows:
            day = as_date(item.get('date'))
            if day is None or not start <= day <= end:
                continue
            for bucket in (days.setdefault(day.isoformat(), {}), models.setdefault(str(item.get('model') or '?'), {}),
                           providers.setdefault(str(item.get('provider') or '?'), {}), total):
                for key, field in (('requests', 'requestCount'), ('errors', 'errorCount'), ('prompt', 'inputTokens'),
                                   ('completion', 'outputTokens'), ('tokens', 'totalTokens'),
                                   ('cached', 'cachedTokens'), ('cost', 'cost')):
                    add(bucket, key, item.get(field))
        if not more:
            break
    result = empty_traffic(client.address)
    requests, errors = total.get('requests', 0), total.get('errors', 0)
    result['summary'].update({
        'requests': requests, 'tokens': total.get('tokens', 0), 'prompt': total.get('prompt', 0),
        'completion': total.get('completion', 0), 'cached': total.get('cached', 0), 'cost': total.get('cost'),
        'success_rate': 100 * (requests - errors) / requests if requests and errors <= requests else None})

    def rows_of(groups, with_provider):
        return ranked([row(name, name if with_provider else '', item.get('requests', 0), item.get('prompt', 0),
                           item.get('completion', 0), item.get('cached', 0), item.get('cost'), item.get('tokens'))
                       for name, item in groups.items()])
    result['models'] = rows_of(models, False)
    result['providers'] = rows_of(providers, True)
    result['daily'] = [{'day': day, 'tokens': item.get('tokens', 0), 'requests': item.get('requests', 0),
                        'cost': item.get('cost')} for day, item in sorted(days.items())]
    return result


def whoami(url, token):
    today = date.today()
    rows, _ = _page(_client(url, token, timeout=6), {'from': (today - timedelta(days=6)).isoformat(),
                                                     'to': today.isoformat(), 'granularity': 'total', 'groupBy': ''})
    requests = sum(item.get('requestCount') for item in rows if isinstance(item.get('requestCount'), (int, float))
                   and not isinstance(item.get('requestCount'), bool))
    return f'master key · {int(requests)} requests in 7 days'


ROUTER = Router(
    kind='llmgateway', name=NAME, port=4002, whoami=whoami, traffic=traffic, limits=None, admin=True, verified=False,
    token_hint='An Enterprise master key (llmgmk_…) from your organization settings; it is an admin key. '
               'Hosted: https://internal.llmgateway.io.',
    notes='Days are UTC, costs include both credit-billed and own-key traffic, and "all" reads the last 365 days.',
)
