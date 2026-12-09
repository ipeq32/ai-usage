"""Readers for self-hosted AI routers and gateways (LiteLLM, New API, One API, ...).

OmniRoute keeps its own module (omni.py). Each module here describes one router kind with a
``ROUTER`` object (see ``Router``); ``routers()`` finds them all.

Rules every reader follows:

1. GET only, and only the read endpoints named in the module. Never an endpoint that
   refreshes, pops, resets, re-checks balances upstream or bills per query. Known examples:
   - CLIProxyAPI ``/usage-queue`` (each read deletes what it returns);
   - New/One API ``/api/channel/update_balance``;
   - 9router ``/api/usage/{id}``;
   - Vercel ``/report``.
2. Requests go only through ``Client`` below. It talks to the address the user entered and
   nothing else, needs HTTPS for anything but this machine, refuses redirects, and never
   retries a refused key: CLIProxyAPI bans an address after five wrong keys.
3. Never put the token in an error, note or return value.

``traffic(url, token, period, first, last)`` returns the router's own view of the traffic it
carried, in the shape omni.traffic uses, so the same view shows it:

    {'address': str,
     'summary': {'requests', 'tokens', 'prompt', 'completion', 'cached', 'cost', 'success_rate',
                 'latency_ms', 'fallbacks', 'accounts'},     # numbers, or None when unknown
     'estimated': bool,
     'models' / 'providers' / 'accounts': [{'name', 'provider', 'requests', 'tokens', 'prompt',
                 'completion', 'cached', 'cost', 'latency_ms', 'last_used'}],   # busiest first
     'daily': [{'day': 'YYYY-MM-DD', 'tokens', 'requests', 'cost'}]}

``period`` is one of '1d', '7d', '30d', '90d', 'month', 'year', 'all'; ``first`` and
``last`` are the matching inclusive ISO dates. Use whichever the router accepts.

``limits(url, token)`` (optional) returns a Report of quotas or budgets the router knows,
for example a LiteLLM key's budget or the upstream accounts CLIProxyAPI tracks.
``whoami(url, token)`` checks the address and key for the settings' Test button, and
returns a short description such as '12 models · key budget 50 USD'.

Raise ``SourceError`` with a short, actionable message on failure.
"""

import base64
import hashlib
import importlib
import json
import threading
import pkgutil
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urlencode

from .. import net
from ..local import SourceError
from ..model import number
from ..omni import validate_url

PERIOD_DAYS = {'today': 1, '1d': 1, '7d': 7, '30d': 30, 'month': 31, '90d': 90, '365d': 365}

# A key a router refused is not sent again until the user enters another one: some routers
# ban an address after a few wrong keys (CLIProxyAPI: five, for 30 minutes). Memory only, so
# a restarted service tries a refused key once more, never once a minute.
_refused, _refused_lock = {}, threading.Lock()


def fingerprint(token):
    return hashlib.sha256((token or '').encode()).hexdigest()


def refused(router_id, token):
    with _refused_lock:
        return _refused.get(router_id) == fingerprint(token)


def remember_refusal(router_id, token, error):
    """Call with every SourceError of a router; a 401 marks its key refused."""
    if getattr(error, 'status', None) == 401:
        with _refused_lock:
            _refused[router_id] = fingerprint(token)


def forget_refusal(router_id):
    with _refused_lock:
        _refused.pop(router_id, None)


@dataclass
class Router:
    kind: str                       # e.g. 'litellm'
    name: str                       # e.g. 'LiteLLM'
    port: int                       # default port, for the address placeholder
    whoami: callable
    traffic: callable = None
    limits: callable = None
    token_hint: str = ''            # which key to paste, shown under the field
    admin: bool = False             # only an admin key works: the settings say so
    verified: bool = False          # checked against a running instance on a developer machine
    notes: str = ''                 # caveats for the README support table
    extra: dict = field(default_factory=dict)


def routers():
    """Every router module in this package that imports cleanly, by kind."""
    found = {}
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith('_'):
            continue
        try:
            module = importlib.import_module(f'{__name__}.{info.name}')
        except Exception:
            continue
        for value in vars(module).values():
            if isinstance(value, Router):
                found[value.kind] = value
    return found


_OPENER = net.opener()             # redirects refused


class Client:
    """GET-only JSON client bound to one router address and one way of sending the key.

    auth: 'bearer' (Authorization: Bearer <token>), 'raw' (Authorization: <token>),
    'basic' (token is 'user:password'), or 'header:<Name>' (the token in that header).
    """

    def __init__(self, name, address, token='', auth='bearer', timeout=10):
        try:
            self.address = validate_url(address)
        except ValueError as error:
            raise SourceError(str(error)) from None
        self.name, self.token, self.auth, self.timeout = name, token or '', auth, timeout

    def headers(self):
        out = {'Accept': 'application/json', 'User-Agent': 'ai-usage'}
        if not self.token:
            return out
        if any(ord(char) < 32 for char in self.token):
            raise SourceError(f'{self.name}: anahtar geçersiz karakter içeriyor.')
        if self.auth == 'bearer':
            out['Authorization'] = 'Bearer ' + self.token
        elif self.auth == 'raw':
            out['Authorization'] = self.token
        elif self.auth == 'basic':
            out['Authorization'] = 'Basic ' + base64.b64encode(self.token.encode()).decode()
        elif self.auth.startswith('header:'):
            out[self.auth.split(':', 1)[1]] = self.token
        return out

    def get(self, path, params=None, limit=8_000_000):
        url = self.address + path + ('?' + urlencode(params) if params else '')
        request = urllib.request.Request(url, headers=self.headers(), method='GET')
        try:
            with _OPENER.open(request, timeout=self.timeout) as response:
                raw = response.read(limit + 1)
        except urllib.error.HTTPError as error:
            code = error.code
            error.close()
            if code == 401:
                raise SourceError(f'{self.name}: anahtar gerekiyor ya da reddedildi (HTTP 401).', status=401) from None
            if code == 403:
                raise SourceError(f'{self.name}: bu anahtarın yetkisi yetmiyor (HTTP 403).', status=403) from None
            if code == 404:
                raise SourceError(f'{self.name}: uç nokta bulunamadı (HTTP 404); sürümü kontrol edin.', status=404) from None
            raise SourceError(f'{self.name}: HTTP {code}.', status=code) from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            raise SourceError(f'{self.name}: {self.address} yanıt vermiyor.') from None
        if len(raw) > limit:
            raise SourceError(f'{self.name}: yanıt boyut sınırını aşıyor.')
        try:
            return json.loads(raw)
        except ValueError:
            raise SourceError(f'{self.name}: geçerli JSON gelmedi; adresi kontrol edin.') from None


def empty_traffic(address):
    return {'address': address,
            'summary': {'requests': 0, 'tokens': 0, 'prompt': 0, 'completion': 0, 'cached': 0, 'cost': None,
                        'success_rate': None, 'latency_ms': None, 'fallbacks': 0, 'accounts': 0},
            'estimated': False, 'models': [], 'providers': [], 'accounts': [], 'daily': []}


def row(name, provider='', requests=0, prompt=0, completion=0, cached=0, cost=None, tokens=None,
        latency_ms=None, last_used=None):
    prompt, completion, cached = number(prompt) or 0, number(completion) or 0, number(cached) or 0
    total = number(tokens)
    return {'name': str(name or '?'), 'provider': str(provider or ''), 'requests': number(requests) or 0,
            'tokens': total if total is not None else prompt + completion, 'prompt': prompt,
            'completion': completion, 'cached': cached, 'cost': number(cost),
            'latency_ms': number(latency_ms), 'last_used': last_used if isinstance(last_used, str) else None}


def ranked(rows):
    return sorted(rows, key=lambda item: item['tokens'], reverse=True)


__all__ = ['Router', 'routers', 'Client', 'empty_traffic', 'row', 'ranked', 'SourceError', 'number', 'PERIOD_DAYS']
