"""Codebuff / Freebuff CLI: the login the Codebuff CLI keeps on this machine, read-only.

Sources:
- CodebuffAI/freebuff @ 479f28df cli/src/utils/auth.ts:19-43,169-185 ``credentials.json`` profile
  ``default.{email,name,authToken,fingerprintId,tokenStore}``; with ``tokenStore: "keychain"`` and no
  ``authToken`` the token lives in the Secret Service (auth-token-store.ts:1-22,100-111), which this
  reader never queries. config-dir.ts:17-36 / common credentials.ts: ``$FREEBUFF_CONFIG_DIR`` (absolute)
  else ``~/.config/manicode`` (XDG is not used).
- CodexBar @ fb5adb1a Sources/CodexBarCore/Providers/Codebuff/: CodebuffSettingsReader.swift:31-53;
  CodebuffUsageFetcher.swift:158-232,243-290,304-357 ``POST https://www.codebuff.com/api/v1/usage``
  (Bearer, body ``{"fingerprintId": …}``) → ``usage``, ``quota``, ``remainingBalance``,
  ``next_quota_reset``; ``GET /api/user/subscription`` → ``subscription.{displayName,tier,status}``,
  ``rateLimit.{weeklyUsed,weeklyLimit,weeklyResetsAt}``, ``email``; CodebuffUsageSnapshot.swift:68-106
  (credits window has no fixed length; weekly window is 7 days); labels match quota/codebuff.py.
UNVERIFIED: whether the stored token expires (the CLI has no refresh flow) and the credit period length.
"""

import json
import math
import os

from . import LimitError, Provider, Report, account, balance, fraction_window, request_json

BASE = 'https://www.codebuff.com'
FINGERPRINT = 'ai-usage'          # a constant label, as CodexBar sends its own; not the CLI's id
LIMIT = 1_000_000


def credentials_path():
    configured = os.environ.get('FREEBUFF_CONFIG_DIR', '')
    base = configured if os.path.isabs(configured) else os.path.join(os.path.expanduser('~'), '.config', 'manicode')
    return os.path.join(base, 'credentials.json')


def detect():
    return os.path.exists(credentials_path())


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


def _login():
    profile = _load_json(credentials_path()).get('default')
    if not isinstance(profile, dict):
        raise LimitError('no_login')
    token, email = profile.get('authToken'), profile.get('email')
    email = email.strip() if isinstance(email, str) else ''
    if isinstance(token, str) and token.strip():
        return token.strip(), email
    if profile.get('tokenStore') == 'keychain':
        raise LimitError('unsupported', 'keychain')       # the Secret Service is not read
    raise LimitError('no_login')


# usage --------------------------------------------------------------------------------


def _dict(value):
    return value if isinstance(value, dict) else {}


def _real(value):
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _when(value):
    """An ISO date, or epoch seconds/milliseconds given as a number or numeric string."""
    number = _real(value)
    if number is not None:
        return number / 1000 if number > 10_000_000_000 else number
    return value if isinstance(value, str) and value.strip() else None


def _first(*values):
    return next((value for value in values if value is not None), None)


def parse_usage(usage, subscription, row):
    used = _first(_real(usage.get('usage')), _real(usage.get('used')))
    total = _first(_real(usage.get('quota')), _real(usage.get('limit')))
    remaining = _first(_real(usage.get('remainingBalance')), _real(usage.get('remaining')))
    if total is None and used is not None and remaining is not None:
        total = max(0.0, used + remaining)
    if used is None and total is not None and remaining is not None:
        used = max(0.0, total - remaining)
    if total and total > 0 and used is not None:
        item = fraction_window('Kredi kotası', None, max(0.0, min(used, total)), total,
                               _when(usage.get('next_quota_reset')))
        if item:
            row.windows.append(item)
    if remaining is not None and remaining >= 0:
        balance(row, 'Kalan kredi', remaining, 'credits')
    limits = _dict(subscription.get('rateLimit'))
    weekly_limit = _first(_real(limits.get('weeklyLimit')), _real(limits.get('limit')))
    weekly_used = _first(_real(limits.get('weeklyUsed')), _real(limits.get('used'))) or 0.0
    if weekly_limit and weekly_limit > 0:
        item = fraction_window('Haftalık', 10080, max(0.0, min(weekly_used, weekly_limit)), weekly_limit,
                               _when(limits.get('weeklyResetsAt')))
        if item:
            row.windows.append(item)


def _tier(subscription):
    plan = _dict(subscription.get('subscription'))
    for value in (plan.get('displayName'), subscription.get('displayName'), plan.get('tier'), subscription.get('tier'),
                  plan.get('scheduledTier')):
        if isinstance(value, str) and value.strip():
            return value.strip().title()
    return ''


def _read():
    token, email = _login()
    if not all(32 < ord(char) < 127 for char in token):
        raise LimitError('bad_credentials')
    headers = {'Authorization': 'Bearer ' + token}
    usage = request_json(PROVIDER, 'POST', BASE + '/api/v1/usage', headers, body={'fingerprintId': FINGERPRINT})
    try:
        subscription = request_json(PROVIDER, 'GET', BASE + '/api/user/subscription', headers)
    except LimitError:
        subscription = {}                                 # optional, as in CodexBar
    usage, subscription = _dict(usage), _dict(subscription)
    if not email:
        found = subscription.get('email') or _dict(subscription.get('user')).get('email')
        email = found.strip() if isinstance(found, str) else ''
    row = account(PROVIDER, name=email, plan=_tier(subscription), key_parts=(email,) if email else ())
    parse_usage(usage, subscription, row)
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
    id='codebuff_cli', name='Codebuff CLI', kind='local', hosts=('www.codebuff.com',), read=read, detect=detect,
    key_hint='Reads the login the Codebuff/Freebuff CLI saved in ~/.config/manicode/credentials.json.',
    verified=False,
    notes=('Credit quota, remaining balance and the weekly rate limit. A login kept in the system keychain '
           '(newer Freebuff builds) is not supported; the Secret Service is never queried.'),
)
