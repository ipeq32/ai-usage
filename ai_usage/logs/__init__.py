"""Token logs of coding agents other than Claude Code and Codex (those two live in scanner.py).

Each module in this package describes one agent with a ``SOURCE`` object (see ``Source``).
The scanner finds them all with ``sources()``; a module that fails to import is skipped, and
an exception while parsing one file skips that file only, so one broken parser can never stop
the others or the Claude/Codex scan.

Conventions every parser follows:

- Token components, in this order: ``[input, output, cache_read, cache_write, cache_write_1h,
  reasoning]``.
  - ``input`` excludes cached tokens. Many logs report a prompt count that already includes
    the cache read: subtract it.
  - ``output`` includes reasoning. If a log reports thinking separately from the answer, add
    it to ``output`` too.
  - ``reasoning`` is the informational subset of ``output``; it is never billed separately.
  - ``cache_write`` is a cache write of unknown or 5-minute lifetime; ``cache_write_1h`` the
    one-hour kind.
  - All values are ints >= 0.
- ``day`` is the local date 'YYYY-MM-DD' and ``hour`` the local hour 0-23 (``local_time``).
- ``model`` is the model id as logged ('?' when unknown). ``route`` is how the request
  travelled:
  - 'direct' when the agent talked to its own vendor;
  - otherwise the lowercased provider or gateway id from the log ('anthropic', 'openrouter',
    'google', ...).
- ``project`` is the working directory when known, '' otherwise.
- ``sidechain`` is 1 for subagent or task traffic, 0 otherwise.

Two kinds of records:

- ``Record`` (the usual): one model response, with a ``key`` that stays the same however
  often the response is read again.
  - Make the key unique within the agent: prefix it with the session id when message ids
    are only unique per session.
  - The store keeps the largest value seen per key and component. So whole-file re-reads,
    files rewritten while streaming, and forked or resumed sessions that copy earlier
    messages all count once.
- ``Delta``: for stores that only keep running totals per session (no per-response rows).
  The parser keeps the last totals in ``state`` and returns only the growth since then;
  the store adds deltas as they are.

Privacy: parsers read token counts, model ids, timestamps and working directories only.
Message text is never stored or returned.
"""

import importlib
import json
import os
import pkgutil
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

COMPONENTS = ('input', 'output', 'cache_read', 'cache_write', 'cache_write_1h', 'reasoning')


@dataclass
class Record:
    key: str
    day: str
    hour: int
    model: str
    comps: list
    route: str = 'direct'
    project: str = ''
    sidechain: int = 0


@dataclass
class Delta:
    day: str
    hour: int
    model: str
    comps: list
    route: str = 'direct'
    project: str = ''
    sidechain: int = 0
    requests: int = 0


@dataclass
class Source:
    """One agent. ``files`` lists what to scan; ``parse`` reads one of those files.

    files() -> iterable of (path, profile). It must be cheap: list known folders with
    os.scandir/glob, never walk a home directory. ``profile`` names the installation (its
    data folder) so several installs can be told apart; use the agent's home folder.

    parse(path, offset, state) -> (records, offset, state). It is given:
      - offset: where the last read of this file stopped. Append-only JSONL files read on
        from there (see ``read_new_lines``); other formats return 0 and are read whole.
      - state: the dict this parser returned last time for this file ({} at first), kept
        as JSON. Use it for SQLite watermarks and running totals.
    It returns records (a list of Record and/or Delta), the new offset and the new state.

    stamp(path) -> (size, mtime): when this changes the file is parsed again. The default
    is os.stat. SQLite sources include the -wal file, which changes before the database
    file does.
    """
    agent: str                       # id, e.g. 'gemini'; also the colour/legend key
    name: str                        # shown in the legend, e.g. 'Gemini CLI'
    files: callable
    parse: callable
    stamp: callable = None
    verified: bool = False           # checked against real logs on a developer machine
    notes: str = ''                  # caveats for the README support table
    extra: dict = field(default_factory=dict)


def sources():
    """Every agent module in this package that imports cleanly, by agent id."""
    found = {}
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith('_'):
            continue
        try:
            module = importlib.import_module(f'{__name__}.{info.name}')
        except Exception:     # a broken parser must not stop the others
            continue
        for value in vars(module).values():
            if isinstance(value, Source):
                found[value.agent] = value
    return found


# helpers ----------------------------------------------------------------------------


def home():
    return Path(os.path.expanduser('~'))


def env_path(name, default):
    """A folder from an environment variable, else ``default``."""
    value = os.environ.get(name)
    return Path(value).expanduser() if value else Path(default).expanduser()


def local_time(value):
    """(day, hour) in local time from an ISO string, epoch seconds or epoch milliseconds."""
    if isinstance(value, str):
        moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if moment.tzinfo is not None:
            moment = moment.astimezone()
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        moment = datetime.fromtimestamp(value / 1000 if value > 1e12 else value)
    else:
        raise ValueError('no timestamp')
    return moment.date().isoformat(), moment.hour


def count(value):
    """A token count from a log value: ints and int-valued floats >= 0, else 0."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return value if isinstance(value, int) and value >= 0 else 0


def comps(input=0, output=0, cache_read=0, cache_write=0, cache_write_1h=0, reasoning=0):
    return [count(input), count(output), count(cache_read), count(cache_write), count(cache_write_1h),
            count(reasoning)]


def read_new_lines(path, offset, wanted=None, limit=64 * 1024 * 1024):
    """Complete lines appended since ``offset``. Returns (lines, new offset). A partly
    written last line is left for the next read. ``wanted(line_bytes)`` can skip lines
    cheaply before they are decoded."""
    lines = []
    with open(path, 'rb') as handle:
        handle.seek(offset)
        data = handle.read(limit)
    end = data.rfind(b'\n')
    if end < 0:
        # one line longer than ``limit`` (a pasted file, an image): skip past it rather than
        # wait for it forever; the next read starts inside it and that piece does not parse
        return lines, offset + len(data) if len(data) >= limit else offset
    for line in data[:end].split(b'\n'):
        if line and (wanted is None or wanted(line)):
            lines.append(line)
    return lines, offset + end + 1


def read_json_file(path, limit=256 * 1024 * 1024):
    with open(path, 'rb') as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError('file too large')
    return json.loads(data)


def sqlite_ro(path, timeout=2.0):
    """Open another program's SQLite database read-only, changing nothing on disk: no write
    lock, no -wal/-shm files of our own, no read marks in the owner's -shm. Never copy or
    modify these databases.

    - A WAL database whose program is closed (no -wal/-shm beside it) is opened immutable:
      even a read-only open would create both sidecars.
    - A WAL database whose program runs (both sidecars present) is opened read-only with
      ``readonly_shm=1``; a plain reader would write its read marks into the owner's -shm.
    - A rollback-journal database is opened read-only."""
    path = Path(path).resolve()
    uri = path.as_uri() + '?mode=ro' + {'closed': '&immutable=1', 'live': '&readonly_shm=1'}.get(wal_state(path), '')
    conn = sqlite3.connect(uri, uri=True, timeout=timeout)
    conn.execute('PRAGMA query_only=1')
    return conn


def wal_state(path):
    """'closed' or 'live' for a WAL-mode database (header bytes 18-19 are 2), else ''."""
    try:
        with open(path, 'rb') as handle:
            header = handle.read(20)
    except OSError:
        return ''
    if len(header) < 20 or not header.startswith(b'SQLite format 3\x00') or 2 not in header[18:20]:
        return ''
    live = os.path.exists(f'{path}-wal') and os.path.exists(f'{path}-shm')
    return 'live' if live else 'closed'


def sqlite_stamp(path):
    """Change marker for a SQLite database: the database and its write-ahead log."""
    size, mtime = 0, 0.0
    for name in (str(path), str(path) + '-wal'):
        try:
            info = os.stat(name)
        except OSError:
            continue
        size += info.st_size
        mtime = max(mtime, info.st_mtime)
    return size, mtime
