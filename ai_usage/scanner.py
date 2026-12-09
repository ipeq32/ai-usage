"""Incremental token scanner for local Claude Code and Codex CLI logs, and the other agents
described in ``ai_usage/logs``.

Claude Code writes one JSON line per API response under <profile>/projects; the Codex
CLI writes cumulative ``token_count`` events under <profile>/sessions. Both are
append-only, so every file is read once and afterwards only from the byte offset
reached last time. Results are aggregated into SQLite and kept after the CLIs delete
their own transcripts (Claude Code removes them after 30 days by default), so long
periods stay complete.

Only usage numbers, model names, timestamps and the working directory are read;
message contents are never stored.
"""

import json
import os
import re
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timedelta

from . import logs as agent_logs

COMPONENTS = ('input', 'output', 'cache_read', 'cache_write', 'cache_write_1h', 'reasoning')
DIMENSIONS = ('agent', 'profile', 'day', 'hour', 'model', 'route', 'project', 'sidechain')
SCHEMA = 2
MSG_RETENTION_DAYS = 400
_lock = threading.Lock()


def local_time(stamp):
    moment = datetime.fromisoformat(stamp.replace('Z', '+00:00')).astimezone()
    return moment.date().isoformat(), moment.hour


def read_new_lines(path, offset, wanted):
    """Complete new lines after ``offset`` that pass ``wanted``, and the new offset.

    Streams line by line, so a transcript of hundreds of MB is never held in memory;
    a trailing partial line is left for the next run.
    """
    lines = []
    with open(path, 'rb') as handle:
        handle.seek(offset)
        for line in handle:
            if not line.endswith(b'\n'):
                break
            offset += len(line)
            if wanted(line):
                lines.append(line)
    return lines, offset


# Anthropic's own message ids: msg_01 + base62, msg_bdrk_01... on Bedrock, msg_vrtx_01... on
# Vertex. Proxies that translate other providers into the Anthropic format mint their own ids
# (free-claude-code: msg_<uuid4>), and some keep the Claude model name the client asked for, so
# the id is what tells a proxied response apart.
ANTHROPIC_ID = re.compile(r'^msg_(?:(bdrk|vrtx)_)?01[0-9A-Za-z]{20,}$')


def claude_route(message, model):
    if '/' in model:
        return 'proxy'
    ident = str(message.get('id') or '')
    if not ident:
        return 'direct'
    match = ANTHROPIC_ID.match(ident)
    if match:
        return {'bdrk': 'bedrock', 'vrtx': 'vertex'}.get(match.group(1), 'direct')
    return 'proxy'


def parse_claude(path, offset):
    """Return ({message key: record}, new offset) for assistant responses."""
    lines, offset = read_new_lines(path, offset, lambda line: b'"usage"' in line and b'"assistant"' in line)
    records = {}
    for line in lines:
        try:
            data = json.loads(line)
            message = data['message']
            usage = message['usage']
            model = message.get('model') or '?'
            if model == '<synthetic>' or not isinstance(usage, dict):
                continue
            day, hour = local_time(data['timestamp'])
            write = usage.get('cache_creation_input_tokens') or 0
            write_1h = min(write, (usage.get('cache_creation') or {}).get('ephemeral_1h_input_tokens') or 0)
            thinking = (usage.get('output_tokens_details') or {}).get('thinking_tokens') or 0
            comps = [usage.get('input_tokens') or 0, usage.get('output_tokens') or 0,
                     usage.get('cache_read_input_tokens') or 0, write - write_1h, write_1h, thinking]
            if not all(isinstance(value, int) and value >= 0 for value in comps):
                continue
            # A response with several content blocks is logged once per block with the same
            # usage; message id + request id identify the response.
            key = f"{message.get('id')}:{data.get('requestId')}"
            dims = {'day': day, 'hour': hour, 'model': model, 'route': claude_route(message, model),
                    'project': data.get('cwd') or '', 'sidechain': 1 if data.get('isSidechain') else 0}
            if key in records:
                records[key]['comps'] = [max(a, b) for a, b in zip(records[key]['comps'], comps)]
            else:
                records[key] = {'dims': dims, 'comps': comps}
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return records, offset


def codex_comps(usage):
    cached = usage.get('cached_input_tokens') or 0
    return [max(0, (usage.get('input_tokens') or 0) - cached), usage.get('output_tokens') or 0, cached,
            usage.get('cache_write_input_tokens') or 0, 0, usage.get('reasoning_output_tokens') or 0]


def parse_codex(path, offset, state):
    """Return (contributions, new offset, new state) from Codex ``token_count`` events.

    Counters are cumulative per session, so usage is the difference from the previous
    event. A resumed or forked session starts with the parent's running total, so the
    first event of a file only counts its own last turn.
    """
    wanted = (b'"session_meta"', b'"turn_context"', b'"token_count"')
    lines, offset = read_new_lines(path, offset, lambda line: any(tag in line for tag in wanted))
    state = dict(state or {})
    contrib = {}
    for line in lines:
        try:
            data = json.loads(line)
            payload = data.get('payload') or {}
            kind = data.get('type')
            if kind == 'session_meta':
                provider = payload.get('model_provider') or 'openai'
                state['route'] = 'direct' if provider == 'openai' else provider
                state['project'] = payload.get('cwd') or state.get('project', '')
                continue
            if kind == 'turn_context':
                state['model'] = payload.get('model') or state.get('model')
                state['project'] = payload.get('cwd') or state.get('project', '')
                continue
            if payload.get('type') != 'token_count':
                continue
            info = payload.get('info') or {}
            total = info.get('total_token_usage')
            if not total:
                continue
            current = codex_comps(total)
            previous = state.get('prev')
            delta = [c - p for c, p in zip(current, previous)] if previous else None
            if delta is None or any(value < 0 for value in delta):
                delta = codex_comps(info.get('last_token_usage') or {})
            state['prev'] = current
            if sum(delta[:5]) <= 0:
                continue
            day, hour = local_time(data['timestamp'])
            key = (day, hour, state.get('model') or 'codex', state.get('route') or 'direct', state.get('project') or '')
            slot = contrib.setdefault(key, [0] * (len(COMPONENTS) + 1))
            for index, value in enumerate(delta):
                slot[index] += value
            slot[-1] += 1
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return contrib, offset, state


def _stat(path):
    info = os.stat(path)
    return info.st_size, info.st_mtime


def log_roots(claude_profiles, codex_profiles):
    roots = []
    for profile in claude_profiles:
        roots.append(('claude', str(profile), os.path.join(profile, 'projects')))
    for profile in codex_profiles:
        for sub in ('sessions', 'archived_sessions'):
            roots.append(('codex', str(profile), os.path.join(profile, sub)))
    return roots


def list_logs(roots):
    found = {}
    for agent, profile, root in roots:
        for directory, _, names in os.walk(root):
            for name in names:
                if not name.endswith('.jsonl'):
                    continue
                path = os.path.join(directory, name)
                try:
                    info = os.stat(path)
                except OSError:
                    continue
                found[path] = (agent, profile, info.st_size, info.st_mtime)
    return found


class TokenStore:
    """SQLite store of aggregated token usage. Safe to use from several processes."""

    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with closing(self.connect()) as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            version = conn.execute('PRAGMA user_version').fetchone()[0]
            if version != SCHEMA:
                conn.executescript('''
                    DROP TABLE IF EXISTS files; DROP TABLE IF EXISTS usage;
                    DROP TABLE IF EXISTS claude_msgs; DROP TABLE IF EXISTS codex_contrib;
                ''')
            comps = ', '.join(f'{name} INTEGER NOT NULL DEFAULT 0' for name in COMPONENTS)
            conn.executescript(f'''
                CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, agent TEXT NOT NULL, profile TEXT NOT NULL,
                    size INTEGER NOT NULL, mtime REAL NOT NULL, offset INTEGER NOT NULL, state TEXT);
                CREATE TABLE IF NOT EXISTS usage (agent TEXT NOT NULL, profile TEXT NOT NULL, day TEXT NOT NULL,
                    hour INTEGER NOT NULL, model TEXT NOT NULL, route TEXT NOT NULL, project TEXT NOT NULL,
                    sidechain INTEGER NOT NULL, {comps}, requests INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (agent, profile, day, hour, model, route, project, sidechain)) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS usage_day ON usage(day);
                CREATE TABLE IF NOT EXISTS claude_msgs (key TEXT PRIMARY KEY, owner TEXT NOT NULL, profile TEXT NOT NULL,
                    day TEXT NOT NULL, hour INTEGER NOT NULL, model TEXT NOT NULL, route TEXT NOT NULL,
                    project TEXT NOT NULL, sidechain INTEGER NOT NULL, {comps}) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS codex_contrib (file TEXT NOT NULL, day TEXT NOT NULL, hour INTEGER NOT NULL,
                    model TEXT NOT NULL, route TEXT NOT NULL, project TEXT NOT NULL, {comps},
                    requests INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (file, day, hour, model, route, project)) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS agent_msgs (key TEXT PRIMARY KEY, agent TEXT NOT NULL, profile TEXT NOT NULL,
                    day TEXT NOT NULL, hour INTEGER NOT NULL, model TEXT NOT NULL, route TEXT NOT NULL,
                    project TEXT NOT NULL, sidechain INTEGER NOT NULL, {comps}) WITHOUT ROWID;
                PRAGMA user_version = {SCHEMA};
            ''')

    def connect(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.execute('PRAGMA busy_timeout=30000')
        return conn

    @staticmethod
    def _add(conn, row, comps, requests):
        names = ', '.join(DIMENSIONS + COMPONENTS + ('requests',))
        marks = ', '.join('?' * (len(DIMENSIONS) + len(COMPONENTS) + 1))
        update = ', '.join(f'{name}={name}+excluded.{name}' for name in COMPONENTS + ('requests',))
        conn.execute(f'INSERT INTO usage ({names}) VALUES ({marks}) '
                     f'ON CONFLICT({", ".join(DIMENSIONS)}) DO UPDATE SET {update}',
                     [row[name] for name in DIMENSIONS] + list(comps) + [requests])

    def _claude(self, conn, path, profile, records):
        for key, record in records.items():
            dims, comps = record['dims'], record['comps']
            old = conn.execute(f'SELECT owner, {", ".join(COMPONENTS)}, day, hour, model, route, project, sidechain '
                               'FROM claude_msgs WHERE key=?', (key,)).fetchone()
            if old is None:
                conn.execute(f'INSERT INTO claude_msgs VALUES ({", ".join("?" * (9 + len(COMPONENTS)))})',
                             [key, path, profile, dims['day'], dims['hour'], dims['model'], dims['route'],
                              dims['project'], dims['sidechain']] + comps)
                self._add(conn, dict(dims, agent='claude', profile=profile), comps, 1)
                continue
            # Resumed and forked sessions copy earlier messages: count each response once,
            # and let a later, larger count for the same response add only the difference.
            before = list(old[1:1 + len(COMPONENTS)])
            after = [max(a, b) for a, b in zip(before, comps)]
            diff = [a - b for a, b in zip(after, before)]
            if any(diff):
                conn.execute(f'UPDATE claude_msgs SET {", ".join(f"{n}=?" for n in COMPONENTS)} WHERE key=?',
                             after + [key])
                day, hour, model, route, project, sidechain = old[1 + len(COMPONENTS):]
                self._add(conn, {'agent': 'claude', 'profile': profile, 'day': day, 'hour': hour, 'model': model,
                                 'route': route, 'project': project, 'sidechain': sidechain}, diff, 0)

    def _codex(self, conn, path, profile, contrib):
        for (day, hour, model, route, project), values in contrib.items():
            comps, requests = values[:-1], values[-1]
            self._add(conn, {'agent': 'codex', 'profile': profile, 'day': day, 'hour': hour, 'model': model,
                             'route': route, 'project': project, 'sidechain': 0}, comps, requests)
            update = ', '.join(f'{name}={name}+excluded.{name}' for name in COMPONENTS + ('requests',))
            conn.execute(f'INSERT INTO codex_contrib VALUES ({", ".join("?" * (7 + len(COMPONENTS)))}) '
                         f'ON CONFLICT(file, day, hour, model, route, project) DO UPDATE SET {update}',
                         [path, day, hour, model, route, project] + comps + [requests])

    def _forget_codex(self, conn, path, profile):
        rows = conn.execute(f'SELECT day, hour, model, route, project, {", ".join(COMPONENTS)}, requests '
                            'FROM codex_contrib WHERE file=?', (path,)).fetchall()
        for row in rows:
            day, hour, model, route, project = row[:5]
            self._add(conn, {'agent': 'codex', 'profile': profile, 'day': day, 'hour': hour, 'model': model,
                             'route': route, 'project': project, 'sidechain': 0},
                      [-value for value in row[5:-1]], -row[-1])
        conn.execute('DELETE FROM codex_contrib WHERE file=?', (path,))

    def _records(self, conn, agent, profile, records, cutoff):
        """Store what an ``ai_usage.logs`` parser returned (see that package for the rules)."""
        names = ', '.join(COMPONENTS)
        for record in records:
            if record.day < cutoff:
                continue        # older than what is kept: re-reading a file must not bring it back
            dims = {'agent': agent, 'profile': profile, 'day': record.day, 'hour': record.hour,
                    'model': record.model or '?', 'route': record.route or 'direct',
                    'project': record.project or '', 'sidechain': 1 if record.sidechain else 0}
            values = [agent_logs.count(value) for value in list(record.comps)[:len(COMPONENTS)]]
            values += [0] * (len(COMPONENTS) - len(values))
            if isinstance(record, agent_logs.Delta):
                if any(values) or record.requests:
                    self._add(conn, dims, values, record.requests)
                continue
            key = f'{agent}:{record.key}'
            old = conn.execute(f'SELECT {names}, day, hour, model, route, project, sidechain '
                               'FROM agent_msgs WHERE key=?', (key,)).fetchone()
            if old is None:
                conn.execute(f'INSERT INTO agent_msgs VALUES ({", ".join("?" * (9 + len(COMPONENTS)))})',
                             [key, agent, profile, dims['day'], dims['hour'], dims['model'], dims['route'],
                              dims['project'], dims['sidechain']] + values)
                self._add(conn, dims, values, 1)
                continue
            before = list(old[:len(COMPONENTS)])
            after = [max(a, b) for a, b in zip(before, values)]
            diff = [a - b for a, b in zip(after, before)]
            if any(diff):
                conn.execute(f'UPDATE agent_msgs SET {", ".join(f"{n}=?" for n in COMPONENTS)} WHERE key=?',
                             after + [key])
                day, hour, model, route, project, sidechain = old[len(COMPONENTS):]
                self._add(conn, {'agent': agent, 'profile': profile, 'day': day, 'hour': hour, 'model': model,
                                 'route': route, 'project': project, 'sidechain': sidechain}, diff, 0)

    def scan(self, claude_profiles, codex_profiles, progress=None, sources=None):
        """Read new log lines. ``sources``: the ``ai_usage.logs`` agents to include, by name
        (none when omitted; the service passes the enabled ones). Returns the number of files
        that changed."""
        with _lock:
            found = list_logs(log_roots(claude_profiles, codex_profiles))
            sources = sources or {}     # only what the caller names: tests never read the real home
            for agent, source in sources.items():
                try:
                    listed = list(source.files())
                except Exception:          # a source that cannot list its files is skipped
                    continue
                for path, profile in listed:
                    try:
                        size, mtime = (source.stamp or _stat)(path)
                    except OSError:
                        continue
                    found[str(path)] = (agent, str(profile), size, mtime)
            cutoff = (datetime.now() - timedelta(days=MSG_RETENTION_DAYS)).date().isoformat()
            with closing(self.connect()) as conn:
                known = {row[0]: row[1:] for row in conn.execute('SELECT path, size, mtime, offset, state FROM files')}
            jobs = []
            for path, (agent, profile, size, mtime) in found.items():
                entry = known.get(path)
                if entry and entry[0] == size and entry[1] == mtime:
                    continue
                jobs.append((path, agent, profile, size, mtime, entry))
            for index, (path, agent, profile, size, mtime, entry) in enumerate(jobs):
                offset, state = (entry[2], json.loads(entry[3] or '{}')) if entry else (0, {})
                rewritten = entry is not None and size < offset
                if rewritten:
                    offset, state = 0, {}
                data, failed = None, False
                try:
                    if agent == 'claude':
                        data, offset = parse_claude(path, offset)
                    elif agent == 'codex':
                        data, offset, state = parse_codex(path, offset, state)
                    elif agent in sources:
                        data, offset, state = sources[agent].parse(path, offset, state)
                        data = [item for item in data or []
                                if isinstance(item, (agent_logs.Record, agent_logs.Delta))]
                        state = state if isinstance(state, dict) else {}
                    else:
                        continue           # a source that was turned off
                except OSError:
                    continue               # unreadable right now (being written, removed): next time
                except Exception:
                    # a parser bug or a format change: skip this file until it changes again,
                    # never the scan of every other file
                    failed = True
                    offset, state = (entry[2], json.loads(entry[3] or '{}')) if entry and not rewritten else (0, {})
                with closing(self.connect()) as conn, conn:
                    conn.execute('BEGIN IMMEDIATE')
                    if failed:
                        pass
                    elif agent == 'claude':
                        self._claude(conn, path, profile, data)
                    elif agent == 'codex':
                        if rewritten:
                            self._forget_codex(conn, path, profile)
                        self._codex(conn, path, profile, data)
                    else:
                        self._records(conn, agent, profile, data, cutoff)
                    conn.execute('INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?)',
                                 (path, agent, profile, size, mtime, offset, json.dumps(state)))
                if progress:
                    progress(index + 1, len(jobs))
            if jobs:
                with closing(self.connect()) as conn, conn:
                    conn.execute('DELETE FROM claude_msgs WHERE day < ?', (cutoff,))
                    conn.execute('DELETE FROM agent_msgs WHERE day < ?', (cutoff,))
            return len(jobs)

    def rows(self, first_day=None, last_day=None):
        """Aggregated rows as dicts, optionally limited to an inclusive day range."""
        where, args = [], []
        if first_day:
            where.append('day >= ?')
            args.append(first_day)
        if last_day:
            where.append('day <= ?')
            args.append(last_day)
        sql = f'SELECT {", ".join(DIMENSIONS + COMPONENTS)}, requests FROM usage'
        if where:
            sql += ' WHERE ' + ' AND '.join(where)
        names = DIMENSIONS + COMPONENTS + ('requests',)
        with closing(self.connect()) as conn:
            return [dict(zip(names, row)) for row in conn.execute(sql, args)]

    def agents(self):
        """Every agent this store has ever recorded, busiest first."""
        with closing(self.connect()) as conn:
            return [row[0] for row in conn.execute(
                'SELECT agent FROM usage GROUP BY agent '
                'ORDER BY SUM(input + output + cache_read + cache_write + cache_write_1h) DESC')]

    def first_day(self):
        with closing(self.connect()) as conn:
            return conn.execute('SELECT MIN(day) FROM usage').fetchone()[0]

    def file_count(self):
        with closing(self.connect()) as conn:
            return conn.execute('SELECT COUNT(*) FROM files').fetchone()[0]
