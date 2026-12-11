"""ZenMux subscription 5-hour and 7-day quotas, read with a ZenMux Management API key.

Vendor docs https://zenmux.ai/docs/api/platform/subscription-detail.html (read 2026-12-11):
  GET https://zenmux.ai/api/v1/management/subscription/detail, "Authorization: Bearer <ZENMUX_MANAGEMENT_API_KEY>";
  "This endpoint only accepts Management API Keys. Standard API Keys are not supported."
  {"success": true, "data": {"plan": {"tier": "ultra", "amount_usd": 200, "interval": "month",
   "expires_at": "2026-04-12T08:26:56.000Z"}, "currency": "usd", "account_status": "healthy",
   "quota_5_hour": {"usage_percentage": 0.0715, "resets_at": "2026-03-24T08:35:09.000Z", "max_flows": 800,
                    "used_flows": 57.2, "remaining_flows": 742.8, "used_value_usd": 1.88, "max_value_usd": 26.27, ...},
   "quota_7_day": {...same without remaining_resets}, "quota_monthly": {"max_flows", "max_value_usd"}}}
  usage_percentage: the consumed fraction 0-1; resets_at: ISO 8601, null before the window starts;
  account_status: healthy / monitored / abusive / suspended / banned. All windows are enforced at once.
CodexBar d4cbf1187d37fa947095c7ae920ceca71081dca0, Sources/CodexBarCore/Resources/Plugins/zenmux.js:16,:51-74
  reads the same fields (usage_percentage * 100 clamped).
Not read: the PAYG balance endpoint (CodexBar :78-92, opt-in there); quota_monthly carries no usage.
UNVERIFIED: the answer for an account without a subscription, and whether a standard (non-management) key gets
HTTP 401/403 (CodexBar :17 maps both to a rejected key) or a 200 with "success": false ("unexpected response").
"""

from . import Provider, Report, account, bearer, request_json, window
from ._platforms import clamp_percent, finite, iso_utc, obj, unexpected

URL = 'https://zenmux.ai/api/v1/management/subscription/detail'
STATUS = {'monitored': 'kullanım inceleniyor', 'abusive': 'kısıtlandı', 'suspended': 'askıya alındı',
          'banned': 'engellendi'}


def _quota(raw, label, minutes):
    quota = obj(raw)
    fraction = finite(quota.get('usage_percentage'))
    if fraction is None:
        raise unexpected()
    return window(label, minutes, iso_utc(quota.get('resets_at')), used=clamp_percent(100 * fraction))


def read(secret, options):
    options = options or {}
    root = obj(request_json(PROVIDER, 'GET', URL, bearer((secret or '').strip())))
    if root.get('success') is not True:
        raise unexpected()
    data = obj(root.get('data'))
    plan = obj(data.get('plan'))
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    for key, label, minutes in (('quota_5_hour', '5 saat', 300), ('quota_7_day', 'Haftalık', 10080)):
        item = _quota(data.get(key), label, minutes)
        if item is not None:
            row.windows.append(item)
    tier = plan.get('tier')
    row.plan = f'ZenMux {tier.strip().capitalize()}'[:40] if isinstance(tier, str) and tier.strip() else ''
    status = STATUS.get(data.get('account_status'))
    if status:
        row.note = f'Hesap durumu: {status}.'
    return Report([row])


PROVIDER = Provider(
    id='zenmux', name='ZenMux', kind='key', hosts=('zenmux.ai',), read=read,
    key_hint='Create a Management API key in the ZenMux Console; standard API keys are not accepted.',
    verified=False,
    notes='ZenMux subscription 5-hour and 7-day quotas and the plan tier. Needs a Management API key. An account '
          'without a subscription shows an "unexpected response" error. The pay-as-you-go balance is not read.',
    extra={'admin': True})
