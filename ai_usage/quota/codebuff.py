"""Codebuff credits and weekly limit, read with a Codebuff API key.

CodexBar fb5adb1a, Sources/CodexBarCore/Providers/Codebuff/:
  CodebuffSettingsReader.swift:15-19     base https://www.codebuff.com
  CodebuffUsageFetcher.swift:158-164     POST /api/v1/usage and GET /api/user/subscription
  CodebuffUsageFetcher.swift:175-225     usage: usage|used, quota|limit, remainingBalance|remaining, next_quota_reset,
                                         autoTopupEnabled; subscription: subscription.displayName|displayName|
                                         subscription.tier|tier|subscription.scheduledTier, email|user.email,
                                         rateLimit.{weeklyUsed|used, weeklyLimit|limit, weeklyResetsAt}
  CodebuffUsageFetcher.swift:243-285     bearer; usage body {"fingerprintId": ...}; the subscription call is optional
  CodebuffUsageFetcher.swift:304-357     numbers may be strings; dates ISO or epoch (s, or ms above 1e10)
  Shared/CreditUsage.swift:6-21          total = quota, else used + remaining; used = usage, else total - remaining
  CodebuffUsageSnapshot.swift:68-121     credit window (length unknown), weekly window (7 days), plan capitalised
This is the API-key reader (id 'codebuff'); the local CLI login is a separate reader ('codebuff_cli').
"""

import math

from . import LimitError, Provider, Report, account, balance, bearer, request_json, timestamp, window

BASE = 'https://www.codebuff.com'


def _float(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        value = float(value.strip() if isinstance(value, str) else value)
    except (ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and abs(value) < 2**53 else None


def _date(value):
    number = _float(value)
    if number is None:
        return timestamp(value.strip()) if isinstance(value, str) else None
    return timestamp(number / 1000 if number > 10_000_000_000 else number)


def _first(*values):
    return next((value for value in values if value is not None), None)


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def read(secret, options):
    options = options or {}
    headers = bearer((secret or '').strip())
    usage = request_json(PROVIDER, 'POST', BASE + '/api/v1/usage', headers, {'fingerprintId': 'ai-usage'})
    if not isinstance(usage, dict):
        raise LimitError('http', 'unexpected response')
    try:
        subscription = request_json(PROVIDER, 'GET', BASE + '/api/user/subscription', headers)
    except LimitError:
        subscription = None                     # optional, as in CodexBar
    subscription = subscription if isinstance(subscription, dict) else {}

    used = _first(_float(usage.get('usage')), _float(usage.get('used')))
    total = _first(_float(usage.get('quota')), _float(usage.get('limit')))
    left = _first(_float(usage.get('remainingBalance')), _float(usage.get('remaining')))
    if total is None and used is not None and left is not None:
        total = max(0.0, used + left)
    if used is None and total is not None and left is not None:
        used = max(0.0, total - left)

    plan_info = subscription.get('subscription') if isinstance(subscription.get('subscription'), dict) else {}
    rate = subscription.get('rateLimit') if isinstance(subscription.get('rateLimit'), dict) else {}
    tier = _first(_text(plan_info.get('displayName')), _text(subscription.get('displayName')),
                  _text(plan_info.get('tier')), _text(subscription.get('tier')), _text(plan_info.get('scheduledTier')))
    user = subscription.get('user') if isinstance(subscription.get('user'), dict) else {}
    email = _first(_text(subscription.get('email')), _text(user.get('email')))
    row = account(PROVIDER, options.get('label') or email or '', plan=tier.title() if tier else '',
                  key_parts=(options.get('id'),))

    if total and total > 0:
        item = window('Kredi kotası', None, _date(usage.get('next_quota_reset')),
                      used=min(100.0, 100.0 * max(0.0, used or 0.0) / total))
        if item is not None:
            row.windows.append(item)
    weekly_limit = _first(_float(rate.get('weeklyLimit')), _float(rate.get('limit')))
    if weekly_limit and weekly_limit > 0:
        weekly_used = max(0.0, _first(_float(rate.get('weeklyUsed')), _float(rate.get('used'))) or 0.0)
        item = window('Haftalık', 10080, _date(rate.get('weeklyResetsAt')),
                      used=min(100.0, 100.0 * weekly_used / weekly_limit))
        if item is not None:
            row.windows.append(item)
    if left is not None:
        balance(row, 'Kalan kredi', max(0.0, left), 'credits')
    if usage.get('autoTopupEnabled') is True or usage.get('auto_topup_enabled') is True:
        row.note = 'Otomatik yükleme açık.'
    if not row.windows and not row.extras.get('balances'):
        raise LimitError('http', 'unexpected response')
    return Report([row])


PROVIDER = Provider(
    id='codebuff', name='Codebuff', kind='key', hosts=('www.codebuff.com',), read=read,
    key_hint='Create an API key on codebuff.com in your profile settings.',
    verified=False,
    notes='Credit balance, credit quota (its length is not reported) and the weekly subscription limit. '
          'The usage call is a POST whose fingerprintId value is unverified.')
