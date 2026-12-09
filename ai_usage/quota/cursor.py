"""Cursor: the login the Cursor IDE (or cursor-agent) keeps on this machine, read-only.

Sources, CodexBar @ fb5adb1a, Sources/CodexBarCore/Providers/Cursor/:
- CursorAppAuth.swift:130-166  usable only while the JWT ``exp`` is >60 s away; the cookie is
  ``WorkosCursorSessionToken=<sub after '|'>%3A%3A<jwt>``; the user id is ``[A-Za-z0-9._-]``.
- CursorAppAuth.swift:202-226,249-360  ``${XDG_CONFIG_HOME:-~/.config}/Cursor/User/globalStorage/
  state.vscdb``, ``ItemTable`` key ``cursorAuth/accessToken``, read-only; ``immutable=1`` never while a
  WAL sidecar exists; ``cursor-safe-storage:`` values are encrypted (macOS-only decrypt).
- CursorAppAuth.swift:375-404  cursor-agent's ``${XDG_CONFIG_HOME:-~/.config}/cursor/auth.json``
  ``accessToken``; CursorStatusProbe+AppAuth.swift:44-66 tries the app first, then the agent.
- CursorStatusProbe.swift:201-290,330-348,1225-1290; CursorStatusProbe+UsageSummary.swift:19-90
  usage-summary fields (cents; ``*PercentUsed`` already in percent); CursorUnifiedUsageStatus.swift:
  5-31 ``/api/dashboard/v2/usage-status?scope=user`` is the additional-spend budget of unified plans.
UNVERIFIED: whether Linux Cursor stores a plain JWT (rather than ``cursor-safe-storage:``) and how
long that JWT lives.
"""

import json
import os
import pathlib
import re
import sqlite3
import time
from contextlib import closing

from ..limits import jwt_claims
from . import MONTH, LimitError, Provider, Report, account, fraction_window, number, request_json, timestamp, window

BASE = 'https://cursor.com'
TOKEN_KEY = 'cursorAuth/accessToken'
TOKEN_SQL = 'SELECT value FROM ItemTable WHERE key = ? LIMIT 1'
ENCRYPTED = 'cursor-safe-storage:'
LIMIT = 1_000_000
_USER_ID = re.compile(r'[A-Za-z0-9._-]+')


def _config_home():
    value = os.environ.get('XDG_CONFIG_HOME', '')
    return value if os.path.isabs(value) else os.path.join(os.path.expanduser('~'), '.config')


def db_path():
    return os.path.join(_config_home(), 'Cursor', 'User', 'globalStorage', 'state.vscdb')


def agent_path():
    return os.path.join(_config_home(), 'cursor', 'auth.json')


def detect():
    return os.path.exists(db_path()) or os.path.exists(agent_path())


# credentials --------------------------------------------------------------------------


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


def _text(value):
    """A TEXT or BLOB column as str; None when it cannot be decoded."""
    if isinstance(value, str):
        return value.strip()
    if not isinstance(value, bytes):
        return None
    # VS Code-style stores sometimes keep ASCII text as UTF-16LE
    if value and len(value) % 2 == 0 and all(0 < value[i] < 128 and value[i + 1] == 0 for i in range(0, len(value), 2)):
        return value.decode('utf-16-le').strip()
    text = None
    try:
        text = value.decode('utf-8')
    except UnicodeDecodeError:
        pass
    return text.strip() if text is not None else None


def _db_token():
    value = read_sqlite(db_path(), [(TOKEN_SQL, (TOKEN_KEY,))])[0]
    text = _text(value) if value is not None else ''
    if text is None:
        raise LimitError('bad_credentials')
    if not text:
        raise LimitError('no_login')            # no row, or signed out (an empty value)
    return text


def _agent_token():
    raw = data = None
    try:
        with open(agent_path(), 'rb') as handle:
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
    token = data.get('accessToken')
    if not isinstance(token, str) or not token.strip():
        raise LimitError('no_login')
    return token.strip()


def _session(token):
    """(claims, user id) for a usable token; raises the reason it is not usable."""
    if not token:
        raise LimitError('bad_credentials')
    if token.startswith(ENCRYPTED):
        raise LimitError('unsupported', 'encrypted')
    if not all(32 < ord(char) < 127 for char in token):
        raise LimitError('bad_credentials')
    claims = jwt_claims(token)
    claims = claims if isinstance(claims, dict) else {}
    subject = claims.get('sub')
    parts = [part for part in subject.split('|') if part] if isinstance(subject, str) else []
    user = parts[-1] if parts else ''
    expires = number(claims.get('exp'))
    if not _USER_ID.fullmatch(user) or expires is None:
        raise LimitError('bad_credentials')
    if expires <= time.time() + 60:
        raise LimitError('expired')
    return claims, user


# usage --------------------------------------------------------------------------------


def _dict(value):
    return value if isinstance(value, dict) else {}


def _fraction(item):
    item = _dict(item)
    return number(item.get('used')), number(item.get('limit'))


def _plan_used(plan, individual, team):
    used = number(plan.get('totalPercentUsed'))
    auto, api = number(plan.get('autoPercentUsed')), number(plan.get('apiPercentUsed'))
    if used is None and auto is not None and api is not None:
        used = (auto + api) / 2
    if used is None:
        used = api if api is not None else auto
    for spent, limit in (_fraction(plan), _fraction(individual.get('overall')), _fraction(team.get('pooled'))):
        if used is None and spent is not None and limit:
            used = 100 * spent / limit
    return used, auto, api


def parse_usage(summary, unified=None, now=None):
    """Windows from /api/usage-summary (and the unified usage-status, when fetched)."""
    now = time.time() if now is None else now
    individual = _dict(summary.get('individualUsage'))
    plan = _dict(individual.get('plan'))
    reset = summary.get('billingCycleEnd')
    used, auto, api = _plan_used(plan, individual, _dict(summary.get('teamUsage')))
    windows = [window('Aylık', MONTH, reset, used=used),
               window('Aylık · Auto', MONTH, reset, used=auto, scope='Auto'),
               window('Aylık · API', MONTH, reset, used=api, scope='API')]
    # on-demand spend against its budget; unified plans report it in usage-status instead
    unified = _dict(unified)
    monthly = _dict(unified.get('monthlyUsage'))
    resets = timestamp(monthly.get('resetsAt'))
    if unified.get('availability') == 'available' and number(monthly.get('limitCents')) and resets and resets > now:
        spent, limit, spend_reset = number(monthly.get('usedCents')), monthly.get('limitCents'), resets
    else:
        (spent, limit), spend_reset = _fraction(individual.get('onDemand')), reset
    windows.append(fraction_window('Aylık · Ek harcama', MONTH, spent or 0, limit, spend_reset, scope='on-demand'))
    return [item for item in windows if item]


def _plan_name(summary):
    raw = summary.get('membershipType')
    return raw.replace('_', ' ').strip().title() if isinstance(raw, str) else ''


def _fetch(token, claims, user):
    headers = {'Cookie': f'WorkosCursorSessionToken={user}%3A%3A{token}'}
    summary = _dict(request_json(PROVIDER, 'GET', BASE + '/api/usage-summary', headers))
    try:
        me = _dict(request_json(PROVIDER, 'GET', BASE + '/api/auth/me', headers))
    except LimitError:
        me = {}
    unified = None
    membership, limit_type = summary.get('membershipType'), summary.get('limitType')
    if (isinstance(membership, str) and membership.lower().startswith('unified_')
            and isinstance(limit_type, str) and limit_type.lower() == 'user'):
        try:
            unified = request_json(PROVIDER, 'GET', BASE + '/api/dashboard/v2/usage-status?scope=user', headers)
        except LimitError:
            unified = None
    email = me.get('email') if isinstance(me.get('email'), str) else claims.get('email')
    email = email.strip() if isinstance(email, str) else ''
    row = account(PROVIDER, name=email, plan=_plan_name(summary), key_parts=(email or user,))
    row.windows = parse_usage(summary, unified)
    return Report(accounts=[row])


def _read():
    errors = []
    for load in (_db_token, _agent_token):
        try:
            token = load()
            claims, user = _session(token)
        except LimitError as error:
            errors.append(error.code)
            continue
        try:
            return _fetch(token, claims, user)
        except LimitError as error:
            if error.code != 'bad_credentials':
                raise
            errors.append(error.code)      # rejected: CodexBar tries the next local login too
    raise LimitError(next((code for code in errors if code != 'no_login'), 'no_login'))


def read(options=None):
    try:
        return _read()
    except LimitError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, IndexError, ArithmeticError, sqlite3.Error, OSError):
        pass
    raise LimitError('http', 'unexpected response')


PROVIDER = Provider(
    id='cursor', name='Cursor', kind='local', hosts=('cursor.com',), read=read, detect=detect,
    key_hint="Reads the login of the Cursor app (state.vscdb) or of cursor-agent (cursor/auth.json).",
    verified=False,
    notes=('Monthly plan, Auto/API and on-demand spend. Used only while the stored JWT has more than '
           'a minute left; never refreshed. Encrypted (cursor-safe-storage) tokens are not supported. '
           'Plain-JWT storage on Linux is unverified.'),
)
