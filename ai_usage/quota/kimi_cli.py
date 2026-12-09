"""Kimi Code CLI: the OAuth login the official kimi-code CLI keeps on this machine, read-only.

Sources:
- MoonshotAI/kimi-code @ 06b2ad6f: packages/oauth/src/storage.ts:49-66 reads
  ``<home>/credentials/kimi-code.json``; types.ts:39-75 wire fields ``access_token``,
  ``expires_at`` (seconds; oauth-manager.ts:114,458-463), ``revoked_reason_code``; the home is
  ``$KIMI_CODE_HOME`` or ``~/.kimi-code`` (app-paths.ts:26-32). managed-usage.ts:6-14,111-131
  ``GET https://api.kimi.com/coding/v1/usages``: ``usages.{limit_5h,limit_7d,limit_month_total}.
  {used_ratio,reset_time}``.
- CodexBar @ fb5adb1a Sources/CodexBarCore/Providers/Kimi/: KimiSettingsReader.swift:36-47,85-130,
  163-195 (CLI token used only on api.kimi.com, only while ``expires_at`` > now+60; never refreshed;
  CodexBar also creates ``device_id``, which this reader never does); KimiModels.swift:7-104,141-230
  (legacy ``usage``/``limits[]`` counters as strings, plan ``user.membership.level``);
  KimiUsageSnapshot.swift:73-125,153-170 (which pool is which window).
UNVERIFIED: the token lifetime (docs say about 15 min) and whether the ``X-Msh-*`` device headers
CodexBar sends are required; none are sent here.
"""

import json
import math
import os
import time

from . import MONTH, LimitError, Provider, Report, account, fraction_window, request_json, window

URL = 'https://api.kimi.com/coding/v1/usages'
LIMIT = 1_000_000
LEVELS = {'LEVEL_FREE': 'Adagio', 'LEVEL_TRIAL': 'Andante', 'LEVEL_BASIC': 'Moderato',
          'LEVEL_INTERMEDIATE': 'Allegretto', 'LEVEL_ADVANCED': 'Allegro'}
TIME_UNITS = {'TIME_UNIT_MINUTE': 1, 'TIME_UNIT_HOUR': 60, 'TIME_UNIT_DAY': 1440}


def credentials_path():
    home = os.environ.get('KIMI_CODE_HOME', '')
    base = home if home else os.path.join(os.path.expanduser('~'), '.kimi-code')
    return os.path.join(base, 'credentials', 'kimi-code.json')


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


def _seconds(value):
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _login():
    stored = _load_json(credentials_path())
    token = stored.get('access_token')
    revoked = stored.get('revoked_reason_code')
    if not isinstance(token, str) or not token.strip() or (isinstance(revoked, str) and revoked):
        raise LimitError('no_login')             # a revoked login is a tombstone: signed out
    expires = _seconds(stored.get('expires_at'))
    if not expires or expires <= time.time() + 60:
        raise LimitError('expired')              # 0 or missing: freshness unknown, as CodexBar
    return token.strip()


# usage --------------------------------------------------------------------------------


def _dict(value):
    return value if isinstance(value, dict) else {}


def _ratio_window(label, minutes, pool):
    pool = _dict(pool)
    ratio = _seconds(pool.get('used_ratio'))
    if ratio is None or ratio < 0:
        return None
    return window(label, minutes, pool.get('reset_time'), used=100 * min(1.0, ratio))


def _counts_window(label, minutes, detail):
    detail = _dict(detail)
    limit, used, remaining = (_seconds(detail.get(key)) for key in ('limit', 'used', 'remaining'))
    if used is None and limit is not None and remaining is not None:
        used = limit - remaining
    if used is None or not limit or limit <= 0:
        return None
    reset = next((detail[key] for key in ('resetTime', 'resetAt', 'reset_time', 'reset_at') if detail.get(key)), None)
    return fraction_window(label, minutes, max(0.0, min(used, limit)), limit, reset)


def plan_name(data):
    level = _dict(_dict(data.get('user')).get('membership')).get('level')
    if not isinstance(level, str) or not level.strip() or level == 'LEVEL_UNSPECIFIED':
        return ''
    version = data.get('version')
    if version not in (None, 'GOODS_VERSION_V1'):
        return level.strip()
    return LEVELS.get(level, level.strip())


def parse_usage(data):
    pools = _dict(data.get('usages'))
    limits = data.get('limits') if isinstance(data.get('limits'), list) else []
    first = _dict(limits[0]) if limits else {}
    shape = _dict(first.get('window'))
    duration, unit = _seconds(shape.get('duration')), TIME_UNITS.get(shape.get('timeUnit'))
    rate_minutes = int(duration * unit) if duration and duration > 0 and unit else 300
    rate_label = {300: '5 saat', 10080: 'Haftalık'}.get(rate_minutes, f'{rate_minutes} dk')
    windows = [_ratio_window('5 saat', 300, pools.get('limit_5h'))
               or _counts_window(rate_label, rate_minutes, first.get('detail')),
               _ratio_window('Haftalık', 10080, pools.get('limit_7d'))
               or _counts_window('Haftalık', 10080, data.get('usage')),
               _ratio_window('Aylık', MONTH, pools.get('limit_month_total'))]
    return [item for item in windows if item]


def _read():
    token = _login()
    if not all(32 < ord(char) < 127 for char in token):
        raise LimitError('bad_credentials')
    data = request_json(PROVIDER, 'GET', URL, {'Authorization': 'Bearer ' + token})
    if not isinstance(data, dict):
        raise LimitError('http', 'unexpected response')
    row = account(PROVIDER, plan=plan_name(data))
    row.windows = parse_usage(data)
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
    id='kimi_cli', name='Kimi Code CLI', kind='local', hosts=('api.kimi.com',), read=read, detect=detect,
    key_hint='Reads the login the Kimi Code CLI saved in ~/.kimi-code/credentials/kimi-code.json.',
    verified=False,
    notes=('5-hour, weekly and monthly Kimi Code quotas. The CLI token is short-lived (about 15 minutes, '
           'unverified) and is never refreshed, so this works only while the CLI has renewed it recently. '
           'No device_id or other file is created.'),
)
