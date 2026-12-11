"""Chutes subscription caps (4-hour and monthly) and account balance, read with an API key.

chutes-api 3b5609f42f84e29dea374382ef1fa95b0fda329c (github.com/chutesai/chutes-api, the server itself):
  api/main.py:156                  the user router is mounted at /users
  api/user/service.py:112-135      "Authorization: Bearer <key>": a cpk_ API key is checked by get_and_check_api_key
  api/api_key/util.py:132-177      which verifies the key and then its scopes (has_access): a key limited to
                                   certain objects may get 401/403 on /users/me routes
  api/user/router.py:1340-1349     GET /users/me/subscription_usage -> _get_subscription_usage
  api/user/router.py:1221-1337     {"subscription": false} without a plan; else {"subscription": true, "custom",
                                   "monthly_price", "anchor_date", "effective_date", "updated_at",
                                   "four_hour": {usage, cap, remaining, reset_at},
                                   "monthly": {usage, cap, remaining, reset_at} or {"uncapped": true} (custom plans)}
  api/config/__init__.py:713-726   monthly_price is USD; caps are derived from it, so usage/cap are USD too
  api/invocation/util.py:51-59,97-110  period boundaries are UTC-aware datetimes (isoformat with +00:00)
  api/user/router.py:2208-2242     GET /users/me -> SelfResponse with balance = effective_balance
  api/user/schemas.py:87-88        "Balance in USD"
CodexBar d4cbf1187d37fa947095c7ae920ceca71081dca0, Sources/CodexBarCore/Resources/Plugins/chutes.js:
  :374-376    default host https://api.chutes.ai and the /users/me/subscription_usage path
Not ported: CodexBar's /users/me/quotas -> /users/me/quota_usage/{id} fan-out (one request per quota).
/users/me also returns hotkey, coldkey and payment address; only "balance" is read.
UNVERIFIED: which scope a restricted key needs for /users/me/*; an unrestricted key is assumed.
"""

from . import MONTH, LimitError, Provider, Report, account, balance, bearer, fraction_window, request_json
from ._platforms import finite, iso_utc, obj, unexpected

BASE = 'https://api.chutes.ai/users/me'


def _cap(raw, label, minutes):
    """A window from one {usage, cap, reset_at} block; None when it has no usable cap."""
    if not isinstance(raw, dict):
        return None
    usage, cap = finite(raw.get('usage')), finite(raw.get('cap'))
    if usage is None or cap is None or cap <= 0:
        return None
    return fraction_window(label, minutes, max(0.0, usage), cap, iso_utc(raw.get('reset_at')))


def read(secret, options):
    options = options or {}
    headers = bearer((secret or '').strip())
    usage = obj(request_json(PROVIDER, 'GET', f'{BASE}/subscription_usage', headers))
    active = usage.get('subscription')
    if not isinstance(active, bool):
        raise unexpected()
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    if active:
        price = finite(usage.get('monthly_price'))
        if price is not None and price > 0:
            row.plan = f'{price:g} USD/ay'
        four_hour = _cap(usage.get('four_hour'), '4 saat', 240)
        if four_hour is None:
            raise unexpected()
        row.windows.append(four_hour)
        monthly = usage.get('monthly')
        if isinstance(monthly, dict) and monthly.get('uncapped') is True:
            row.note = 'Özel abonelik: aylık sınır yok, yalnızca 4 saatlik sınır.'
        else:
            item = _cap(monthly, 'Aylık', MONTH)
            if item is not None:
                row.windows.append(item)
    else:
        row.note = 'Bu hesapta abonelik yok.'

    try:
        me = request_json(PROVIDER, 'GET', BASE, headers)
    except LimitError:              # optional: the subscription answer stands on its own
        me = None
    amount = finite(me.get('balance')) if isinstance(me, dict) else None
    if amount is not None:
        balance(row, 'Bakiye', amount, 'USD')
    return Report([row])


PROVIDER = Provider(
    id='chutes', name='Chutes', kind='key', hosts=('api.chutes.ai',), read=read,
    key_hint='Create an unrestricted API key (cpk_...) in your chutes.ai account.',
    verified=False,
    notes='Subscription spend caps (4-hour window and monthly, in USD terms) and the account balance in USD. '
          'The 4-hour window never drives the panel icon.')
