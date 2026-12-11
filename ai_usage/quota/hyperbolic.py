"""Hyperbolic account credit balance, read with an API key.

Vendor docs (read 2026-12-11):
  https://hyperbolic.ai/docs/api-reference/balances/get-the-current-user-or-organization-accounts-balance
    GET /v2/customer/balance on https://api.hyperbolic.ai (production; https://api.hyperbolic.xyz is the legacy
    host of the same API, not used), "Authenticate with a Bearer API key (Authorization: Bearer <api-key>)".
    AccountBalance {balanceCents: number, maxOverdraftCents: number}, both required, "The authenticated account's
    credit balance."
  https://hyperbolic.ai/docs (Billing and Payments): credits are "always 1:1 with the dollar amount purchased";
    an organization key reads the organization's balance, a personal key the personal one.
  https://hyperbolic.ai/docs (Account management, API Keys): keys are created there; inference accepts only sk_live_
    keys.
UNVERIFIED: the endpoint page itself names no currency; cents of USD per the billing page.
"""

from . import Provider, Report, account, balance, bearer, request_json
from ._platforms import finite, obj, unexpected

URL = 'https://api.hyperbolic.ai/v2/customer/balance'


def read(secret, options):
    options = options or {}
    data = obj(request_json(PROVIDER, 'GET', URL, bearer((secret or '').strip())))
    cents = finite(data.get('balanceCents'))
    if cents is None:
        raise unexpected()
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    balance(row, 'Kredi bakiyesi', cents / 100, 'USD')
    overdraft = finite(data.get('maxOverdraftCents'))
    if overdraft and overdraft > 0:
        balance(row, 'Eksi bakiye sınırı', overdraft / 100, 'USD')
    if cents < 0:
        row.note = f'Bakiye eksi: {cents / 100:.2f} USD'
    return Report([row])


PROVIDER = Provider(
    id='hyperbolic', name='Hyperbolic', kind='key', hosts=('api.hyperbolic.ai',), read=read,
    key_hint='Create an API key (sk_live_...) under API Keys in your Hyperbolic account settings; an organization '
             "key shows the organization's balance.",
    verified=False,
    notes='Credit balance in USD (personal or organization, depending on the key) and the allowed overdraft.')
