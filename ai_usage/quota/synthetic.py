"""Synthetic (synthetic.new) subscription quotas, read with an API key.

Vendor docs https://dev.synthetic.new/docs/synthetic/quotas (read 2026-12-11):
  GET https://api.synthetic.new/v2/quotas with "Authorization: Bearer <key>"; "/quotas requests do not count
  against your subscription limits". The only example is {"subscription": {"limit": 135, "requests": 0,
  "renewsAt": "2025-09-21T14:36:14.288Z"}}; the page says the API is under development and may change.
CodexBar d4cbf1187d37fa947095c7ae920ceca71081dca0, Sources/CodexBarCore/Resources/Plugins/synthetic.js:
  :4-5,:16     same host and path, bearer key
  :155-158     legacy limits give percentRemaining / percentUsed as a fraction when <= 1, else 0-100
  :241-246     planWeeklyLimit always uses 0-100 percentage points
  :248-258     a counter object is limit + requests (used) when no percentage is given
  :278-289     maxCredits / remainingCredits are "$" strings, USD, for the weekly limit
  :311-326     the named limits live at the root or under "data": planWeeklyLimit (new plans; it replaces
               rollingFiveHourLimit and the retired "subscription" counter), rollingFiveHourLimit,
               weeklyTokenLimit, search.hourly
  :356         plan name from plan / planName at the root or under data
Tests/CodexBarTests/SyntheticProviderTests.swift (same commit):
  :21-31       subscription + search.hourly: the subscription counter is not shown
  :34-41       a response with only "subscription" keeps it
  :44-66       planWeeklyLimit {nextRegenAt, percentRemaining: 99.47981765714286, nextRegenPercent: 2}
  :87-100      rollingFiveHourLimit {percentRemaining: 0.75}, weeklyTokenLimit {percentRemaining: 0.98}
  :118-140     weeklyTokenLimit {percentRemaining: 98.0, maxCredits: "$36.00", remainingCredits: "$35.30"}

Not ported: CodexBar's generic key-guessing fallback (:28-97, :330-353).
UNVERIFIED: the named limits beyond "subscription" are not in the vendor docs (CodexBar only). The weekly limits
regenerate in steps (nextRegenAt / nextRegenPercent), so they have no single reset time and none is shown. The
length of the legacy "subscription" counter's window is not documented; it is shown without one.
"""

from . import Provider, Report, account, balance, bearer, request_json, window
from ._platforms import clamp_percent, finite, iso_utc, money_text, obj, unexpected

URL = 'https://api.synthetic.new/v2/quotas'


def _named(root, data, *path):
    """A named limit object at the root, else under data (CodexBar :311-326)."""
    for holder in (root, data):
        value = holder
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if isinstance(value, dict):
            return value
    return None


def _used(limit, points):
    """The used share (0-100) of one limit object, or None when it carries no usable number."""
    def scale(value):
        return value if points or value > 1 else value * 100

    used, left = finite(limit.get('percentUsed')), finite(limit.get('percentRemaining'))
    if used is not None:
        return clamp_percent(scale(used))
    if left is not None:
        return clamp_percent(100 - scale(left))
    cap, count = finite(limit.get('limit')), finite(limit.get('requests'))
    if cap and cap > 0 and count is not None and count >= 0:
        return clamp_percent(100 * count / cap)
    return None


def _scoped(item, scope):
    if item is not None:
        item.general, item.kind, item.scope = False, 'scoped' if item.minutes in (300, 10080) else '', scope
    return item


def read(secret, options):
    options = options or {}
    root = obj(request_json(PROVIDER, 'GET', URL, bearer((secret or '').strip())))
    data = root.get('data') if isinstance(root.get('data'), dict) else {}
    plan_weekly = _named(root, data, 'planWeeklyLimit')
    rolling = None if plan_weekly else _named(root, data, 'rollingFiveHourLimit')
    weekly = plan_weekly or _named(root, data, 'weeklyTokenLimit')
    search = _named(root, data, 'search', 'hourly')
    legacy = None if (plan_weekly or rolling or weekly or search) else _named(root, data, 'subscription')

    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    if rolling:
        used = _used(rolling, points=False)
        if used is not None:
            row.windows.append(window('5 saat', 300, iso_utc(rolling.get('renewsAt')), used=used))
    if weekly:
        used = _used(weekly, points=weekly is plan_weekly)
        if used is not None:
            row.windows.append(window('Haftalık', 10080, iso_utc(weekly.get('renewsAt')), used=used))
            if finite(weekly.get('nextRegenPercent')) is not None or weekly.get('nextRegenAt') is not None:
                row.note = 'Haftalık sınır tek seferde sıfırlanmaz, adım adım geri dolar.'
        left = money_text(weekly.get('remainingCredits'))
        if money_text(weekly.get('maxCredits')) is not None and left is not None:
            balance(row, 'Haftalık kredi kalan', max(0.0, left), 'USD')
    if search:
        used = _used(search, points=False)
        if used is not None:
            row.windows.append(_scoped(window('Arama · saatlik', 60, iso_utc(search.get('renewsAt')), used=used,
                                              general=False), 'Arama'))
    if legacy:
        used = _used(legacy, points=False)
        if used is not None:
            row.windows.append(window('İstek kotası', None, iso_utc(legacy.get('renewsAt')), used=used))
    if not row.windows:
        raise unexpected()
    plan = next((value.strip() for value in (holder.get(key) for holder in (root, data) for key in ('plan', 'planName'))
                 if isinstance(value, str) and value.strip()), '')
    row.plan = plan[:60]
    return Report([row])


PROVIDER = Provider(
    id='synthetic', name='Synthetic', kind='key', hosts=('api.synthetic.new',), read=read,
    key_hint='Copy your API key from the Synthetic dashboard (synthetic.new).',
    verified=False,
    notes='Weekly plan limit (or the legacy 5-hour and weekly limits), the hourly search quota and the weekly '
          'credit left in USD. The weekly limit refills in steps, so it has no single reset time. Reading the '
          'quotas does not count against them.')
