"""Amp (ampcode.com) free tier, subscription and credits, read with an Amp API key.

CodexBar fb5adb1a, Sources/CodexBarCore/Providers/Amp/:
  AmpUsageFetcher.swift:104,:246-257  POST https://ampcode.com/api/internal?userDisplayBalanceInfo, bearer,
                                      body {"method": "userDisplayBalanceInfo", "params": {}}
  AmpUsageFetcher.swift:281-300,:413-426  {ok, result.displayText, error.{code, message}}; "auth-required" = bad key
  AmpUsageParser.swift:20-168         the display text is free text; every regex below is ported from here:
                                      identity, "Amp Free: $X / $Y remaining (replenishes +$Z/hour)" (X = REMAINING),
                                      "Amp Free: N% remaining today (resets daily)", the Tier line (agent dollars
                                      remaining of limit, optional period and orb hours), the older Subscription
                                      lines (percentages REMAINING), individual credits, workspaces, enterprise
  AmpUsageParser.swift:170-195        period dates are UTC days; "in N months" adds calendar months
  AmpUsageSnapshot.swift:94-218       free window length = quota / hourly rate; reset = now + used / rate, or the
                                      next 20:00 America/New_York for the daily form; subscription windows run from
                                      the period start, a legacy subscription is a calendar month
  Sources/CodexBarCore/TextParsing.swift:5-11  ANSI escape stripping
"""

import calendar
import math
import re
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import MONTH, LimitError, Provider, Report, account, balance, bearer, request_json, window

URL = 'https://ampcode.com/api/internal?userDisplayBalanceInfo'
ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
AMOUNT = r'([0-9][0-9,]*(?:\.[0-9]+)?)'
IDENTITY = re.compile(r'(?im)^\s*Signed in as\s+([^\s(]+)(?:\s+\(([^\r\n)]+)\))?\s*$')
FREE = re.compile(r'(?im)^\s*Amp Free:\s*\$?' + AMOUNT + r'\s*/\s*\$?' + AMOUNT
                  + r'\s+remaining(?:\s*\(replenishes\s*\+\$?' + AMOUNT + r'\s*/\s*hour\))?')
FREE_PERCENT = re.compile(r'(?im)^\s*Amp Free:\s*' + AMOUNT
                          + r'\s*%\s+remaining(?:\s+today)?(?:\s*(\(resets\s+daily\)))?')
_SUFFIX = (r'\s*' + AMOUNT + r'\s*%\s+other\s+usage\s+and\s+' + AMOUNT
           + r'\s*%\s+orb\s+usage\s+remaining\s*-\s*resets\s+upon\s+renewal\s+in\s+'
           + r'([0-9][0-9,]*)\s+(days?|months?)(?:\s+-\s+https?://\S+)?\s*$')
SUBSCRIPTION = (re.compile(r'(?im)^\s*Subscription\s+(.+?):' + _SUFFIX),
                re.compile(r'(?im)^\s*Amp\s+(.+?)\s+Subscription:' + _SUFFIX))
TIER = re.compile(r'(?im)^\s*Amp\s+([^\r\n]+?)\s+Tier:\s*agent\s+usage\s+\$' + AMOUNT + r'\s+of\s+\$' + AMOUNT
                  + r'\s+remaining\b([^\r\n]*?)resets\s+upon\s+renewal\s+in\s+([0-9][0-9,]*)\s+(days?|months?)\b')
ORB = re.compile(r'(?i)\borb\s+usage\s+' + AMOUNT + r'h\s+of\s+' + AMOUNT + r'h\s+a1\.small\s+orb\s+hours\s+remaining\b')
PERIOD = re.compile(r'\bperiod\s+(\d{4}-\d{2}-\d{2})\s+to\s+(\d{4}-\d{2}-\d{2})\b')
CREDITS = re.compile(r'(?im)^\s*Individual credits:\s*\$?' + AMOUNT + r'\s+remaining')
WORKSPACE = re.compile(r'(?im)^\s*Workspace\s+(.+?):\s*\$?' + AMOUNT + r'\s+remaining')
ENTERPRISE = re.compile(r'(?im)^\s*Workspace\s+(.+?):\s*usage\s+paid\s+by\s+your\s+enterprise\b')


def _captures(match):
    """Swift's helper returns '' for an unmatched group and trims every capture."""
    return [(group or '').strip() for group in match.groups()] if match else None


def _number(text):
    try:
        value = float(text.replace(',', ''))
    except (ValueError, AttributeError):
        return None
    return value if math.isfinite(value) else None


def _whole(text):
    try:
        return int(text.replace(',', ''))
    except (ValueError, AttributeError):
        return None


def _clamp(value):
    return max(0.0, min(100.0, value))


def _signed_out(text):
    lower = text.lower()
    return any(word in lower for word in ('sign in', 'log in', 'login'))


def _period(text):
    found = _captures(PERIOD.search(text))
    if not found:
        return None
    try:
        start, end = (datetime.strptime(day, '%Y-%m-%d').replace(tzinfo=timezone.utc).timestamp() for day in found)
    except ValueError:
        return None
    return (int(start), int(end)) if end > start else None


def _renewal(value, unit, now):
    """now + value days, or + value calendar months (the day clamped to the month's length)."""
    if value is None or value > 100_000:
        return None
    if unit.lower().startswith('month'):
        moment = datetime.fromtimestamp(now)
        index = moment.month - 1 + value
        year, month = moment.year + index // 12, index % 12 + 1
        if year > 9999:
            return None
        day = min(moment.day, calendar.monthrange(year, month)[1])
        return int(moment.replace(year=year, month=month, day=day).timestamp())
    return int(now + value * 86400)


def _next_free_reset(now):
    try:
        zone = ZoneInfo('America/New_York')
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None
    local = datetime.fromtimestamp(now, zone)
    target = local.replace(hour=20, minute=0, second=0, microsecond=0)
    if target <= local:
        target += timedelta(days=1)
    return int(target.timestamp())


def _month(minutes):
    return MONTH if minutes and 27 * 1440 <= minutes <= 32 * 1440 else minutes


def _subscription(text, now):
    tier = _captures(TIER.search(text))
    remaining, limit = (_number(tier[1]), _number(tier[2])) if tier else (None, None)
    if tier and remaining is not None and limit and limit > 0:
        period = _period(tier[3])
        reset = period[1] if period else _renewal(_whole(tier[4]), tier[5], now)
        if reset is None:
            return None
        orb = _captures(ORB.search(tier[3]))
        orb_left, orb_limit = (_number(orb[0]), _number(orb[1])) if orb else (None, None)
        orb_used = _clamp((orb_limit - orb_left) / orb_limit * 100) if orb_left is not None and orb_limit else None
        minutes = _month((reset - period[0]) // 60) if period else None
        return {'plan': tier[0], 'other': _clamp((limit - remaining) / limit * 100), 'orb': orb_used,
                'reset': reset, 'minutes': minutes, 'agent_left': remaining}
    for pattern in SUBSCRIPTION:
        found = _captures(pattern.search(text))
        if not found:
            continue
        other, orb = _number(found[1]), _number(found[2])
        reset = _renewal(_whole(found[3]), found[4], now)
        if not found[0] or other is None or orb is None or reset is None:
            return None
        return {'plan': found[0], 'other': 100 - _clamp(other), 'orb': 100 - _clamp(orb), 'reset': reset,
                'minutes': MONTH, 'agent_left': None}
    return None


def _free(text, now):
    found = _captures(FREE.search(text))
    if found and _number(found[0]) is not None and _number(found[1]) is not None:
        left, quota = _number(found[0]), _number(found[1])
        hourly = _number(found[2]) or 0.0
        used = max(0.0, quota - left)
        span = quota / hourly if hourly > 0 else math.inf          # hours until a full refill
        hours = max(1, math.floor(span + 0.5)) if span < 1e6 else None
        refill = used / hourly * 3600 if hourly > 0 else math.inf
        reset = int(now + refill) if quota > 0 and refill < 1e10 else None
        return quota, used, hours, reset
    found = _captures(FREE_PERCENT.search(text))
    if found and _number(found[0]) is not None:
        return 100.0, 100 - _clamp(_number(found[0])), 24, _next_free_reset(now) if found[1] else None
    return None


def parse(text, now=None):
    """Windows, balances and identity from Amp's display text. Exposed for tests."""
    now = time.time() if now is None else now
    text = ANSI.sub('', text).replace('**', '')
    identity = _captures(IDENTITY.search(text))
    if identity is None and _signed_out(text):
        raise LimitError('bad_credentials')
    free = _free(text, now)
    subscription = _subscription(text, now)
    credits = _captures(CREDITS.search(text))
    individual = _number(credits[0]) if credits else None
    workspaces = [(name, _number(amount)) for name, amount in (_captures(m) for m in WORKSPACE.finditer(text))
                  if name and _number(amount) is not None]
    enterprise = [name for name in ((_captures(m) or [''])[0] for m in ENTERPRISE.finditer(text)) if name]
    if not (free or subscription or individual is not None or workspaces or enterprise):
        raise LimitError('http', 'unexpected response')
    return {'email': identity[0] if identity else '', 'free': free, 'subscription': subscription,
            'individual': individual, 'workspaces': workspaces, 'enterprise': enterprise}


def read(secret, options):
    options = options or {}
    root = request_json(PROVIDER, 'POST', URL, bearer((secret or '').strip()),
                        {'method': 'userDisplayBalanceInfo', 'params': {}})
    if not isinstance(root, dict) or not isinstance(root.get('ok'), bool):
        raise LimitError('http', 'unexpected response')
    if not root['ok']:
        error = root.get('error')
        if isinstance(error, dict) and error.get('code') == 'auth-required':
            raise LimitError('bad_credentials')
        raise LimitError('http', 'api error')           # never echo the server message
    result = root.get('result')
    text = result.get('displayText') if isinstance(result, dict) else None
    if not isinstance(text, str) or not text:
        raise LimitError('http', 'unexpected response')
    found = parse(text)

    subscription, free = found['subscription'], found['free']
    plan = subscription['plan'] if subscription else ('Amp Free' if free else ('Enterprise' if found['enterprise'] else ''))
    row = account(PROVIDER, options.get('label') or found['email'], plan=plan, key_parts=(options.get('id'),))
    if subscription:
        minutes = subscription['minutes']
        agent = window('Ajan kullanımı', minutes, subscription['reset'], used=subscription['other'])
        if agent is not None:
            row.windows.append(agent)
        if subscription['orb'] is not None:
            # same length as the agent window: only one of them may be general
            orb = window('Orb', minutes, subscription['reset'], used=subscription['orb'], general=False, scope='Orb')
            if orb is not None:
                if minutes in (300, 10080):
                    orb.kind = 'scoped'
                row.windows.append(orb)
    if free:
        quota, used, hours, reset = free
        minutes = int(math.floor(hours * 60 + 0.5)) if hours else None
        # a replenishing bucket, not a plan window: it never drives the icon
        item = window('Amp Free', minutes, reset, used=min(100.0, used / quota * 100) if quota > 0 else 0.0,
                      general=False, scope='Amp Free')
        if item is not None:
            if minutes in (300, 10080):
                item.kind = 'scoped'
            row.windows.append(item)
    if found['individual'] is not None:
        balance(row, 'Bireysel kredi', found['individual'], 'USD')
    for name, amount in found['workspaces']:
        balance(row, f'Çalışma alanı · {name}', amount, 'USD')
    if found['enterprise']:
        row.note = 'Kurum öder: ' + ', '.join(found['enterprise'])
    return Report([row])


PROVIDER = Provider(
    id='amp', name='Amp', kind='key', hosts=('ampcode.com',), read=read,
    key_hint='Create an access token at ampcode.com/settings.',
    verified=False,
    notes='Parses the free-text balance Amp shows in its CLI: Amp Free, subscription (agent and orb) windows, '
          'individual and workspace credits. Any wording change on Amp\'s side breaks the parse.')
