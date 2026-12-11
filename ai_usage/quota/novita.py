"""Novita AI account balance, read with an API key.

Vendor docs https://docs.novita.ai/api-reference/basic-get-user-balance (read 2026-12-11):
  GET https://api.novita.ai/openapi/v1/billing/balance/detail, "Authorization: Bearer {{API Key}}".
  200: {"availableBalance": "1000000", "cashBalance": "800000", "creditLimit": "200000", "pendingCharges": "0",
  "outstandingInvoices": "0"}: strings, every amount in 1/10000 USD ("10000 = $1.00").
  availableBalance "The user's credit balance"; cashBalance "The remaining balance of your top-up"; creditLimit
  "the maximum amount you can owe"; outstandingInvoices "The amount you currently owe"; pendingCharges
  "Currently defaults to 0".
"""

from . import Provider, Report, account, balance, bearer, request_json
from ._platforms import finite, obj, unexpected

URL = 'https://api.novita.ai/openapi/v1/billing/balance/detail'
SCALE = 10000                # 1/10000 USD


def _usd(data, key, required=False):
    value = data.get(key)
    if value is None and not required:
        return None
    amount = finite(value, strings=True) if isinstance(value, (str, int, float)) else None
    if amount is None:
        raise unexpected()
    return amount / SCALE


def read(secret, options):
    options = options or {}
    data = obj(request_json(PROVIDER, 'GET', URL, bearer((secret or '').strip())))
    available = _usd(data, 'availableBalance', required=True)
    cash, credit, owed = _usd(data, 'cashBalance'), _usd(data, 'creditLimit'), _usd(data, 'outstandingInvoices')
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    balance(row, 'Kullanılabilir bakiye', available, 'USD')
    if cash is not None:
        balance(row, 'Yüklenen bakiye', cash, 'USD')
    if credit:
        balance(row, 'Kredi limiti', credit, 'USD')
    if owed:
        balance(row, 'Ödenmemiş fatura', owed, 'USD')
    return Report([row])


PROVIDER = Provider(
    id='novita', name='Novita AI', kind='key', hosts=('api.novita.ai',), read=read,
    key_hint='Create an API key in your Novita AI account (novita.ai).',
    verified=False,
    notes='Available balance, top-up balance, credit limit and outstanding invoices, in USD; no quota windows.')
