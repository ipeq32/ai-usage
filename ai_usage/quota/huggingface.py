"""Hugging Face credits balance (included monthly, purchased and granted credits), read with an access token.

Vendor docs, read 2026-12-11:
  https://huggingface.co/.well-known/openapi.json ("Hub API Endpoints", server https://huggingface.co; rendered at
      https://huggingface.co/spaces/huggingface/openapi, which the Inference Providers pricing page links to);
      global security bearerAuth.
      GET /api/settings/billing/credits: "Get the user's credits balance, with each purchased, granted and monthly
      included balance and its expiry date". GET /api/organizations/{name}/billing/credits: the same for an org.
      200 schema (both): {balanceUsd (number, "Total credits balance, in USD"), billingMode ("postpaid" |
      "prepaid"; "prepaid accounts can only use their credits, postpaid ones are billed for usage beyond them"),
      balances[{name?, type ("included" | "purchased" | "granted"), balanceUsd (number), expiresAt?
      (date-time)}]}; required balanceUsd, billingMode, balances.
  https://huggingface.co/docs/inference-providers/pricing.md
      PRO users and Team/Enterprise organizations get monthly credits; organization billing data needs "a token
      with permission to read the organization's billing".
Not used: /api/settings/billing/usage-v2 and the organization usage endpoints: their 200 responses have no schema
in the OpenAPI document, so the fields cannot be cited.
UNVERIFIED: which fine-grained token permission the user endpoint needs (the token docs name none for billing).
"""

from urllib.parse import quote

from . import LimitError, Provider, Report, account, balance, bearer, request_json
from . import _spend

BASE = 'https://huggingface.co/api'
KINDS = {'included': 'Aylık dahil kredi', 'purchased': 'Satın alınan kredi', 'granted': 'Hediye kredi'}
MODES = {'prepaid': 'Ön ödemeli', 'postpaid': 'Sonradan ödemeli'}


def read(secret, options):
    options = options or {}
    org = options.get('organization')
    org = org.strip() if isinstance(org, str) else ''
    if org and ('/' in org or org in ('.', '..')):
        raise LimitError('unsupported', 'organization')
    url = f'{BASE}/organizations/{quote(org, safe="")}/billing/credits' if org else f'{BASE}/settings/billing/credits'
    answer = request_json(PROVIDER, 'GET', url, bearer((secret or '').strip()))
    if not isinstance(answer, dict) or not isinstance(answer.get('balances'), list):
        raise LimitError('http', 'unexpected response')
    total = _spend.money(answer.get('balanceUsd'))
    if total is None or isinstance(answer.get('balanceUsd'), str):
        raise LimitError('http', 'unexpected response')
    parts = []
    for item in answer['balances']:
        amount = _spend.money(item.get('balanceUsd')) if isinstance(item, dict) else None
        kind = item.get('type') if isinstance(item, dict) else None
        if amount is None or isinstance(item.get('balanceUsd'), str) or not isinstance(kind, str) or kind not in KINDS:
            raise LimitError('http', 'unexpected response')
        name = item.get('name')
        label = KINDS[kind] + (f' · {name.strip()[:40]}' if isinstance(name, str) and name.strip() else '')
        parts.append((label, amount))
    row = account(PROVIDER, options.get('label') or org, key_parts=(options.get('id'),))
    mode = answer.get('billingMode')
    row.plan = MODES.get(mode, '') if isinstance(mode, str) else ''
    balance(row, 'Kredi bakiyesi', total, 'USD')
    for label, amount in parts:
        if amount:
            balance(row, label, amount, 'USD')
    return Report([row])


PROVIDER = Provider(
    id='huggingface', name='Hugging Face', kind='key', hosts=('huggingface.co',), read=read,
    options=('organization',),
    key_hint='Create an access token at huggingface.co/settings/tokens (a fine-grained token with as few permissions '
             "as possible). For an organization's credits, enter its name and use a token allowed to read its billing.",
    verified=False,
    notes="Credit balance in USD with its included-monthly, purchased and granted parts, for the user or an "
          'organization. No spend or quota windows (the usage endpoints have no documented response).')
