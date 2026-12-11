"""Featherless.ai plan and prepaid credit balance, read with an API key.

Vendor docs (read 2026-12-11; the pages were read as fetched copies, the live fetch tool failed on them):
  https://featherless.ai/docs/api-reference-plan
    GET https://api.featherless.ai/v1/plan, "requires authentication with your API key"; one plan object:
    {"id": "feather_request_pricing", "name": "Pay-As-You-Go", "max_context_length": null, "max_model_size": null,
     "concurrency": 100, "api_access": true, "credits": "50.00"}; a Chat plan has "credits": null.
  https://featherless.ai/docs/api-reference-credits
    GET https://api.featherless.ai/credits/balance, "Authorization: Bearer"; the key must belong to an organization
    Admin (manage_billing), others get 403 organization_permission_denied. All amounts are strings; *_nano_usd are
    integers in billionths of a US dollar (exact), *_usd the same as decimals. {"balance_nano_usd", "balance_usd",
    "reserved_nano_usd", "reserved_usd", "available_nano_usd", "available_usd", "currency": "usd"}; available is
    the one to monitor.
UNVERIFIED: the unit of /v1/plan "credits" is not stated (shown as credits); with an Admin key the exact USD
balance from /credits/balance replaces it.
"""

from . import LimitError, Provider, Report, account, balance, bearer, request_json
from ._platforms import finite, obj, unexpected

BASE = 'https://api.featherless.ai'


def read(secret, options):
    options = options or {}
    headers = bearer((secret or '').strip())
    plan = obj(request_json(PROVIDER, 'GET', BASE + '/v1/plan', headers))
    name = plan.get('name')
    if name is not None and not isinstance(name, str):
        raise unexpected()
    credits = plan.get('credits')
    credits = None if credits is None else finite(credits, strings=True)
    if plan.get('credits') is not None and credits is None:
        raise unexpected()
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    row.plan = (name or '').strip()[:60]

    try:
        wallet = request_json(PROVIDER, 'GET', BASE + '/credits/balance', headers)
    except LimitError:               # 403 for non-Admin keys: not available, not an error
        wallet = None
    nano = finite(wallet.get('available_nano_usd'), strings=True) if isinstance(wallet, dict) else None
    if nano is not None:
        balance(row, 'Kullanılabilir bakiye', nano / 1e9, 'USD')
        reserved = finite(wallet.get('reserved_nano_usd'), strings=True)
        if reserved:
            balance(row, 'Ayrılmış (işlemde)', reserved / 1e9, 'USD')
    elif credits is not None:
        balance(row, 'Kredi', credits, 'credits')
    return Report([row])


PROVIDER = Provider(
    id='featherless', name='Featherless', kind='key', hosts=('api.featherless.ai',), read=read,
    key_hint='Create an API key in your Featherless account (featherless.ai); an organization Admin key also shows '
             'the exact USD balance.',
    verified=False,
    notes='Plan name and the Pay-As-You-Go credit balance; with an organization Admin key the available and '
          'reserved balance in USD.')
