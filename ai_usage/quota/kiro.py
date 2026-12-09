"""Kiro CLI: the login kiro-cli keeps in its SQLite state, read-only. kiro-cli is never started.

Sources, CodexBar @ fb5adb1a, Sources/CodexBarCore/Providers/Kiro/KiroUsageLimitsAPI.swift:
- 111-148  ``$KIRO_DATA_DIR/data.sqlite3``, else ``${XDG_DATA_HOME:-~/.local/share}/kiro-cli/data.sqlite3``.
- 377-460  opened read-only; ``auth_kv`` key ``kirocli:odic:token`` ("odic" sic), else
  ``kirocli:social:token``: JSON ``access_token``; ``state`` key ``api.codewhisperer.profile``: JSON ``arn``.
- 97-109,158-217  ``POST`` to the ARN's region (us-east-1 ``codewhisperer.us-east-1.amazonaws.com``,
  eu-central-1 ``q.eu-central-1.amazonaws.com``; no profile = us-east-1; any other ARN fails closed),
  ``X-Amz-Target: AmazonCodeWhispererService.GetUsageLimits``, ``application/x-amz-json-1.0``, body
  ``{"profileArn": arn}``.
- 220-316,331-360  ``usageBreakdownList[resourceType=CREDIT]`` (exactly one):
  ``usageLimitWithPrecision``, ``currentUsageWithPrecision`` (includes ``currentOveragesWithPrecision``),
  ``nextDateReset`` (epoch s), ``bonuses[]``; monthly.
- KiroStatusProbe.swift:437 the CLI fallback may refresh and rewrite its database: not used here.
UNVERIFIED: the token's lifetime and expiry field; ``expires_at``/``expiresAt`` are checked when present.
"""

import json
import math
import os
import pathlib
import sqlite3
import time
from contextlib import closing

from . import MONTH, LimitError, Provider, Report, account, balance, fraction_window, request_json, timestamp

TOKEN_SQL = 'SELECT value FROM auth_kv WHERE key = ? LIMIT 1'
STATE_SQL = 'SELECT value FROM state WHERE key = ? LIMIT 1'
TOKEN_KEYS = ('kirocli:odic:token', 'kirocli:social:token')       # "odic" is verbatim upstream
PROFILE_KEY = 'api.codewhisperer.profile'
ENDPOINTS = {'us-east-1': 'https://codewhisperer.us-east-1.amazonaws.com/',
             'eu-central-1': 'https://q.eu-central-1.amazonaws.com/'}
HEADERS = {'X-Amz-Target': 'AmazonCodeWhispererService.GetUsageLimits',
           'Content-Type': 'application/x-amz-json-1.0'}
EXPIRY_FIELDS = ('expires_at', 'expiresAt')


def db_path():
    override = os.environ.get('KIRO_DATA_DIR', '').strip()
    if override:
        return os.path.join(os.path.expanduser(override), 'data.sqlite3')
    value = os.environ.get('XDG_DATA_HOME', '')
    base = value if os.path.isabs(value) else os.path.join(os.path.expanduser('~'), '.local', 'share')
    return os.path.join(base, 'kiro-cli', 'data.sqlite3')


def detect():
    return os.path.exists(db_path())


# credentials --------------------------------------------------------------------------
# read_sqlite and _lookup are the same as in cursor.py; kept here so one module failing to
# import never takes the other with it.


def read_sqlite(path, queries):
    """One indexed lookup per (sql, params), on a connection that changes nothing on disk.

    An idle WAL database (no ``-wal``/``-shm`` beside it) is opened ``immutable=1``: a plain
    read-only open would create both sidecars. With both present the owner is running: the
    open is read-only with ``readonly_shm=1`` (a plain read-only reader writes its read marks
    into the owner's ``-shm``), and immutable, which would skip the live WAL, is not tried. A
    rollback-journal database is opened read-only, then immutable if that fails."""
    if not os.path.isfile(path):
        raise LimitError('no_login')
    header = b''
    try:
        with open(path, 'rb') as handle:
            header = handle.read(100)
    except OSError:
        pass
    sidecars = os.path.exists(path + '-wal') and os.path.exists(path + '-shm')
    if len(header) >= 20 and 2 in header[18:20]:
        modes = ('mode=ro&readonly_shm=1',) if sidecars else ('mode=ro&immutable=1',)
    else:
        modes = ('mode=ro', 'mode=ro&immutable=1')
    uri = pathlib.Path(path).absolute().as_uri()
    for mode in modes:
        try:
            with closing(sqlite3.connect(f'{uri}?{mode}', uri=True, timeout=1.0)) as connection:
                return [_lookup(connection, sql, params) for sql, params in queries]
        except sqlite3.Error:
            continue
    raise LimitError('bad_credentials', 'database')


def _lookup(connection, sql, params):
    try:
        row = connection.execute(sql, params).fetchone()
    except sqlite3.OperationalError as error:
        if 'no such table' in str(error):
            return None
        raise
    return row[0] if row else None


def _object(value):
    """A JSON object stored as TEXT or BLOB; {} when absent, None when unreadable."""
    if value is None:
        return {}
    if isinstance(value, bytes):
        text = None
        try:
            text = value.decode('utf-8')
        except UnicodeDecodeError:
            pass
        value = text
    data = None
    if isinstance(value, str):
        try:
            data = json.loads(value)
        except ValueError:
            pass
    return data if isinstance(data, dict) else None


def _login():
    """(access token, profile ARN or None)."""
    odic, social, profile = read_sqlite(db_path(), [(TOKEN_SQL, (TOKEN_KEYS[0],)), (TOKEN_SQL, (TOKEN_KEYS[1],)),
                                                    (STATE_SQL, (PROFILE_KEY,))])
    stored = _object(odic if odic is not None else social)
    if stored is None:
        raise LimitError('bad_credentials')
    token = stored.get('access_token')
    if not isinstance(token, str) or not token.strip():
        raise LimitError('no_login')
    for field in EXPIRY_FIELDS:
        expires = timestamp(stored.get(field))
        if expires is not None and expires <= time.time() + 60:
            raise LimitError('expired')
    profile = _object(profile)
    if profile is None:
        raise LimitError('bad_credentials')
    arn = profile.get('arn') if profile else None
    if profile and (not isinstance(arn, str) or not arn):
        raise LimitError('bad_credentials')
    return token.strip(), arn


def endpoint(arn):
    """The service URL for a profile ARN's region; an ARN it cannot place fails closed."""
    if arn is None:
        return ENDPOINTS['us-east-1']
    parts = arn.split(':', 5)
    if (len(parts) != 6 or parts[:3] != ['arn', 'aws', 'codewhisperer'] or not parts[5].startswith('profile/')
            or len(parts[5]) <= len('profile/') or any(char.isspace() or ord(char) < 32 for char in arn)
            or parts[3] not in ENDPOINTS):
        raise LimitError('unsupported', 'profile region')
    return ENDPOINTS[parts[3]]


# usage --------------------------------------------------------------------------------


def _real(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return None
    return float(value)


def _reset(value):
    value = _real(value)
    return value if value is not None and 1_000_000_000 <= value <= 4_102_444_800 else None


def parse_usage(data, row):
    credits = [item for item in data.get('usageBreakdownList') or []
               if isinstance(item, dict) and item.get('resourceType') == 'CREDIT']
    if len(credits) != 1:
        raise LimitError('http', 'unexpected response')
    credit = credits[0]
    limit, total = _real(credit.get('usageLimitWithPrecision')), _real(credit.get('currentUsageWithPrecision'))
    overage = _real(credit.get('currentOveragesWithPrecision') or 0)
    if limit is None or total is None or overage is None or overage > total:
        raise LimitError('http', 'unexpected response')
    reset = _reset(credit.get('nextDateReset')) or _reset(data.get('nextDateReset'))
    plan = fraction_window('Aylık', MONTH, min(total - overage, limit), limit, reset) if limit else None
    if plan:
        row.windows.append(plan)
    status = (data.get('overageConfiguration') or {}).get('overageStatus') if isinstance(
        data.get('overageConfiguration'), dict) else None
    cap = _real(credit.get('overageCapWithPrecision'))
    if isinstance(status, str) and status.upper() == 'ENABLED' and cap:
        item = fraction_window('Aylık · Aşım', MONTH, min(overage, cap), cap, reset, scope='overage')
        if item:
            row.windows.append(item)
    for bonus in credit.get('bonuses') or []:
        if not isinstance(bonus, dict):
            continue
        used = _real(bonus.get('currentUsageWithPrecision', bonus.get('currentUsage')))
        size = _real(bonus.get('usageLimitWithPrecision', bonus.get('usageLimit')))
        names = [bonus.get(key).strip() for key in ('displayName', 'bonusCode', 'description')
                 if isinstance(bonus.get(key), str) and bonus.get(key).strip()]
        if used is not None and size:
            balance(row, 'Bonus · ' + (names[0] if names else 'Kiro'), max(0.0, size - used), 'credits')


def _read():
    token, arn = _login()
    url = endpoint(arn)
    if not all(32 < ord(char) < 127 for char in token):
        raise LimitError('bad_credentials')
    data = request_json(PROVIDER, 'POST', url, {'Authorization': 'Bearer ' + token, **HEADERS},
                        body={'profileArn': arn} if arn else {})
    if not isinstance(data, dict):
        raise LimitError('http', 'unexpected response')
    row = account(PROVIDER, key_parts=(arn,) if arn else ())
    parse_usage(data, row)
    return Report(accounts=[row])


def read(options=None):
    try:
        return _read()
    except LimitError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, IndexError, ArithmeticError, sqlite3.Error, OSError):
        pass
    raise LimitError('http', 'unexpected response')


PROVIDER = Provider(
    id='kiro', name='Kiro', kind='local',
    hosts=('codewhisperer.us-east-1.amazonaws.com', 'q.eu-central-1.amazonaws.com'), read=read, detect=detect,
    key_hint="Reads the login kiro-cli keeps in its data.sqlite3 (read-only); kiro-cli itself is never run.",
    verified=False,
    notes=('Monthly credits from CodeWhisperer GetUsageLimits. The token is never refreshed; its expiry '
           'field is unverified, so expires_at/expiresAt are honoured when present. Profiles outside '
           'us-east-1 and eu-central-1 are refused.'),
)
