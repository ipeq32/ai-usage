"""Requesty API key monthly spend and limit, plus the organization balance for keys allowed to read it.

Vendor docs (read 2026-12-11):
  https://docs.requesty.ai/api-reference/endpoint/manage-apikey/manage-api-key-get
    GET https://api-v2.requesty.ai/v1/manage/apikey/{id}, BearerAuth; "Use self as the ID to query the calling API
    key. An API key can query about itself, or about other keys in the same organization if it has manage read
    permissions." ApiKeyInfoResponse (all required but group): id, name, logging, monthly_spend (decimal) "The
    amount spent by this API key in the current month", monthly_limit (decimal) "The monthly spending limit for this
    API key (0 means unlimited)", permissions {manage, completions: none / read / write}, created_at.
  https://docs.requesty.ai/api-reference/endpoint/manage-org-get
    GET https://api-v2.requesty.ai/v1/manage/org: GetOrgResponse {name, balance (decimal) "Balance of the
    organization"}.
  https://docs.requesty.ai/api-reference/management-apis: management endpoints take "an admin API key, which is an
    API key with manage permissions"; the org call is only made when the key reports manage read or write.
UNVERIFIED: no page names a currency (shown as USD); whether manage "read" is enough for /manage/org; "current
month" is not said to be a calendar month, so the key limit window has no reset time.
"""

from . import MONTH, LimitError, Provider, Report, account, balance, bearer, fraction_window, request_json
from ._platforms import finite, obj, unexpected

BASE = 'https://api-v2.requesty.ai/v1/manage'


def read(secret, options):
    options = options or {}
    headers = bearer((secret or '').strip())
    key = obj(request_json(PROVIDER, 'GET', BASE + '/apikey/self', headers))
    spend, cap = finite(key.get('monthly_spend')), finite(key.get('monthly_limit'))
    if spend is None or cap is None:
        raise unexpected()
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    row.extras['spend'] = [{'label': 'Bu ay', 'amount': round(max(0.0, spend), 4), 'unit': 'USD'}]
    if cap > 0:
        item = fraction_window('Anahtar aylık limiti', MONTH, max(0.0, spend), cap)
        if item is not None:
            item.scope = 'API anahtarı'
            row.windows.append(item)
        balance(row, 'Anahtar limitinden kalan', max(0.0, cap - spend), 'USD')
    permissions = key.get('permissions')
    if isinstance(permissions, dict) and permissions.get('manage') in ('read', 'write'):
        try:
            org = request_json(PROVIDER, 'GET', BASE + '/org', headers)
        except LimitError:            # optional
            org = None
        amount = finite(org.get('balance')) if isinstance(org, dict) else None
        if amount is not None:
            balance(row, 'Organizasyon bakiyesi', amount, 'USD')
    return Report([row])


PROVIDER = Provider(
    id='requesty', name='Requesty', kind='key', hosts=('api-v2.requesty.ai',), read=read,
    key_hint='Create an API key in the Requesty dashboard (requesty.ai); with manage read permission it also shows '
             'the organization balance.',
    verified=False,
    notes="This month's spend and monthly limit of the key; the organization balance when the key has manage read "
          'permission. Amounts assumed USD.')
