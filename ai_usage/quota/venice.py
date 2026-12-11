"""Venice.ai API key balances (USD, DIEM, bundled credits), read with an API key.

Vendor docs https://docs.venice.ai/api-reference/endpoint/api_keys/rate_limits (read 2026-12-11, OpenAPI schema):
  GET https://api.venice.ai/api/v1/api_keys/rate_limits, bearer key.
  data.accessPermitted (bool): "Does the API key have access to consume the inference APIs?"
  data.apiTier {id (string, e.g. "paid"), isCharged (bool)}
  data.balances {USD (number): "The USD balance of the key", DIEM (number): "The Diem balance of the key",
                 BUNDLED_CREDITS (number): "remaining bundled credit balance, denominated in USD", zero when the
                 plan has none}
  data.rateLimits[] per-model RPM/RPD/TPM limits: not shown.
CodexBar d4cbf1187d37fa947095c7ae920ceca71081dca0, Sources/CodexBarCore/Resources/Plugins/venice.js:
  :16,:20-23  /api/v1/billing/balance needs an Admin key; inference keys read their balance from rate_limits
  :29-53      the same rate_limits endpoint and data.balances.DIEM / .USD, data.accessPermitted
UNVERIFIED: the schema marks no balance field as required; a missing one is skipped.
"""

from . import Provider, Report, account, balance, bearer, request_json
from ._platforms import finite, obj, unexpected

URL = 'https://api.venice.ai/api/v1/api_keys/rate_limits'


def read(secret, options):
    options = options or {}
    root = obj(request_json(PROVIDER, 'GET', URL, bearer((secret or '').strip())))
    data = obj(root.get('data'))
    balances = obj(data.get('balances'))
    permitted = data.get('accessPermitted')
    if permitted is not None and not isinstance(permitted, bool):
        raise unexpected()
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    usd, diem, bundled = (finite(balances.get(key)) for key in ('USD', 'DIEM', 'BUNDLED_CREDITS'))
    balance(row, 'USD bakiye', usd, 'USD')
    balance(row, 'DIEM bakiye', diem, 'DIEM')
    if bundled:
        balance(row, 'Paket kredisi', bundled, 'USD')
    if usd is None and diem is None and bundled is None:
        row.note = 'Bakiye bildirilmedi.'
    if permitted is False:
        row.note = 'Bu anahtar şu an çıkarım API’sini kullanamıyor (bakiye ya da limit bitmiş olabilir).'
    tier = data.get('apiTier')
    tier = tier.get('id') if isinstance(tier, dict) else None
    row.plan = tier.strip()[:40] if isinstance(tier, str) else ''
    return Report([row])


PROVIDER = Provider(
    id='venice', name='Venice', kind='key', hosts=('api.venice.ai',), read=read,
    key_hint='Create an API key in your Venice account (venice.ai); an inference-only key is enough.',
    verified=False,
    notes='USD, DIEM and bundled-credit balances of the key, and whether it may still call the API. '
          'Per-model rate limits are not shown.')
