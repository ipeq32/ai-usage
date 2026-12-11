"""agentgateway (agentgateway/agentgateway): the budgets configured per API key, from the admin UI.

Checked against agentgateway/agentgateway @8e37da1 (paths under crates/agentgateway/src/):
- The admin listener is localhost:15000 unless ADMIN_ADDR/adminAddr says otherwise
  (config.rs:L396-402). It always serves the API routes; ADMIN_UI_ENABLED only swaps the
  static UI files (management/admin.rs:L120-159). The admin router adds no authentication of
  its own, only CORS (management/admin.rs:L196-217), so no key is sent, even a typed one.
- GET /api/budgets/status (ui.rs:L125, handler L1320-1337; http/budget/status.rs:L5-121) returns
  a point-in-time snapshot, camelCase: {observedAt (ms), budgets: [{apiKeyName, name,
  limit{unit: "USD" | "Tokens", amount}, usage{used, remaining, exceeded}, window{start (ms),
  end (ms or null for a budget that never resets), durationMs, expired}, onBudgetExceeded:
  "Audit" | "Block", updatedAt}]}. Amounts are decimal strings (http/budget/status.rs:L35-70,
  L84-121; http/budget/mod.rs:L211-222, L248-252). An expired window reports zero usage.
- No traffic: request-log analytics are POST only (POST /api/logs/analytics/summary, ui.rs:L121).
Never called: anything else on the admin listener, which also serves config writes
(ui.rs:L101-114) and POST /quitquitquit (management/admin.rs:L202).
UNVERIFIED: an admin UI published through a gateway route behind OIDC or JWT needs a browser
session; that setup is not supported.
"""

import time
from urllib.parse import urlsplit

from . import Client, Router, SourceError
from ._gateway import amount
from ..model import Account, Report, digest, timestamp
from ..quota import balance, window

NAME = 'agentgateway'
PATH = '/api/budgets/status'


def _status(url, token, timeout=10):
    client = Client(NAME, url, '', timeout=timeout)      # the admin UI takes no key: a typed one is never sent
    body = client.get(PATH)
    budgets = body.get('budgets') if isinstance(body, dict) else None
    if not isinstance(budgets, list):
        raise SourceError(f'{NAME}: beklenmeyen bütçe yanıtı; adresin yönetim adresi (varsayılan 15000) olduğunu '
                          've sürümü kontrol edin.')
    return client.address, body, [item for item in budgets if isinstance(item, dict)]


def _part(item, key):
    value = item.get(key)
    return value if isinstance(value, dict) else {}


def limits(url, token):
    """One account per API key name; each budget is a window, and USD budgets also show their amounts."""
    address, body, budgets = _status(url, token)
    seen = timestamp(body.get('observedAt')) or int(time.time())
    accounts = {}
    for item in budgets:
        key = str(item.get('apiKeyName') or '?')
        acct = accounts.get(key)
        if acct is None:
            acct = Account(digest('agentgateway', address, key), NAME, key, '',
                           f'agentgateway · {urlsplit(address).netloc}', seen)
            acct.origin = 'router'
            accounts[key] = acct
        name = str(item.get('name') or 'budget')
        limit, usage, span = _part(item, 'limit'), _part(item, 'usage'), _part(item, 'window')
        cap, used = amount(limit.get('amount')), amount(usage.get('used'))
        unit = 'USD' if limit.get('unit') == 'USD' else 'tokens'
        duration = amount(span.get('durationMs'))
        if cap and used is not None:
            # a budget, not a subscription window: kept out of the 5-hour/weekly icon
            found = window(name, int(duration // 60000) if duration and duration >= 60000 else None,
                           span.get('end'), used=min(100.0, 100.0 * used / cap), scope=name, general=False)
            if found:
                acct.windows.append(found)
        if unit == 'USD':
            balance(acct, f'{name} left', amount(usage.get('remaining')), 'USD')
        if usage.get('exceeded') is True:
            acct.extras['limit_reached'] = True
            if item.get('onBudgetExceeded') == 'Block':
                acct.note = f'{name}: bütçe doldu, istekler engelleniyor'
    for acct in accounts.values():
        if not acct.windows and not acct.note:
            acct.note = 'Bütçe bilgisi yok'
    return Report(accounts=list(accounts.values()))


def whoami(url, token):
    _, _, budgets = _status(url, token, timeout=6)
    keys = {str(item.get('apiKeyName') or '?') for item in budgets}
    return f'{len(budgets)} budgets for {len(keys)} API keys'


ROUTER = Router(
    kind='agentgateway', name=NAME, port=15000, whoami=whoami, traffic=None, limits=limits, verified=False,
    token_hint='No key: enter the admin address (http://localhost:15000 by default) and leave the key empty.',
    notes='Shows only the budgets configured per API key, since agentgateway’s traffic analytics are POST-only.',
)
