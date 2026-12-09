"""Grok (SuperGrok): the login the Grok CLI keeps on this machine, read-only.

Sources, CodexBar @ fb5adb1a, Sources/CodexBarCore/Providers/Grok/:
- GrokAuth.swift:77-80,114-219  ``$GROK_HOME/auth.json``, else ``~/.grok/auth.json``: an object keyed
  by scope URL; the entry under ``https://auth.x.ai::…`` (OIDC, SuperGrok) wins over the legacy
  ``…/sign-in`` one, and only entries with a non-empty ``key`` count. Entry fields: ``key`` (the
  bearer token), ``expires_at`` (ISO), ``email``, ``auth_mode``; ``refresh_token`` is never used.
- GrokCreditsProxyFetcher.swift:10-102  ``GET https://cli-chat-proxy.grok.com/v1/billing?format=credits``
  with Bearer and ``x-xai-token-auth: xai-grok-cli``: ``config.creditUsagePercent``,
  ``config.currentPeriod.{start,end}`` (else ``billingPeriodStart/End``), ``subscriptionTier``,
  ``prepaidBalance.val`` (USD cents).
- GrokPlan.swift:12-27  tier names.
UNVERIFIED: the token lifetime (about 7 days per docs) and the length of the credit period.
"""

import json
import math
import os
import time

from . import MONTH, LimitError, Provider, Report, account, balance, request_json, timestamp, window

URL = 'https://cli-chat-proxy.grok.com/v1/billing?format=credits'
OIDC_SCOPE = 'https://auth.x.ai::'
LEGACY_SCOPE = 'https://accounts.x.ai/sign-in'
LIMIT = 1_000_000


def auth_path():
    home = os.environ.get('GROK_HOME', '').strip()
    base = os.path.expanduser(home) if home else os.path.join(os.path.expanduser('~'), '.grok')
    return os.path.join(base, 'auth.json')


def detect():
    return os.path.exists(auth_path())


# credentials --------------------------------------------------------------------------


def _load_json(path):
    raw = data = None
    try:
        with open(path, 'rb') as handle:
            raw = handle.read(LIMIT + 1)
    except (FileNotFoundError, NotADirectoryError):
        pass
    except OSError:
        raw = b''
    if raw is None:
        raise LimitError('no_login')
    if len(raw) <= LIMIT:
        try:
            data = json.loads(raw)
        except ValueError:
            pass
    if not isinstance(data, dict):
        raise LimitError('bad_credentials')
    return data


def _has_key(entry):
    return isinstance(entry, dict) and isinstance(entry.get('key'), str) and bool(entry['key'].strip())


def _entry(data):
    """The OIDC entry, else the legacy sign-in one; a flat {key, expires_at} file is accepted too."""
    oidc = legacy = None
    for scope, entry in data.items():
        if not _has_key(entry):
            continue
        if scope.startswith(OIDC_SCOPE):
            oidc = entry
        elif scope == LEGACY_SCOPE or '/sign-in' in scope:
            legacy = entry
    if oidc or legacy:
        return oidc or legacy
    return data if _has_key(data) else None


def _login():
    entry = _entry(_load_json(auth_path()))
    if entry is None:
        raise LimitError('no_login')
    expires = timestamp(entry.get('expires_at'))       # unreadable = unknown, as in GrokAuth.swift:77-80
    if expires is not None and expires <= time.time() + 60:
        raise LimitError('expired')
    email = entry.get('email')
    mode = entry.get('auth_mode')
    return entry['key'].strip(), email.strip() if isinstance(email, str) else '', mode if isinstance(mode, str) else ''


# usage --------------------------------------------------------------------------------


def _dict(value):
    return value if isinstance(value, dict) else {}


def tier_name(raw):
    if not isinstance(raw, str) or not raw.strip():
        return ''
    compact = ''.join(char for char in raw.lower() if char.isalpha())
    return {'supergrokheavy': 'SuperGrok Heavy', 'heavy': 'SuperGrok Heavy', 'supergrok': 'SuperGrok'}.get(
        compact, raw.strip())


def _minutes(start, end, now):
    """The credit period's length, snapped to the 5 h / weekly / monthly shapes the app knows."""
    start, end = timestamp(start), timestamp(end)
    if not start or not end or end <= start or start > now:
        return None
    minutes = int((end - start) // 60)
    if abs(minutes - 300) <= 5:
        return 300
    if abs(minutes - 10080) <= 60:
        return 10080
    if 28 * 1440 <= minutes <= 31 * 1440:
        return MONTH
    return minutes or None


def parse_usage(data, row, now=None):
    now = time.time() if now is None else now
    config = _dict(data.get('config'))
    period = _dict(config.get('currentPeriod'))
    end = period.get('end')
    start = period.get('start') if timestamp(end) else config.get('billingPeriodStart')
    end = end if timestamp(end) else config.get('billingPeriodEnd')
    percent = config.get('creditUsagePercent')
    if isinstance(percent, bool) or not isinstance(percent, (int, float)) or not math.isfinite(percent):
        cap, spent = _dict(config.get('onDemandCap')).get('val'), _dict(config.get('onDemandUsed')).get('val')
        percent = 100 * spent / cap if isinstance(cap, (int, float)) and cap > 0 and isinstance(spent, (int, float)) \
            else None
    minutes = _minutes(start, end, now)
    label = {300: '5 saat', 10080: 'Haftalık', MONTH: 'Aylık'}.get(minutes, 'Kredi')
    item = window(label, minutes, end, used=None if percent is None else max(0.0, min(100.0, percent)))
    if item:
        row.windows.append(item)
    cents = _dict(config.get('prepaidBalance')).get('val')
    if isinstance(cents, str) and cents.strip().isdigit():
        cents = int(cents)
    if isinstance(cents, int) and not isinstance(cents, bool) and cents >= 0:
        balance(row, 'Ön ödemeli', cents / 100, 'USD')
    return config.get('subscriptionTier') or data.get('subscriptionTier')


def _read():
    token, email, mode = _login()
    if not all(32 < ord(char) < 127 for char in token):
        raise LimitError('bad_credentials')
    data = request_json(PROVIDER, 'GET', URL, {'Authorization': 'Bearer ' + token, 'x-xai-token-auth': 'xai-grok-cli'})
    if not isinstance(data, dict):
        raise LimitError('http', 'unexpected response')
    row = account(PROVIDER, name=email, key_parts=(email,) if email else ())
    tier = parse_usage(data, row)
    row.plan = tier_name(tier) or ('SuperGrok' if mode.lower() == 'oidc' else '')
    return Report(accounts=[row])


def read(options=None):
    try:
        return _read()
    except LimitError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, IndexError, ArithmeticError, OSError):
        pass
    raise LimitError('http', 'unexpected response')


PROVIDER = Provider(
    id='grok', name='Grok', kind='local', hosts=('cli-chat-proxy.grok.com',), read=read, detect=detect,
    key_hint='Reads the SuperGrok login the Grok CLI saved in ~/.grok/auth.json.',
    verified=False,
    notes=('Credit usage of the current billing period from the Grok CLI billing proxy. An expired token '
           'is skipped and never refreshed (the refresh_token is not used); token lifetime is unverified.'),
)
