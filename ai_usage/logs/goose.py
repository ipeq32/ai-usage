"""Goose: the append-only ``usage_ledger`` table of sessions.db.

Checked against (goose c8a5a0be, tokscale 292f84c4, ccusage 95141388):
- goose crates/goose/src/session/session_manager.rs L1237-1251: usage_ledger(id INTEGER PRIMARY KEY
  AUTOINCREMENT, session_id, created_timestamp [epoch s], model, input_tokens, output_tokens, total_tokens,
  cache_read_tokens, cache_write_tokens, cost, cost_source, is_compaction); L1050-1085: one row per response.
- session_manager.rs L2680-2760: before each new row, pre-ledger session totals are carried in once as a
  'carried_forward' row with model NULL, and sessions.accumulated_* are kept equal to the ledger sum
  (so they are never added as well).
- session_manager.rs L1178-1212 (sessions: working_dir, created_at, provider_name, parent_session_id,
  session_type), L60-77 (session_type is snake_case: 'sub_agent').
- tokscale goose.rs L1-11 and ccusage goose_paths.rs L7-41: ~/.local/share/goose/sessions/sessions.db,
  legacy ~/.local/share/Block/goose/..., or $GOOSE_PATH_ROOT/data/sessions/sessions.db.
UNVERIFIED: whether input_tokens includes the cache buckets (goose providers are not in the copies). It is
taken as including them when it is at least their sum, and as excluding them otherwise. Reasoning is not
logged; the part of total_tokens beyond prompt + output is counted as reasoning, as tokscale does.
"""

import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import Record, Source, comps, count, home, local_time, sqlite_ro, sqlite_stamp

LEDGER = ('model', 'input_tokens', 'output_tokens', 'total_tokens', 'cache_read_tokens', 'cache_write_tokens',
          'cost_source')
SESSION = ('working_dir', 'provider_name', 'created_at', 'parent_session_id', 'session_type')


def _data_home():
    value = os.environ.get('XDG_DATA_HOME')
    path = Path(value).expanduser() if value else None
    return path if path is not None and path.is_absolute() else home() / '.local' / 'share'


def _files():
    root = os.environ.get('GOOSE_PATH_ROOT')
    if root:
        folders = [Path(root).expanduser() / 'data']
    else:
        folders = [_data_home() / 'goose', home() / '.local' / 'share' / 'Block' / 'goose']
    seen = set()
    for folder in folders:
        path = folder / 'sessions' / 'sessions.db'
        if path.is_file() and os.path.realpath(path) not in seen:
            seen.add(os.path.realpath(path))
            yield str(path), str(folder)


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else ''


def _utc_seconds(value):
    """Epoch seconds from sessions.created_at ('YYYY-MM-DD HH:MM:SS' in UTC, or RFC 3339)."""
    moment = datetime.fromisoformat(_text(value).replace(' ', 'T', 1).replace('Z', '+00:00'))
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).timestamp()


def _columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info('{table}')")}


def _parse(path, offset, state):
    last = (state or {}).get('last_id')
    last = last if isinstance(last, int) and not isinstance(last, bool) else 0
    try:
        with closing(sqlite_ro(path)) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            ledger = _columns(conn, 'usage_ledger') if 'usage_ledger' in tables else set()
            if not {'id', 'session_id', 'created_timestamp'} <= ledger:
                return [], 0, {'last_id': last}
            top = conn.execute('SELECT MAX(id) FROM usage_ledger').fetchone()[0] or 0
            if top < last:
                last = 0                    # ids went back: a new database, read it from the start
            sessions = _columns(conn, 'sessions') if 'sessions' in tables else set()
            joined = 'id' in sessions
            fields = [f'l.{name}' if name in ledger else 'NULL' for name in LEDGER]
            fields += [f's.{name}' if joined and name in sessions else 'NULL' for name in SESSION]
            join = ' LEFT JOIN sessions s ON s.id = l.session_id' if joined else ''
            rows = conn.execute(f'SELECT l.id, l.session_id, l.created_timestamp, {", ".join(fields)} '
                                f'FROM usage_ledger l{join} WHERE l.id > ? ORDER BY l.id', (last,)).fetchall()
    except sqlite3.OperationalError as error:      # locked, busy or gone: try again on the next scan
        raise OSError(f'{path}: {error}') from error
    records = []
    for row in rows:
        (row_id, session_id, created, model, tokens_in, output, total, cache_read, cache_write, kind,
         working_dir, provider, session_created, parent, session_type) = row
        if isinstance(row_id, int):
            last = max(last, row_id)
        read, write, raw, output = count(cache_read), count(cache_write), count(tokens_in), count(output)
        gross = raw >= read + write
        prompt = raw if gross else raw + read + write
        reasoning = max(0, count(total) - prompt - output)
        values = comps(input=raw - read - write if gross else raw, output=output + reasoning, cache_read=read,
                       cache_write=write, reasoning=reasoning)
        if not any(values):
            continue
        stamp = created
        if kind == 'carried_forward':
            # pre-ledger totals: dated by the session's start rather than by when they were carried in
            try:
                stamp = _utc_seconds(session_created)
            except (ValueError, TypeError):
                pass
        try:
            day, hour = local_time(stamp)
        except (ValueError, TypeError, OverflowError, OSError):
            continue
        records.append(Record(f'{session_id}:{row_id}', day, hour, _text(model) or '?', values,
                              route=_text(provider).lower() or 'direct', project=_text(working_dir),
                              sidechain=1 if _text(parent) or session_type == 'sub_agent' else 0))
    return records, 0, {'last_id': last}


GOOSE = Source('goose', 'Goose', files=_files, parse=_parse, stamp=sqlite_stamp, verified=False,
               notes='Reads the append-only usage ledger; pre-ledger session totals arrive as one row with '
                     'model \'?\', and whether input includes cache is inferred per row.')
