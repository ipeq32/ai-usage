"""Windsurf: the plan and quota Windsurf itself caches in its state database, read-only, no network.

Windsurf refreshes this cache while it runs; with Windsurf closed the numbers can be old. Windows
whose reset time has passed are dropped, so a cache from an earlier day/week shows nothing for it.

Sources:
- CodexBar @ d4cbf118 (steipete/CodexBar), Sources/CodexBarCore/Providers/Windsurf/
  WindsurfStatusProbe.swift:
  - 60-66  ``User/globalStorage/state.vscdb``, ``ItemTable`` key ``windsurf.settings.cachedPlanInfo``,
    opened read-only.
  - 5-30   the cached JSON: ``planName``, ``startTimestamp``/``endTimestamp``, ``usage.{messages,
    usedMessages, remainingMessages, flowActions, usedFlowActions, remainingFlowActions}``,
    ``quotaUsage.{dailyRemainingPercent, weeklyRemainingPercent, dailyResetAtUnix, weeklyResetAtUnix}``.
  - 119-147 the value is TEXT, or a BLOB holding UTF-8 or UTF-16LE JSON.
  - 179-203 daily/weekly used = 100 - remaining percent (clamped 0-100), reset = ``*ResetAtUnix``
    (seconds), no window length; 205-219,244-260 without a daily (weekly) percent, messages (flow
    actions) as used, or total - remaining, of total, with no reset time.
  - 223-229 ``endTimestamp`` is in milliseconds; CodexBar shows it as the plan's expiry. Here it is only
    used to drop message/flow counters of a plan that has already ended.
  - docs/windsurf.md:27-32 the cache only updates when Windsurf is launched and can be stale.
- Linux folder ``${XDG_CONFIG_HOME:-~/.config}/Windsurf/User/globalStorage/state.vscdb``:
  anshuman55a/usagedock-vscode @ 1377703, src/util/platform.ts:32-50; f/agentlytics @ 83c1ca1,
  editors/windsurf.js:476-485 (``~/.config/<app>/User/globalStorage/state.vscdb``).
Not used:
- The language server's GetUserStatus (pacebar @ 1c44a39 docs/providers/windsurf.md:74-99; usagedock
  src/providers/windsurf.ts:118-131; agentlytics editors/windsurf.js:504-526): it needs the account's
  ``sk-ws`` API key from ``windsurfAuthStatus`` sent to a local port, often over plain HTTP. A
  credential goes only to its vendor's own host over HTTPS.
- The windsurf.com web API (CodexBar WindsurfWebFetcher.swift): browser localStorage sessions.
UNVERIFIED: the cache key and shape on Linux and on current Windsurf ("Devin") releases; the daily
window is taken as 1440 minutes and the weekly one as 10080; the message/flow counters' period.
The weekly quota is plan-wide, but as the cache can be stale it is not ``general`` (it never drives
the panel icon).
"""

import json
import math
import os
import pathlib
import sqlite3
import time
from contextlib import closing

from . import LimitError, Provider, Report, account, fraction_window, number, timestamp, window

KEY = 'windsurf.settings.cachedPlanInfo'
SQL = 'SELECT value FROM ItemTable WHERE key = ? LIMIT 1'
DAY = 1440
WEEK = 10080
LIMIT = 1_000_000


def _config_home():
    value = os.environ.get('XDG_CONFIG_HOME', '')
    return value if os.path.isabs(value) else os.path.join(os.path.expanduser('~'), '.config')


def db_path():
    return os.path.join(_config_home(), 'Windsurf', 'User', 'globalStorage', 'state.vscdb')


def detect():
    return os.path.exists(db_path())


# the cache ----------------------------------------------------------------------------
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
    raise LimitError('unsupported', 'database')


def _lookup(connection, sql, params):
    try:
        row = connection.execute(sql, params).fetchone()
    except sqlite3.OperationalError as error:
        if 'no such table' in str(error):
            return None
        raise
    return row[0] if row else None


def _decode(value):
    """The cached JSON object: TEXT, or a BLOB as UTF-8 then UTF-16LE; None when unreadable."""
    if isinstance(value, str):
        texts = [value]
    elif isinstance(value, bytes) and len(value) <= LIMIT:
        texts = []
        for encoding in ('utf-8', 'utf-16-le'):
            try:
                texts.append(value.decode(encoding))
            except UnicodeDecodeError:
                continue
    else:
        return None
    for text in texts:
        data = None
        try:
            data = json.loads(text.strip('\x00﻿ \t\r\n'))
        except ValueError:
            pass
        if isinstance(data, dict):
            return data
    return None


# usage --------------------------------------------------------------------------------


def _dict(value):
    return value if isinstance(value, dict) else {}


def _count(value):
    value = number(value)
    return value if value is not None and float(value).is_integer() else None


def _percent(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return max(0.0, min(100.0, float(value)))


def _percent_window(label, minutes, left, reset, now):
    reset = timestamp(reset)
    if reset is None or reset <= now or left is None:
        return None                          # from an earlier period, or incomplete
    return window(label, minutes, reset, left=left, scope='Windsurf', general=False)


def _counter_window(label, usage, used_key, left_key, total_key, end, now):
    total, used, left = _count(usage.get(total_key)), _count(usage.get(used_key)), _count(usage.get(left_key))
    if not total:
        return None
    if used is None and left is not None:
        used = max(0, total - left)
    if used is None or (end is not None and end <= now):
        return None                          # unknown, or the plan has ended
    return fraction_window(label, None, min(used, total), total)


def parse(data, now=None):
    now = time.time() if now is None else now
    quota, usage = _dict(data.get('quotaUsage')), _dict(data.get('usage'))
    end = timestamp(data.get('endTimestamp'))
    daily, weekly = _percent(quota.get('dailyRemainingPercent')), _percent(quota.get('weeklyRemainingPercent'))
    windows = [_percent_window('Günlük', DAY, daily, quota.get('dailyResetAtUnix'), now),
               _percent_window('Haftalık', WEEK, weekly, quota.get('weeklyResetAtUnix'), now)]
    if daily is None:
        windows.append(_counter_window('Mesajlar', usage, 'usedMessages', 'remainingMessages', 'messages', end, now))
    if weekly is None:
        windows.append(_counter_window('Flow eylemleri', usage, 'usedFlowActions', 'remainingFlowActions',
                                       'flowActions', end, now))
    plan = data.get('planName').strip()[:80] if isinstance(data.get('planName'), str) else ''
    row = account(PROVIDER, plan=plan)
    row.windows = [item for item in windows if item]
    if not row.windows and not plan:
        raise LimitError('unsupported', 'no current quota')       # a cache from an earlier period
    return Report(accounts=[row])


def _read():
    value = read_sqlite(db_path(), [(SQL, (KEY,))])[0]
    if value is None:
        raise LimitError('no_login')
    data = _decode(value)
    if data is None:
        raise LimitError('unsupported', 'cache format')
    return parse(data)


def read(options=None):
    try:
        return _read()
    except LimitError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, IndexError, ArithmeticError, sqlite3.Error, OSError):
        pass
    raise LimitError('unsupported', 'cache format')


PROVIDER = Provider(
    id='windsurf', name='Windsurf', kind='local', hosts=(), read=read, detect=detect,
    key_hint="Reads the plan and quota Windsurf caches in its state.vscdb (read-only); no network, no API key.",
    verified=False,
    notes=('Daily and weekly quota (or message and flow-action counts on older plans) from the cache Windsurf '
           'keeps while it runs; it can be stale when Windsurf is closed, so past-period windows are dropped '
           'and none drives the panel icon. Cache layout on Linux is unverified.'),
)
