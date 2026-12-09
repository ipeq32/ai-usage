"""Quota and balance readers for AI services other than Claude, Codex and the routers.

Each module in this package describes one service with a ``PROVIDER`` object (see
``Provider``). ``providers()`` finds them all; a module that fails to import is skipped.

Two kinds:

- 'key': the user pastes an API key in the settings. read(secret, options) -> Report.
- 'local': reads a login another program already stored on this machine (a CLI or an IDE).
  read(options) -> Report. These are off until the user turns them on, one by one.

Rules every reader follows. They are what makes it safe to hand it a credential:

1. Read-only. Never refresh a token, never write, move or copy a credential file or
   database. A token past its expiry is not used: raise ``LimitError('expired')``. The
   program that owns the login renews it.
2. Requests go only through ``request_json`` below. It refuses any host not in the
   provider's ``hosts``, plain HTTP, and redirects, so a token can only reach its own
   service.
3. Never put a credential in an exception, a note, a label or a return value. Only the
   account e-mail or name, if the service reports one, may be shown.
4. Only reads. An endpoint that changes anything (top-ups, refreshes, "force" or "reset"
   parameters) is never called, even when it would return fresher numbers.
5. ``detect()`` for local providers only checks that the credential file exists
   (``os.path.exists``). It never opens it: detection runs before the user opts in.

Shapes, built with the helpers below:

- A quota window is a ``Window`` with the share left (0-100), its length in minutes and its
  reset epoch. Use ``window()``. 300 (5 h) and 10080 (weekly) windows can drive the panel
  icon; monthly ones use 43200 and never do.
- A money or credit balance is listed in ``account.extras['balances']`` as
  {'label', 'amount', 'unit'} (``balance()``); there is no percentage to compare.
- Errors are ``LimitError(code, detail)``. Codes the interface explains: 'no_login',
  'expired', 'bad_credentials', 'http' (detail = status), 'network', 'rate_limited',
  'unsupported'.
"""

import importlib
import json
import os
import math
import pkgutil
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .. import net
from ..limits import USER_AGENT, LimitError, retry_after, used_window
from ..model import Account, Report, Window, digest, number, timestamp

MONTH = 43200


@dataclass
class Provider:
    id: str                          # e.g. 'zai'
    name: str                        # e.g. 'Z.ai'
    kind: str                        # 'key' | 'local'
    hosts: tuple                     # every host its requests may reach, exactly
    read: callable
    detect: callable = None          # local only: does the credential file exist
    options: tuple = ()              # extra settings, e.g. (('region', ('global', 'china')),) or ('team_id',)
    key_hint: str = ''               # where the user gets a key / which login is read
    verified: bool = False           # checked against the live service on a developer machine
    notes: str = ''                  # caveats for the README support table
    extra: dict = field(default_factory=dict)


def providers():
    """Every provider module in this package that imports cleanly, by id."""
    found = {}
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith('_'):
            continue
        try:
            module = importlib.import_module(f'{__name__}.{info.name}')
        except Exception:
            continue
        for value in vars(module).values():
            if isinstance(value, Provider):
                found[value.id] = value
    return found


# requests ---------------------------------------------------------------------------

_OPENER = net.opener()          # shared TLS context, redirects refused


def request_json(provider, method, url, headers=None, body=None, limit=4_000_000, timeout=15):
    """One JSON request to ``provider``'s own service. GET, or POST for services whose
    read-only queries are POSTs (GraphQL, RPC). Returns the decoded JSON (dict or list)."""
    parts = urlsplit(url)
    if parts.scheme != 'https' or parts.hostname not in provider.hosts or parts.username or parts.password:
        raise LimitError('unsupported', 'refused host')
    if method not in ('GET', 'POST'):
        raise LimitError('unsupported', 'method')
    data = None
    sent = {'User-Agent': USER_AGENT, 'Accept': 'application/json', **(headers or {})}
    if body is not None:
        data = json.dumps(body).encode()
        sent.setdefault('Content-Type', 'application/json')
    request = urllib.request.Request(url, data=data, headers=sent, method=method)
    # every failure is raised after its except block, so no exception chain (__context__)
    # carries the original error: http.client quotes an invalid header value, the token
    failure = None
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            raw = response.read(limit + 1)
    except urllib.error.HTTPError as error:
        code, wait = error.code, retry_after(error.headers)
        error.close()
        failure = (('bad_credentials', str(code)) if code in (401, 403) else ('http', '429', wait) if code == 429
                   else ('http', str(code), wait))
    except ValueError:
        failure = ('bad_credentials',)                   # an invalid header value: the token
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        failure = ('network', str(getattr(error, 'reason', error))[:120])
    if failure:
        raise LimitError(*failure)
    if len(raw) > limit:
        raise LimitError('http', 'too large')
    try:
        return json.loads(raw)
    except ValueError:
        failure = ('http', 'invalid JSON')
    raise LimitError(*failure)


def bearer(token):
    if not token or any(ord(char) < 33 for char in token):
        raise LimitError('bad_credentials')
    return {'Authorization': 'Bearer ' + token}


# results ----------------------------------------------------------------------------


def account(provider, name='', plan='', key_parts=(), source=''):
    """An account row for ``provider``. ``key_parts`` must tell this account apart from
    other accounts of the same provider (a connection id, the login's e-mail); never pass
    a credential."""
    row = Account(digest('quota', provider.id, *key_parts), provider.name, name or provider.name, '',
                  source or ('API anahtarı' if provider.kind == 'key' else 'Yerel oturum'), int(time.time()),
                  agent=provider.id, plan=plan)
    row.origin = 'api' if provider.kind == 'key' else 'local'
    return row


def window(label, minutes, reset=None, used=None, left=None, scope='', general=True):
    """A quota window from a used or a remaining percentage (0-100). Monthly and other long
    windows are never ``general``: they must not drive the 5-hour/weekly icon."""
    if minutes not in (300, 10080):
        general = False
    if used is None and left is not None:
        left = number(left)
        used = None if left is None else 100 - left
    # a 5-hour or weekly window that is not the plan's own (a model, a key cap) keeps its label
    kind = ('session' if minutes == 300 else 'weekly' if minutes == 10080 else '') if general else \
        ('scoped' if minutes in (300, 10080) else '')
    return used_window(label, minutes, used, reset, kind, scope=scope, general=general)


def fraction_window(label, minutes, used_amount, limit_amount, reset=None, scope=''):
    """A window from used and limit amounts (requests, credits, cents)."""
    used_amount, limit_amount = number(used_amount), number(limit_amount)
    if used_amount is None or not limit_amount:
        return None
    return window(label, minutes, reset, used=min(100.0, 100.0 * used_amount / limit_amount), scope=scope)


def balance(row, label, amount, unit):
    """Money or credits; a negative amount (a debt, an overdraft) is shown as it is."""
    amount = _signed(amount) if not isinstance(amount, str) else _decimal(amount)
    if amount is None:
        return
    row.extras.setdefault('balances', []).append({'label': label, 'amount': round(amount, 4), 'unit': unit})


def _decimal(text):
    try:
        value = float(text)
    except ValueError:
        return None
    return _signed(value)


def _signed(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:          # a JSON integer beyond float range
        return None


def home_path(*parts):
    return os.path.join(os.path.expanduser('~'), *parts)


__all__ = ['Provider', 'providers', 'request_json', 'bearer', 'account', 'window', 'fraction_window', 'balance',
           'home_path', 'LimitError', 'Report', 'Window', 'number', 'timestamp', 'MONTH']
