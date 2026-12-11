"""Helicone (hosted): the organization's AI Gateway credit balance.

Checked against Helicone/helicone @9254d10 (paths under valhalla/jawn/src/ unless noted):
- Hosts: https://api.helicone.ai and https://eu.api.helicone.ai (docs/swagger.json "servers";
  docs/rest/request/post-v1requestquery-clickhouse.mdx:L395-396). The key goes to nothing else.
- Auth: Authorization: Bearer <Helicone API key> (docs/swagger.json securitySchemes.api_key). A
  key must carry permissions; GET routes need "r", so a read-only key works
  (middleware/auth.ts:L93-150). A failed authentication or a missing permission is HTTP 401
  (middleware/auth.ts:L232-310).
- GET /v1/credits/balance (controllers/public/creditsController.ts:L27-49) returns the Result
  envelope {data, error} (packages/common/result.ts:L79-85) with data {totalCreditsPurchased,
  balance}, both USD: the wallet's totalCredits and effectiveBalance in cents divided by 100
  (managers/creditsManager.ts:L69-83; managers/wallet/WalletManager.ts:L19-55). A failure there is
  HTTP 400 with {data: null, error}.
- No traffic: every /v1/metrics route is POST, none is GET (controllers/public/metricsController.ts:
  L78-452), and request queries are POST (requestController.ts:L114). GET /v1/credits/spend/breakdown
  exists (creditsController.ts:L94-131) but covers only credit-billed requests, per model, without
  request counts or days (creditsManager.ts:L37-60, L177-308), so it is not used. GET
  /v1/stripe/subscription/usage-stats and /subscription/free/usage (stripeController.ts:L196-207,
  L627-640) only count requests of the billing period or the last 30 days, so they are not used.
Never called: /v1/credits/totalSpend (its success path never resolves its promise,
creditsManager.ts:L125-145), /v1/credits/payments and every POST route.
"""

import time
from urllib.parse import urlsplit

from . import Client, Router, SourceError
from ._gateway import amount, pinned
from ..model import Account, Report, digest
from ..quota import balance

NAME = 'Helicone'
HOSTS = ('api.helicone.ai', 'eu.api.helicone.ai')


def _balance(url, token, timeout=10):
    address = pinned(NAME, url, HOSTS)
    client = Client(NAME, address, token, timeout=timeout)
    try:
        body = client.get('/v1/credits/balance')
    except SourceError as error:
        if getattr(error, 'status', None) == 401:
            raise SourceError(f'{NAME}: anahtar reddedildi ya da "r" (okuma) izni yok (HTTP 401).', status=401) from None
        raise
    data = body.get('data') if isinstance(body, dict) else None
    if not isinstance(data, dict) or body.get('error'):
        raise SourceError(f'{NAME}: beklenmeyen kredi yanıtı.')
    return client.address, data


def limits(url, token):
    """The credit balance left and everything bought, in USD."""
    address, data = _balance(url, token)
    host = urlsplit(address).hostname
    acct = Account(digest('helicone', host), NAME, 'AI Gateway credits', '', f'Helicone · {host}', int(time.time()))
    acct.origin = 'router'
    balance(acct, 'Balance', data.get('balance'), 'USD')
    balance(acct, 'Purchased', amount(data.get('totalCreditsPurchased')), 'USD')
    if not acct.extras.get('balances'):
        acct.note = 'Bakiye bilgisi yok'
    return Report(accounts=[acct])


def whoami(url, token):
    _, data = _balance(url, token, timeout=6)
    left = data.get('balance')
    if isinstance(left, bool) or not isinstance(left, (int, float)):
        raise SourceError(f'{NAME}: beklenmeyen kredi yanıtı.')
    return f'credits {left:.2f} USD'


ROUTER = Router(
    kind='helicone', name=NAME, port=443, whoami=whoami, traffic=None, limits=limits, verified=False,
    token_hint='A Helicone API key with read ("r") permission; address https://api.helicone.ai '
               '(or https://eu.api.helicone.ai).',
    notes='Shows only the AI Gateway credit balance, since Helicone’s request metrics are POST-only.',
    extra={'hosted': True, 'placeholder': 'https://api.helicone.ai'},
)
