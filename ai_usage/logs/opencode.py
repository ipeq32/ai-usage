"""OpenCode and Kilo CLI: SQLite stores plus OpenCode's legacy JSON message files.

Checked against (opencode 0e0d3886, tokscale 292f84c4, ccusage 95141388):
- opencode core/src/session/sql.ts L28-105: session_v2(id, parent_id, directory, ...) and
  session_message(id, session_id, type, seq, time_created, time_updated, data); data omits id and type.
- opencode schema/src/session-message.ts L225-254 (assistant: model{id,providerID}, time.created ms,
  tokens), L256-292 (compaction rows carry the compaction request's own usage); token-usage.ts L6-18
  (input, output, reasoning, cache{read,write}; total() adds all five, so output excludes reasoning).
- opencode v1/session.ts L453-485: v1 rows and legacy files carry role, modelID, providerID,
  path{cwd,root}, time.created and the same tokens; database.ts L77: a relative path is under the data dir.
- tokscale opencode_schema.rs L351-420 (v2 `session_message` joined to `session_v2`/`session`, v1
  `message` + `session.directory`), L439-500 (incremental reads on time_updated, inclusive bound),
  L993-1002 (key: the embedded id, else the row id), L1074-1114 (v1/v2 overlap also merged by usage
  fingerprint); opencode.rs L63-100 (legacy files need role 'assistant', keyed by their id).
- tokscale kilo.rs L1-29, opencode_schema.rs L321-338 and L623-640: Kilo CLI keeps the `message` table in
  kilo.db, possibly without time columns; migrated 'legacy' rows carry no tokens.
- ccusage opencode_paths.rs L9-27 ($XDG_DATA_HOME/opencode), kilo_paths.rs L7-31 (~/.local/share/kilo).
UNVERIFIED: OPENCODE_DB and opencode-<channel>.db (cli/src/database-path.ts is not in the copies), and
whether every build's tokens.input excludes cache and tokens.output excludes reasoning.
"""

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from . import Record, Source, comps, count, home, local_time, read_json_file, sqlite_ro, sqlite_stamp

# Rows are read again from a little before the highest time_updated seen: a commit from another
# process can land with a slightly older stamp. Reading a row twice is harmless (max-merge per key).
MARGIN_MS = 5 * 60 * 1000
TABLES = (('session_message', ('session_v2', 'session'), True), ('message', ('session',), False))


def _data_home():
    value = os.environ.get('XDG_DATA_HOME')
    path = Path(value).expanduser() if value else None
    return path if path is not None and path.is_absolute() else home() / '.local' / 'share'


def _entries(folder):
    try:
        with os.scandir(folder) as found:
            return list(found)
    except OSError:
        return []


def _opencode_files():
    data = _data_home() / 'opencode'
    databases = []
    configured = os.environ.get('OPENCODE_DB')
    if configured and configured != ':memory:':
        path = Path(configured).expanduser()
        databases.append(path if path.is_absolute() else data / path)
    databases.append(data / 'opencode.db')
    databases += sorted(Path(entry.path) for entry in _entries(data)
                        if entry.name.startswith('opencode-') and entry.name.endswith('.db'))
    seen = set()
    for path in databases:
        if path.is_file() and os.path.realpath(path) not in seen:
            seen.add(os.path.realpath(path))
            yield str(path), str(path.parent)
    for session in _entries(data / 'storage' / 'message'):
        if not session.is_dir():
            continue
        for entry in _entries(session.path):
            if entry.name.endswith('.json') and entry.is_file():
                yield entry.path, str(data)


def _kilo_files():
    data = _data_home() / 'kilo'
    if (data / 'kilo.db').is_file():
        yield str(data / 'kilo.db'), str(data)


def _values(tokens_in, output, reasoning, cache_read, cache_write):
    reasoning = count(reasoning)
    return comps(input=tokens_in, output=count(output) + reasoning, cache_read=cache_read,
                 cache_write=cache_write, reasoning=reasoning)


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else ''


def _route(provider):
    return _text(provider).lower() or 'direct'


def _columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info('{table}')")}


def _query(conn, tables, table, session_tables, v2, mark):
    """SQL and arguments for one message table, or None when the table lacks what is needed."""
    columns = _columns(conn, table)
    if not {'id', 'data'} <= columns:
        return None
    session = next((name for name in session_tables if name in tables), None)
    session_columns = _columns(conn, session) if session and 'session_id' in columns else set()
    if 'id' not in session_columns:
        session_columns = set()

    def data(path):
        return f"json_extract(m.data, '{path}')"

    def column(name):
        return f'm.{name}' if name in columns else 'NULL'

    def joined(name):
        return f's.{name}' if name in session_columns else 'NULL'

    fields = ['m.id', data('$.id'), column('time_updated'), column('time_created'), data('$.time.created'),
              data('$.modelID'), data('$.model.id'), data('$.providerID'), data('$.model.providerID'),
              data('$.tokens.input'), data('$.tokens.output'), data('$.tokens.reasoning'),
              data('$.tokens.cache.read'), data('$.tokens.cache.write'), data('$.path.cwd'), data('$.path.root'),
              joined('directory'), joined('parent_id')]
    where, args = [], []
    if mark is not None and 'time_updated' in columns:
        where.append('m.time_updated >= ?')
        args.append(mark - MARGIN_MS)
    if v2 and 'type' in columns:
        where.append("m.type IN ('assistant', 'compaction')")
    # json_valid first: json_extract fails the whole query on one malformed row
    where.append('json_valid(m.data)')
    if not (v2 and 'type' in columns):
        where.append(f"{data('$.role')} = 'assistant'")
    where.append(f"{data('$.tokens')} IS NOT NULL")
    join = f' LEFT JOIN "{session}" s ON s.id = m.session_id' if session_columns else ''
    sql = f'SELECT {", ".join(fields)} FROM "{table}" m{join} WHERE {" AND ".join(where)}'
    return sql, args


def _parse_db(path, state):
    marks = dict((state or {}).get('marks') or {})
    fallback = None
    records, fingerprints = [], {}
    try:
        with closing(sqlite_ro(path)) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            batches = []
            for table, session_tables, v2 in TABLES:
                mark = marks.get(table)
                mark = mark if isinstance(mark, int) and not isinstance(mark, bool) else None
                query = _query(conn, tables, table, session_tables, v2, mark) if table in tables else None
                if query:
                    batches.append((table, v2, conn.execute(*query).fetchall()))
    except sqlite3.OperationalError as error:      # locked, busy or gone: try again on the next scan
        raise OSError(f'{path}: {error}') from error
    now_ms = int(time.time() * 1000)
    for table, v2, rows in batches:
        newest = marks.get(table) if isinstance(marks.get(table), int) else None
        for row in rows:
            (row_id, embedded_id, updated, created_column, created, model_v1, model_v2, provider_v1, provider_v2,
             tokens_in, output, reasoning, cache_read, cache_write, cwd, root, directory, parent) = row
            if isinstance(updated, int) and not isinstance(updated, bool):
                newest = max(newest or 0, min(updated, now_ms))
            values = _values(tokens_in, output, reasoning, cache_read, cache_write)
            if not any(values):
                continue                                  # streaming placeholders, Kilo's migrated 'legacy' rows
            stamp = created if created is not None else created_column
            if stamp is None:
                if fallback is None:
                    fallback = os.stat(path).st_mtime
                stamp = fallback
            try:
                day, hour = local_time(stamp)
            except (ValueError, TypeError, OverflowError, OSError):
                continue
            key = _text(embedded_id) or str(row_id)
            model = _text(model_v1) or _text(model_v2) or '?'
            provider = _text(provider_v1) or _text(provider_v2)
            # v2 may hold copies of v1 messages; skip a v1 row whose usage equals a v2 row's exactly
            fingerprint = (stamp, model, provider, tuple(values))
            if v2:
                fingerprints.setdefault(fingerprint, key)
            elif fingerprints.get(fingerprint, key) != key:
                continue
            records.append(Record(key, day, hour, model, values, route=_route(provider),
                                  project=_text(directory) or _text(cwd) or _text(root),
                                  sidechain=1 if _text(parent) else 0))
        if newest is not None:
            marks[table] = newest
    return records, 0, {'marks': marks}


def _parse_json(path):
    data = read_json_file(path)
    if not isinstance(data, dict) or data.get('role') != 'assistant' or not isinstance(data.get('tokens'), dict):
        return []
    tokens = data['tokens']
    cache = tokens.get('cache') if isinstance(tokens.get('cache'), dict) else {}
    values = _values(tokens.get('input'), tokens.get('output'), tokens.get('reasoning'),
                     cache.get('read'), cache.get('write'))
    if not any(values):
        return []
    try:
        day, hour = local_time((data.get('time') or {}).get('created'))
    except (ValueError, TypeError, AttributeError, OverflowError, OSError):
        return []
    model = data.get('model') if isinstance(data.get('model'), dict) else {}
    where = data.get('path') if isinstance(data.get('path'), dict) else {}
    return [Record(_text(data.get('id')) or Path(path).stem, day, hour,
                   _text(data.get('modelID')) or _text(model.get('id')) or '?', values,
                   route=_route(_text(data.get('providerID')) or _text(model.get('providerID'))),
                   project=_text(where.get('cwd')) or _text(where.get('root')))]


def _parse(path, offset, state):
    if path.endswith('.json'):
        return _parse_json(path), 0, {}
    return _parse_db(path, state)


OPENCODE = Source('opencode', 'OpenCode', files=_opencode_files, parse=_parse, stamp=sqlite_stamp, verified=False,
                  notes='Reads the SQLite store (v1 and v2 tables) and legacy JSON message files, counting each '
                        'message id once; reasoning is logged apart from output and added to it.')
KILO = Source('kilo', 'Kilo CLI', files=_kilo_files, parse=_parse, stamp=sqlite_stamp, verified=False,
              notes='Kilo CLI keeps OpenCode\'s schema in kilo.db; a database without time_updated is read '
                    'whole whenever it changes.')
