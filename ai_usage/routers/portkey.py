"""Portkey (hosted control plane): requests, tokens and cost of a workspace or organisation.

Checked against Portkey-AI/openapi @ed1a09e, openapi.yaml, and the Admin API introduction
(https://portkey.ai/docs/api-reference/admin-api/introduction, read 2026-12-11):
- Host: https://api.portkey.ai, base path /v1 (openapi.yaml:L13-19, ControlPlaneServers). The key
  goes to nothing else; a self-hosted control plane is not covered.
- Auth: header x-portkey-api-key (openapi.yaml:L27479-27482, securitySchemes Portkey-Key). A
  workspace API key reads its own workspace; an organisation (Admin) API key reads any, and only
  Org Owners/Admins can create one (Admin API introduction).
- Every call takes time_of_generation_min/max, required, ISO 8601 with an offset
  (openapi.yaml:L27504-27521), and one of workspace_slug, include_all_workspaces or
  exclude_workspace_slugs; include_all_workspaces=true sums all workspaces for an organisation
  key and is ignored by a workspace key (openapi.yaml:L27641-27660).
- GET /analytics/graphs/requests -> {summary{total}, data_points[{timestamp, total}], object}
  (openapi.yaml:L24441-24517); /analytics/graphs/cost -> summary{total, avg} and
  data_points[{timestamp, total, avg}], totals in cents (L24519-24603); /analytics/graphs/tokens
  -> the same shape in tokens (L24708-24792).
- GET /analytics/groups/ai-models -> {object, total, data[{ai_model, requests (a string), object}]},
  paged by current_page/page_size (openapi.yaml:L25997-26069, L27585-27598).
UNVERIFIED: the size of a data_points bucket is not documented, so days are shown only when two
points of every graph sit a day or less apart (or the period is one day); otherwise only the
totals are shown.
UNVERIFIED: the spec marks workspace_slug "required: true" while its own description says one of
workspace_slug, include_all_workspaces or exclude_workspace_slugs is enough; this reader sends
include_all_workspaces=true only.
UNVERIFIED: whether current_page starts at 0 (the spec only says minimum 0), the status of a wrong
key (401 and 403 are both treated as a refused key), and whether the server caps the time range.
"""

from datetime import datetime, time as clock, timedelta

from . import Client, Router, SourceError, empty_traffic, row
from ._gateway import amount, pinned, span

NAME = 'Portkey'
HOSTS = ('api.portkey.ai',)
BASE = 'https://api.portkey.ai'
PAGE_SIZE = 100


def _client(url, token, timeout=10):
    pinned(NAME, url, HOSTS)                 # only the host is taken from the address
    return Client(NAME, BASE, token, auth='header:x-portkey-api-key', timeout=timeout)


def _iso(day, end=False):
    moment = datetime.combine(day + timedelta(days=1) if end else day, clock.min).astimezone()
    if end:
        moment -= timedelta(seconds=1)
    return moment.isoformat(timespec='seconds')


def _get(client, path, start, end, extra=None):
    params = {'time_of_generation_min': _iso(start), 'time_of_generation_max': _iso(end, True),
              'include_all_workspaces': 'true', **(extra or {})}
    try:
        body = client.get('/v1' + path, params)
    except SourceError as error:
        status = getattr(error, 'status', None)
        if status in (401, 403):
            raise SourceError(f'{NAME}: API anahtarı reddedildi (HTTP {status}).', status=401) from None
        raise
    if not isinstance(body, dict):
        raise SourceError(f'{NAME}: beklenmeyen analiz yanıtı.')
    return body


def _graph(client, path, start, end):
    """The summary total, per-day totals, and whether the buckets are a day or finer."""
    body = _get(client, path, start, end)
    summary = body.get('summary') if isinstance(body.get('summary'), dict) else None
    points = body.get('data_points') if isinstance(body.get('data_points'), list) else None
    if summary is None or points is None:
        raise SourceError(f'{NAME}: beklenmeyen grafik yanıtı ({path}).')
    days, moments = {}, []
    for point in points:
        if not isinstance(point, dict) or not isinstance(point.get('timestamp'), str):
            continue
        try:
            moment = datetime.fromisoformat(point['timestamp'].replace('Z', '+00:00')).astimezone()
        except ValueError:
            continue
        moments.append(moment)
        day = moment.date()
        value = amount(point.get('total'))
        if value is not None and start <= day <= end:
            days[day.isoformat()] = days.get(day.isoformat(), 0) + value
    moments.sort()
    gaps = [later - earlier for earlier, later in zip(moments, moments[1:]) if later > earlier]
    # the bucket size is not documented: days are trusted only when two points sit a day or less apart
    fine = start == end or (bool(gaps) and min(gaps) <= timedelta(days=1))
    return amount(summary.get('total')), days, fine


def _models(client, start, end):
    try:
        body = _get(client, '/analytics/groups/ai-models', start, end, {'current_page': 0, 'page_size': PAGE_SIZE})
    except SourceError as error:
        if getattr(error, 'status', None) == 401:
            raise
        return []                         # the totals still stand without the per-model split
    data = body.get('data') if isinstance(body.get('data'), list) else []
    return [row(item.get('ai_model'), requests=amount(item.get('requests')) or 0)
            for item in data if isinstance(item, dict) and item.get('ai_model')]


def traffic(url, token, period='30d', first=None, last=None):
    """Totals and local days from the requests, tokens and cost graphs; requests per model."""
    client = _client(url, token)
    start, end = span(period, first, last)
    requests, by_requests, fine_requests = _graph(client, '/analytics/graphs/requests', start, end)
    tokens, by_tokens, fine_tokens = _graph(client, '/analytics/graphs/tokens', start, end)
    cents, by_cents, fine_cents = _graph(client, '/analytics/graphs/cost', start, end)
    result = empty_traffic('https://api.portkey.ai')
    result['summary'].update({'requests': requests or 0, 'tokens': tokens or 0, 'prompt': None, 'completion': None,
                              'cached': None, 'cost': None if cents is None else cents / 100})
    result['models'] = sorted(_models(client, start, end), key=lambda item: item['requests'], reverse=True)
    if fine_requests and fine_tokens and fine_cents:      # coarser buckets would pile a week onto one day
        result['daily'] = [{'day': day, 'tokens': by_tokens.get(day, 0), 'requests': by_requests.get(day, 0),
                            'cost': by_cents[day] / 100 if day in by_cents else None}
                           for day in sorted(set(by_requests) | set(by_tokens) | set(by_cents))]
    return result


def whoami(url, token):
    client = _client(url, token, timeout=6)
    end = datetime.now().date()
    requests, _, _ = _graph(client, '/analytics/graphs/requests', end - timedelta(days=6), end)
    return f'{int(requests or 0)} requests in 7 days'


ROUTER = Router(
    kind='portkey', name=NAME, port=443, whoami=whoami, traffic=traffic, limits=None, verified=False,
    token_hint='A Portkey workspace API key for one workspace, or an organisation Admin API key for all; '
               'address https://api.portkey.ai.',
    notes='Models show request counts only, days appear only when Portkey’s buckets are a day or finer, '
          'and "all" reads the last 365 days.',
    extra={'hosted': True, 'placeholder': 'https://api.portkey.ai'},
)
