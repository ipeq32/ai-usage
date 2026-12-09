"""Factory (Droid) billing limits, read with a Factory API key (fk-...).

CodexBar fb5adb1a, Sources/CodexBarCore/Providers/Factory/:
  FactoryStatusProbe+APIKey.swift:5-16   the API key is sent as a bearer token
  FactoryStatusProbe.swift:35,:1059-1096 GET https://api.factory.ai/api/billing/limits with Origin
                                         https://app.factory.ai, Referer and x-factory-client: web-app
  FactoryStatusProbe.swift:204-311       {usesTokenRateLimitsBilling, limits.{standard, core}.{fiveHour, weekly,
                                         monthly}.{usedPercent (USED, 0-100), windowEnd (s, ms or ISO),
                                         secondsRemaining}, extraUsageBalanceCents}; an expired window reads 0 %
  FactoryStatusProbe.swift:469-529       5 h / 7 day / monthly windows; core pool only when it has data;
                                         extra usage balance = cents / 100 USD
  FactoryStatusProbe.swift:138-179,:1098-1151,:1431-1457  GET /api/app/auth/me: organization.subscription.
                                         {factoryTier, orbSubscription.plan.name}, userProfile.id
  FactoryStatusProbe.swift:181-202,:531-576,:1153-1182,:1402-1429  legacy GET /api/organization/subscription/usage
                                         ?useCache=true&userId=: usage.{standard, premium}.{userTokens,
                                         totalAllowance, usedRatio}, startDate/endDate (ms)
Not ported: the WorkOS/cookie paths and the second (app.factory.ai) base URL.
"""

import math
import time
from urllib.parse import quote

from . import MONTH, LimitError, Provider, Report, account, balance, bearer, request_json, timestamp, window

BASE = 'https://api.factory.ai'
UNLIMITED = 1_000_000_000_000


def _float(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except OverflowError:           # a JSON integer too large for a float
        return None
    return value if math.isfinite(value) and abs(value) < 2**53 else None


def _date(value):
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return timestamp(value)
    return timestamp(value)


def _billing_window(entry, now):
    """(used %, reset) for one billing window, or None."""
    if not isinstance(entry, dict):
        return None
    used = _float(entry.get('usedPercent'))
    if used is None:
        return None
    seconds = _float(entry.get('secondsRemaining'))
    end = _date(entry.get('windowEnd')) if entry.get('windowEnd') is not None else None
    if seconds is not None and seconds > 0:
        reset = int(now + seconds)
    else:
        reset = end if end and end > now else None
    if reset is None and entry.get('windowEnd') is not None and seconds is None:
        used = 0.0          # Factory leaves stale values after a window ends; its web UI shows it as reset
    return max(0.0, min(100.0, used)), reset


def _has_data(pool):
    return any(isinstance(entry, dict) and ((_float(entry.get('usedPercent')) or 0) > 0
                                            or entry.get('windowEnd') is not None
                                            or entry.get('secondsRemaining') is not None)
               for entry in (pool.get(key) for key in ('fiveHour', 'weekly', 'monthly')))


def _legacy_percent(entry):
    """The legacy used share: usedRatio (0-1) first, then tokens / allowance."""
    if not isinstance(entry, dict):
        return None
    used, allowance, ratio = (_float(entry.get(key)) for key in ('userTokens', 'totalAllowance', 'usedRatio'))
    used, allowance = used or 0.0, allowance or 0.0
    reliable = 0 < allowance <= UNLIMITED
    if ratio is not None and not (ratio == 0 and used > 0 and reliable):
        if -0.001 <= ratio <= 1.001:
            return max(0.0, min(100.0, ratio * 100))
        if not reliable and -0.1 <= ratio <= 100.1:
            return max(0.0, min(100.0, ratio))
    if reliable:
        return min(100.0, 100.0 * used / allowance)
    return None             # unlimited or unknown allowance: no honest percentage


def _get(path, headers, optional=False):
    try:
        return request_json(PROVIDER, 'GET', BASE + path, headers)
    except LimitError as error:
        if optional and error.code == 'http':
            return None
        raise


def read(secret, options):
    options = options or {}
    headers = {**bearer((secret or '').strip()), 'Origin': 'https://app.factory.ai',
               'Referer': 'https://app.factory.ai/', 'x-factory-client': 'web-app'}
    auth = _get('/api/app/auth/me', headers, optional=True)
    auth = auth if isinstance(auth, dict) else {}
    organization = auth.get('organization') if isinstance(auth.get('organization'), dict) else {}
    subscription = organization.get('subscription') if isinstance(organization.get('subscription'), dict) else {}
    orb = subscription.get('orbSubscription') if isinstance(subscription.get('orbSubscription'), dict) else {}
    plan_info = orb.get('plan') if isinstance(orb.get('plan'), dict) else {}
    parts = []
    tier, plan = subscription.get('factoryTier'), plan_info.get('name')
    if isinstance(tier, str) and tier.strip():
        parts.append('Factory ' + tier.strip().capitalize())
    if isinstance(plan, str) and plan.strip() and 'factory' not in plan.lower():
        parts.append(plan.strip())
    row = account(PROVIDER, options.get('label') or '', plan=' - '.join(parts), key_parts=(options.get('id'),))
    now = time.time()

    limits = _get('/api/billing/limits', headers, optional=True)
    pools = limits.get('limits') if isinstance(limits, dict) and limits.get('usesTokenRateLimitsBilling') is True else None
    standard = pools.get('standard') if isinstance(pools, dict) else None
    if isinstance(standard, dict):
        for key, label, minutes in (('fiveHour', '5 saat', 300), ('weekly', 'Haftalık', 10080), ('monthly', 'Aylık', MONTH)):
            reading = _billing_window(standard.get(key), now)
            item = reading and window(label, minutes, reading[1], used=reading[0])
            if item:
                row.windows.append(item)
        core = pools.get('core')
        if isinstance(core, dict) and _has_data(core):
            for key, label, minutes in (('fiveHour', 'Core · 5 saat', 300), ('weekly', 'Core · haftalık', 10080),
                                        ('monthly', 'Core · aylık', MONTH)):
                reading = _billing_window(core.get(key), now)
                item = reading and window(label, minutes, reading[1], used=reading[0], general=False, scope='Core')
                if item:
                    item.kind = 'scoped'
                    row.windows.append(item)
        cents = limits.get('extraUsageBalanceCents')
        if isinstance(cents, int) and not isinstance(cents, bool) and abs(cents) < 2**53:
            balance(row, 'Ek kullanım bakiyesi', cents / 100, 'USD')
    else:
        profile = auth.get('userProfile') if isinstance(auth.get('userProfile'), dict) else {}
        user = profile.get('id')
        query = '?useCache=true' + (f'&userId={quote(user.strip(), safe="")}' if isinstance(user, str) and user.strip() else '')
        payload = _get('/api/organization/subscription/usage' + query, headers)
        usage = payload.get('usage') if isinstance(payload, dict) else None
        if not isinstance(usage, dict):
            raise LimitError('http', 'unexpected response')
        start, end = _date(usage.get('startDate')), _date(usage.get('endDate'))
        minutes = None
        if start and end and end > start:
            minutes = (end - start) // 60
            minutes = MONTH if 27 * 1440 <= minutes <= 32 * 1440 else minutes
        for key, label in (('standard', 'Standart'), ('premium', 'Premium')):
            percent = _legacy_percent(usage.get(key))
            item = percent is not None and window(label, minutes, end, used=percent, general=False, scope=label)
            if item:
                if item.minutes in (300, 10080):
                    item.kind = 'scoped'
                row.windows.append(item)
    if not row.windows and not row.extras.get('balances'):
        raise LimitError('http', 'unexpected response')
    return Report([row])


PROVIDER = Provider(
    id='factory', name='Factory', kind='key', hosts=('api.factory.ai',), read=read,
    key_hint='Create an API key (fk-...) in the Factory app under Settings, API Keys.',
    verified=False,
    notes='5-hour, weekly and monthly Droid billing windows, the Core pool when present, and the extra usage '
          'balance; older plans fall back to the token allowance. Web-app headers are copied from CodexBar.')
