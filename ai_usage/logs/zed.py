"""Zed: the agent panel's threads database (``<data dir>/threads/threads.db``).

Checked against zed 9d874209 (crates/…):
- agent/src/db.rs:460-475 the database is <data_dir>/threads/threads.db with
  threads(id TEXT PRIMARY KEY, summary, updated_at TEXT, data_type TEXT, data BLOB); L477-501 later
  columns parent_id, folder_paths, folder_paths_order, created_at.
- db.rs:528-609 save_thread_sync: one row per thread, rewritten whole on every save (ON CONFLICT DO
  UPDATE); ``data`` is the zstd-compressed JSON of DbThread plus ``version``; updated_at is
  ``thread.updated_at.to_rfc3339()``; parent_id comes from the thread's subagent_context; folder_paths and
  folder_paths_order are PathList.serialize(). L374-401 data_type is 'json' or 'zstd'.
- db.rs:56-96 DbThread carries cumulative_token_usage, request_token_usage and model;
  legacy_thread.rs:46-49 model is {provider, model}.
- language_model_core.rs:564-582 TokenUsage {input_tokens, output_tokens, cache_creation_input_tokens,
  cache_read_input_tokens}, each left out of the JSON when 0.
- thread.rs:2573-2605 accumulate_token_usage adds every request's usage to cumulative_token_usage once
  (the per-field maximum of its streamed updates); compaction requests too (L3605-3623).
  L2631-2642 record_request_usage overwrites request_token_usage per user message, so that map holds only
  the last request of a turn and is not used here.
- Input excludes the cache and output includes reasoning in Zed's TokenUsage: open_ai completion.rs:1669-1681
  and language_model_core chat_completion.rs:247-261 subtract the cached tokens; google_ai
  completion.rs:504-517 subtracts them and adds thoughts to output; anthropic completion.rs:963-966 passes
  Anthropic's usage, whose input_tokens already leave the cache out.
- thread.rs:4503 is where updated_at moves (when an agent message is added), so a row counts as changed when
  (updated_at, length(data)) changes. db.rs:503-514 the columns added later are stored after the blob, so
  the listing reads only id, updated_at and length(data).
- A subagent's row (parent_id set) carries its own totals and is counted as a side chain: the parent's
  cumulative_token_usage grows only in accumulate_token_usage, called at thread.rs:2608 and L3621 from the
  thread's own completions, and tools/spawn_agent_tool.rs mentions no usage.
- Growth is attributed to the thread's model at the time of reading (DbThread keeps one model).
- paths.rs:144-167 data_dir: ~/Library/Application Support/Zed on macOS; on Linux $FLATPAK_XDG_DATA_HOME,
  else the XDG data folder, then 'zed'. util path_list.rs:96-139 folder_paths are newline separated and
  folder_paths_order lists each path's original position.
UNVERIFIED: whether compaction usage moves updated_at (the blob length catches it either way); the subagent
claim rests on the two call sites and a search of the spawn tool, not on a full trace; whether threads imported
from elsewhere carry usage (tokscale skips an `imported` flag that the agent crate at this commit does not
have); the Flatpak build's data folder (the manifest does not set FLATPAK_XDG_DATA_HOME), so it is not read;
threads of Zed's first agent (an older LMDB store) are not read.
"""

import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from . import Delta, Source, comps, count, home, local_time, sqlite_ro, sqlite_stamp

LIMIT = 32 * 1024 * 1024            # decoded thread JSON, as tokscale caps it
FRACTION = re.compile(r'(\.\d{6})\d+')   # chrono writes up to 9 digits; Python 3.10 reads 6
FIELDS = ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens')


def _zstd():
    try:
        from compression import zstd           # Python 3.14+
    except ImportError:
        return None
    return zstd


def _root():
    if sys.platform == 'darwin':
        return home() / 'Library' / 'Application Support' / 'Zed'
    value = os.environ.get('XDG_DATA_HOME')
    base = Path(value).expanduser() if value else None
    return (base if base is not None and base.is_absolute() else home() / '.local' / 'share') / 'zed'


def files():
    if _zstd() is None:
        return []                              # every thread Zed saves is zstd-compressed
    root = _root()
    path = root / 'threads' / 'threads.db'
    return [(str(path), str(root))] if path.is_file() else []


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else ''


def _project(paths, order):
    """The first folder in the order the user opened them, '' when unknown."""
    folders = [line.strip() for line in (paths or '').split('\n') if line.strip()] if isinstance(paths, str) else []
    if not folders:
        return ''
    try:
        positions = [int(part) for part in (order or '').split(',')]
    except ValueError:
        positions = []
    if len(positions) != len(folders):
        return folders[0]
    return min(zip(positions, folders))[1]


def _decode(kind, data):
    """The thread's JSON bytes, or None when it cannot be read within the cap."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return None
    kind = _text(kind).lower()
    if kind == 'json':
        return bytes(data) if len(data) <= LIMIT else None
    zstd = _zstd()
    if kind != 'zstd' or zstd is None:
        return None
    decompressor = zstd.ZstdDecompressor()
    try:
        raw = decompressor.decompress(bytes(data), max_length=LIMIT)
    except zstd.ZstdError:
        return None
    return raw if decompressor.eof else None


def _thread(kind, data):
    """(totals, model, provider) from a thread blob; None when unreadable. Message text is parsed with the
    rest of the JSON and dropped here."""
    raw = _decode(kind, data)
    if raw is None:
        return None
    try:
        thread = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(thread, dict):
        return None
    usage = thread.get('cumulative_token_usage')
    usage = usage if isinstance(usage, dict) else {}
    model = thread.get('model') if isinstance(thread.get('model'), dict) else {}
    return [count(usage.get(name)) for name in FIELDS], _text(model.get('model')), _text(model.get('provider'))


def _route(provider):
    provider = provider.lower()
    return 'direct' if provider in ('', 'zed.dev') else provider


def _valid(entry):
    return (isinstance(entry, list) and len(entry) == 2 + len(FIELDS)
            and all(isinstance(value, int) and not isinstance(value, bool) for value in entry[1:]))


def parse(path, offset, state):
    known = (state or {}).get('threads')
    known = {key: value for key, value in known.items() if _valid(value)} if isinstance(known, dict) else {}
    seen, records = {}, []
    try:
        with closing(sqlite_ro(path)) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info('threads')")}
            if not {'id', 'updated_at', 'data_type', 'data'} <= columns:
                return [], 0, {'threads': {}}
            optional = [name if name in columns else 'NULL' for name in ('parent_id', 'folder_paths',
                                                                          'folder_paths_order')]
            # Only columns stored before the blob: length() reads its size from the record header, while
            # the later columns (parent_id, folder paths) sit after it and would walk every thread's
            # overflow pages (db.rs:503-514). They are read with the blob, for changed rows only.
            rows = conn.execute('SELECT id, updated_at, length(data) FROM threads').fetchall()
            for ident, updated, size in rows:
                if not isinstance(ident, str) or not isinstance(updated, str) or not isinstance(size, int):
                    continue
                before = known.get(ident)
                if before is not None and before[0] == updated and before[1] == size:
                    seen[ident] = before
                    continue
                row = conn.execute(f'SELECT data_type, data, {", ".join(optional)} FROM threads WHERE id = ?',
                                   (ident,)).fetchone()
                parent = paths = order = None
                if row:
                    parent, paths, order = row[2:]
                parsed = _thread(*row[:2]) if row else None
                if parsed is None:
                    # unreadable: remember the row so it is not decoded again until it changes
                    seen[ident] = [updated, size] + (before[2:] if before else [0] * len(FIELDS))
                    continue
                totals, model, provider = parsed
                seen[ident] = [updated, size] + totals
                if before is None:
                    growth = totals                     # first sight: the thread's whole history
                elif any(now < old for now, old in zip(totals, before[2:])):
                    continue                            # shrank (a replaced thread): rebase, count nothing
                else:
                    growth = [now - old for now, old in zip(totals, before[2:])]
                if not any(growth):
                    continue
                try:
                    day, hour = local_time(FRACTION.sub(r'\1', updated))
                except (ValueError, TypeError, OverflowError, OSError):
                    continue
                tokens_in, output, cache_read, cache_write = growth
                records.append(Delta(day, hour, model or '?',
                                     comps(input=tokens_in, output=output, cache_read=cache_read,
                                           cache_write=cache_write),
                                     route=_route(provider), project=_project(paths, order),
                                     sidechain=1 if _text(parent) else 0))
    except sqlite3.OperationalError as error:      # locked, busy or gone: try again on the next scan
        raise OSError(f'{path}: {error}') from error
    return records, 0, {'threads': seen}


SOURCE = Source('zed', 'Zed', files=files, parse=parse, stamp=sqlite_stamp, verified=False,
                notes='Zed keeps running totals per agent thread, so growth is dated by the thread\'s last '
                      'update and request counts are unknown; the first read dates each thread\'s whole history '
                      'that way. Reading the compressed threads needs Python 3.14 (compression.zstd).')
