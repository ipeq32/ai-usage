"""Token-log sources added in the second sweep (ai_usage/logs): Zed, Continue, Xum (Mux) and Kode.

Every test runs in a temporary home with the agents' environment variables cleared, so the real home
directory is never read. Fixture threads carry a sentinel message text that must never reach a record or
the token store.
"""

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from ai_usage import logs
from ai_usage.logs import kode, zed
from ai_usage.logs import mux as mux_logs
from ai_usage.scanner import TokenStore

try:
    from compression import zstd as ZSTD
except ImportError:            # Python < 3.14: Zed's compressed threads cannot be read
    ZSTD = None

AGENT_ENV = ('XDG_DATA_HOME', 'FLATPAK_XDG_DATA_HOME', 'CONTINUE_GLOBAL_DIR', 'XDG_CONFIG_HOME', 'XUM_ROOT', 'MUX_ROOT', 'KODE_CONFIG_DIR',
             'ANYKODE_CONFIG_DIR')
SECRET = 'SENTINEL-PRIVATE-TEXT'
NAMES = ('input', 'output', 'cache_read', 'cache_write', 'reasoning', 'requests')


def bump(path, seconds=5):
    """Move a file's mtime forward, so a rewrite within the same second is still seen as a change."""
    moment = os.stat(path).st_mtime + seconds
    os.utime(path, (moment, moment))


class Home(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / 'home'
        self.home.mkdir()
        env = {name: value for name, value in os.environ.items() if name not in AGENT_ENV}
        env['HOME'] = str(self.home)
        self.env = patch.dict(os.environ, env, clear=True)
        self.env.start()
        self.store_path = Path(self.tmp.name) / 'store' / 'tokens.sqlite3'
        self.store = TokenStore(str(self.store_path))

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def scan(self, source):
        return self.store.scan([], [], sources={source.agent: source})

    def totals(self, agent, **where):
        rows = [row for row in self.store.rows() if row['agent'] == agent
                and all(row[name] == value for name, value in where.items())]
        return {name: sum(row[name] for row in rows) for name in NAMES}

    def assertUntouched(self, path, before):
        """The database is byte for byte what it was, and no journal or WAL files were left next to it."""
        self.assertEqual(Path(path).read_bytes(), before)
        for suffix in ('-wal', '-shm', '-journal'):
            self.assertFalse(os.path.exists(str(path) + suffix), suffix)

    def assertNoSecret(self, records=()):
        for record in records:
            self.assertNotIn(SECRET, repr(record))
        self.assertNotIn(SECRET.encode(), self.store_path.read_bytes())


class Discovery(Home):
    def test_missing_folders_list_nothing_and_sources_register(self):
        found = logs.sources()
        for source in (zed.SOURCE, mux_logs.SOURCE, kode.SOURCE):
            self.assertEqual(list(source.files()), [], source.agent)
            self.assertFalse(source.verified)
            self.assertTrue(source.notes)
            self.assertIs(found.get(source.agent), source)


# Zed -----------------------------------------------------------------------------------------------


def rfc3339(hours_ago, nanos=True):
    moment = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    text = moment.strftime('%Y-%m-%dT%H:%M:%S')
    return text + ('.123456789' if nanos else '') + '+00:00'


def thread_json(usage, provider='zed.dev', model='claude-sonnet-4-5', parent=None):
    data = {'title': SECRET, 'version': '0.3.0', 'updated_at': rfc3339(1),
            'messages': [{'User': {'id': 'u1', 'content': [{'Text': SECRET}]}},
                         {'Agent': {'content': [{'Text': SECRET}], 'tool_results': {}}}],
            'cumulative_token_usage': usage,
            'request_token_usage': {'u1': {'input_tokens': 1, 'output_tokens': 1}},
            'model': {'provider': provider, 'model': model} if provider else None}
    if parent:
        data['subagent_context'] = {'parent_thread_id': parent}
    return json.dumps(data).encode()


def compress(raw):
    return ZSTD.compress(raw)


@unittest.skipIf(ZSTD is None, 'compression.zstd needs Python 3.14')
class Zed(Home):
    def setUp(self):
        super().setUp()
        self.root = self.home / '.local' / 'share' / 'zed'
        (self.root / 'threads').mkdir(parents=True)
        self.db = self.root / 'threads' / 'threads.db'
        with closing(sqlite3.connect(self.db)) as conn, conn:
            # the table as Zed creates it, then its later columns (db.rs:466-501)
            conn.executescript('''
                CREATE TABLE threads (id TEXT PRIMARY KEY, summary TEXT NOT NULL, updated_at TEXT NOT NULL,
                                      data_type TEXT NOT NULL, data BLOB NOT NULL);
                ALTER TABLE threads ADD COLUMN parent_id TEXT;
                ALTER TABLE threads ADD COLUMN folder_paths TEXT;
                ALTER TABLE threads ADD COLUMN folder_paths_order TEXT;
                ALTER TABLE threads ADD COLUMN created_at TEXT;
            ''')
            self.put(conn, 'T1', 'zstd', compress(thread_json(
                {'input_tokens': 1000, 'output_tokens': 200, 'cache_read_input_tokens': 9000,
                 'cache_creation_input_tokens': 300})), hours_ago=30, paths='/w/a\n/w/b', order='1,0')
            self.put(conn, 'T2', 'json', thread_json({'input_tokens': 50, 'output_tokens': 5}, provider='anthropic',
                                                     model='claude-opus-4-5'), hours_ago=2)
            self.put(conn, 'T3', 'zstd', compress(thread_json({'input_tokens': 7, 'output_tokens': 3},
                                                              parent='T1')), hours_ago=2, parent='T1')
            self.put(conn, 'T4', 'zstd', b'not zstd at all', hours_ago=2)
            self.put(conn, 'T5', 'zstd', compress(b'{"messages": [], "model": null}'), hours_ago=2)

    @staticmethod
    def put(conn, ident, kind, data, hours_ago, parent=None, paths=None, order=None):
        stamp = rfc3339(hours_ago)
        conn.execute('INSERT INTO threads (id, parent_id, folder_paths, folder_paths_order, summary, updated_at, '
                     'data_type, data, created_at) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                     'updated_at = excluded.updated_at, data_type = excluded.data_type, data = excluded.data',
                     (ident, parent, paths, order, SECRET, stamp, kind, data, stamp))

    def test_files_follow_xdg_data_home(self):
        self.assertEqual(list(zed.SOURCE.files()), [(str(self.db), str(self.root))])
        os.environ['XDG_DATA_HOME'] = 'relative/data'            # not absolute: ignored, as Zed's dirs crate does
        self.assertEqual(list(zed.SOURCE.files()), [(str(self.db), str(self.root))])
        os.environ['XDG_DATA_HOME'] = str(self.home / 'xdg')
        self.assertEqual(list(zed.SOURCE.files()), [])
        with patch.object(zed, '_zstd', lambda: None):
            os.environ.pop('XDG_DATA_HOME')
            self.assertEqual(list(zed.SOURCE.files()), [])          # no zstd: nothing listed

    def test_cumulative_totals_routes_projects_and_side_chains(self):
        before = self.db.read_bytes()
        self.assertEqual(self.scan(zed.SOURCE), 1)
        self.assertUntouched(self.db, before)
        self.assertEqual(self.totals('zed'), {'input': 1057, 'output': 208, 'cache_read': 9000, 'cache_write': 300,
                                              'reasoning': 0, 'requests': 0})
        direct = self.totals('zed', route='direct', model='claude-sonnet-4-5', project='/w/b', sidechain=0)
        self.assertEqual((direct['input'], direct['cache_read']), (1000, 9000))   # first in the user's order
        self.assertEqual(self.totals('zed', route='anthropic', model='claude-opus-4-5')['output'], 5)
        self.assertEqual(self.totals('zed', sidechain=1)['input'], 7)
        day, hour = logs.local_time(rfc3339(30, nanos=False))
        self.assertEqual(self.totals('zed', day=day, hour=hour)['input'], 1000)   # dated by updated_at
        self.assertNoSecret()

    def test_growth_counts_once_and_unchanged_rows_are_not_decoded(self):
        records, _, state = zed.parse(str(self.db), 0, {})
        self.assertNoSecret(records)
        self.assertEqual(sorted(state['threads']), ['T1', 'T2', 'T3', 'T4', 'T5'])
        self.assertEqual(sum(record.comps[0] for record in records), 1057)
        decoded = []
        real = zed._thread
        with patch.object(zed, '_thread', lambda *row: decoded.append(row) or real(*row)):
            again, _, same = zed.parse(str(self.db), 0, state)
        self.assertEqual((again, decoded, same), ([], [], state))
        # usage from a compaction: the blob changes, updated_at does not
        stamp = state['threads']['T1'][0]
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute('UPDATE threads SET data = ? WHERE id = ?', (compress(thread_json(
                {'input_tokens': 1500, 'output_tokens': 260, 'cache_read_input_tokens': 9000,
                 'cache_creation_input_tokens': 300, 'extra': 'x' * 40})), 'T1'))
        with patch.object(zed, '_thread', lambda *row: decoded.append(row) or real(*row)):
            grown, _, state = zed.parse(str(self.db), 0, state)
        self.assertEqual(len(decoded), 1)
        self.assertEqual(state['threads']['T1'][0], stamp)
        self.assertEqual([record.comps[:4] for record in grown], [[500, 60, 0, 0]])
        # through the store: the first scan, then the growth, then a shrink that counts nothing
        self.scan(zed.SOURCE)
        self.assertEqual(self.totals('zed')['input'], 1557)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            self.put(conn, 'T2', 'json', thread_json({'input_tokens': 80, 'output_tokens': 9}, provider='anthropic',
                                                     model='claude-opus-4-5'), hours_ago=1)
        bump(self.db)
        self.assertEqual(self.scan(zed.SOURCE), 1)
        self.assertEqual(self.totals('zed')['input'], 1587)
        self.assertEqual(self.totals('zed', model='claude-opus-4-5')['output'], 9)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            self.put(conn, 'T2', 'json', thread_json({'input_tokens': 10, 'output_tokens': 1}, provider='anthropic',
                                                     model='claude-opus-4-5'), hours_ago=0)
        bump(self.db, 10)
        self.assertEqual(self.scan(zed.SOURCE), 1)
        self.assertEqual(self.totals('zed')['input'], 1587)
        self.assertNoSecret()

    def test_unreadable_rows_are_skipped_and_remembered(self):
        records, _, state = zed.parse(str(self.db), 0, {})
        self.assertEqual(state['threads']['T4'][2:], [0, 0, 0, 0])
        self.assertEqual({record.project for record in records}, {'/w/b', ''})
        # an oversized payload is refused rather than decoded whole
        with patch.object(zed, 'LIMIT', 64):
            self.assertIsNone(zed._decode('zstd', compress(b'{"a": "' + b'y' * 500 + b'"}')))
            self.assertIsNone(zed._decode('json', b'{"a": "' + b'y' * 500 + b'"}'))
        self.assertIsNone(zed._decode('lz4', b'{}'))

    def test_a_locked_database_is_tried_again_later(self):
        holder = sqlite3.connect(self.db, isolation_level=None)
        quick = patch.object(zed, 'sqlite_ro', lambda path: logs.sqlite_ro(path, timeout=0.1))
        try:
            quick.start()
            holder.execute('BEGIN EXCLUSIVE')
            with self.assertRaises(OSError):
                zed.parse(str(self.db), 0, {})
            self.assertEqual(self.scan(zed.SOURCE), 1)
            self.assertEqual(self.store.file_count(), 0)          # skipped, not recorded as read
        finally:
            quick.stop()
            holder.execute('ROLLBACK')
            holder.close()
        self.scan(zed.SOURCE)
        self.assertEqual(self.totals('zed')['input'], 1057)

    def test_project_order(self):
        self.assertEqual(zed._project('/a\n/b\n/c', '2,0,1'), '/b')
        self.assertEqual(zed._project('/a\n/b', 'x'), '/a')
        self.assertEqual(zed._project(None, None), '')


# Mux / Xum -----------------------------------------------------------------------------------------


def bucket(tokens):
    return {'tokens': tokens, 'cost_usd': 0.01}


def usage(input=0, cached=0, create=0, output=0, reasoning=0, create_1h=None):
    data = {'input': bucket(input), 'cached': bucket(cached), 'cacheCreate': bucket(create),
            'output': bucket(output), 'reasoning': bucket(reasoning), 'model': SECRET}
    if create_1h is not None:
        data['cacheCreate1hTokens'] = create_1h
    return data


def ledger(by_model, rolled=None):
    data = {'version': 1, 'byModel': by_model,
            'lastRequest': {'model': 'anthropic:claude-opus-4-6', 'usage': usage(1), 'timestamp': 1},
            'tokenStatsCache': {'version': 1, 'consumers': [{'name': SECRET}]}}
    if rolled is not None:
        data['rolledUpFrom'] = rolled
    return data


def child(at, model='anthropic:claude-haiku-4-5', **tokens):
    names = {'input': 'inputTokens', 'cached': 'cachedTokens', 'create': 'cacheCreateTokens',
             'output': 'outputTokens', 'reasoning': 'reasoningTokens'}
    entry = {names[key]: value for key, value in tokens.items()}
    entry.update(totalTokens=sum(tokens.values()), model=model, agentType='explore', rolledUpAtMs=at)
    return entry


class Mux(Home):
    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        bump(path)
        return path

    def test_homes_are_read_once_through_their_real_paths(self):
        xum = self.home / '.xum'
        path = self.write(xum / 'sessions' / 'ws1' / 'session-usage.json', ledger({}))
        self.write(xum / 'sessions' / 'ws1' / 'session-usage.in-flight' / 'k.json', {'version': 1})
        self.write(xum / 'sessions' / 'ws2' / 'chat.jsonl', {})
        (self.home / '.mux').symlink_to(xum)                    # what the move to ~/.xum leaves behind
        self.assertEqual(list(mux_logs.SOURCE.files()), [(str(path), str(xum))])
        other = self.home / 'custom'
        legacy = self.write(other / 'sessions' / 'ws9' / 'session-usage.json', ledger({}))
        os.environ['MUX_ROOT'] = str(other)
        self.assertEqual([p for p, _ in mux_logs.SOURCE.files()], [str(legacy), str(path)])
        os.environ['XUM_ROOT'] = 'relative'                    # XUM_ROOT wins, and a relative one is not followed
        self.assertEqual([p for p, _ in mux_logs.SOURCE.files()], [str(path)])

    def test_growth_per_model_and_rolled_up_children_count_once(self):
        sessions = self.home / '.xum' / 'sessions'
        parent = sessions / 'parent' / 'session-usage.json'
        kid = sessions / 'kid' / 'session-usage.json'
        self.write(parent, ledger({'anthropic:claude-opus-4-6': usage(1000, 9000, 300, 200, 50, create_1h=100)}))
        self.write(kid, ledger({'anthropic:claude-haiku-4-5': usage(40, 400, 0, 20, 0)}))
        self.assertEqual(self.scan(mux_logs.SOURCE), 2)
        # cache_write keeps the 5-minute share; the one-hour share has a column of its own
        self.assertEqual(self.totals('mux'), {'input': 1040, 'output': 270, 'cache_read': 9400, 'cache_write': 200,
                                              'reasoning': 50, 'requests': 0})
        self.assertEqual(self.totals('mux', model='claude-opus-4-6', route='anthropic')['output'], 250)
        rows = [row for row in self.store.rows() if row['model'] == 'claude-opus-4-6']
        self.assertEqual(sum(row['cache_write_1h'] for row in rows), 100)
        # the child grows, then is deleted and rolled up into the parent (which grew on its own too)
        self.write(kid, ledger({'anthropic:claude-haiku-4-5': usage(60, 500, 0, 30, 0)}))
        self.scan(mux_logs.SOURCE)
        self.assertEqual(self.totals('mux', model='claude-haiku-4-5')['input'], 60)
        kid.unlink()
        self.write(parent, ledger({'anthropic:claude-opus-4-6': usage(1100, 9500, 300, 220, 50, create_1h=100),
                                   'anthropic:claude-haiku-4-5': usage(60, 500, 0, 30, 0)},
                                  rolled={'kid': child(5, input=60, cached=500, output=30)}))
        self.assertEqual(self.scan(mux_logs.SOURCE), 1)
        self.assertEqual(self.totals('mux', model='claude-haiku-4-5')['input'], 60)       # not counted again
        self.assertEqual(self.totals('mux', model='claude-opus-4-6')['input'], 1100)
        self.assertEqual(self.totals('mux')['cache_read'], 10000)
        self.assertNoSecret()

    def test_child_totals_spread_when_the_model_is_unknown_and_legacy_entries(self):
        data = ledger({'openai:gpt-5': usage(100, 0, 0, 10, 4), 'google:gemini-2.5-pro': usage(50, 0, 0, 5, 0)},
                      rolled={'a': child(1, model='mux-gateway:gpt-5', input=120, output=12), 'b': True})
        path = self.write(self.home / '.xum' / 'sessions' / 'w' / 'session-usage.json', data)
        records, _, state = mux_logs.parse(str(path), 0, {})
        own = {(r.route, r.model): r.comps for r in records}
        self.assertEqual(sum(values[0] for values in own.values()), 30)      # 150 less the child's 120
        self.assertEqual(sum(values[1] for values in own.values()), 7)       # output 15 + reasoning 4 less 12
        self.assertEqual(mux_logs.parse(str(path), 0, state)[0], [])          # read again: nothing new
        # a rebuilt ledger that shrank keeps the lower baseline and counts only later growth
        data['byModel']['openai:gpt-5'] = usage(80, 0, 0, 10, 4)
        path.write_text(json.dumps(data))
        records, _, state = mux_logs.parse(str(path), 0, state)
        self.assertEqual(records, [])
        data['byModel']['openai:gpt-5'] = usage(200, 0, 0, 10, 4)
        path.write_text(json.dumps(data))
        records, _, state = mux_logs.parse(str(path), 0, state)
        self.assertEqual([r.comps[0] for r in records], [120])

    def test_malformed_ledgers_are_skipped(self):
        sessions = self.home / '.xum' / 'sessions'
        (sessions / 'bad').mkdir(parents=True)
        (sessions / 'bad' / 'session-usage.json').write_text('{"byModel": ')
        self.write(sessions / 'odd' / 'session-usage.json', {'byModel': {'m': {'input': 'x'}, '': usage(5)},
                                                             'rolledUpFrom': ['x']})
        self.write(sessions / 'ok' / 'session-usage.json', ledger({'anthropic:claude-opus-4-6': usage(7)}))
        self.assertEqual(self.scan(mux_logs.SOURCE), 3)
        self.assertEqual(self.totals('mux')['input'], 7)


# Kode ----------------------------------------------------------------------------------------------


def iso(hours_ago):
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat().replace('+00:00', 'Z')


def kode_line(kind, ident=None, usage=None, hours_ago=1, sidechain=False, **extra):
    data = {'parentUuid': None, 'isSidechain': sidechain, 'userType': 'external', 'cwd': '/w/kode',
            'sessionId': 's1', 'version': '2.0.0', 'agentId': 'main', 'slug': 'x', 'uuid': f'u-{ident}',
            'timestamp': iso(hours_ago), 'type': kind}
    if kind == 'assistant':
        data['message'] = {'id': ident, 'model': 'claude-sonnet-4-5', 'role': 'assistant', 'type': 'message',
                           'content': [{'type': 'text', 'text': SECRET}], 'usage': usage}
    else:
        data['message'] = {'role': 'user', 'content': SECRET}
    data.update(extra)
    return json.dumps(data) + '\n'


class Kode(Home):
    def test_assistant_usage_counts_once_and_incrementally(self):
        project = self.home / '.kode' / 'projects' / '-w-kode'
        project.mkdir(parents=True)
        path = project / 's1.jsonl'
        anthropic = {'input_tokens': 10, 'output_tokens': 200, 'cache_read_input_tokens': 9000,
                     'cache_creation_input_tokens': 300}
        path.write_text(kode_line('user', 'q') +
                        kode_line('assistant', 'msg_1', anthropic, requestId='req_1') +
                        kode_line('assistant', 'msg_1', anthropic, requestId='req_1') +        # the same reply again
                        '{"type": "assistant", "message": \n' +                                  # a broken line
                        kode_line('assistant', 'err', {'input_tokens': 5, 'output_tokens': 0}, isApiErrorMessage=True))
        agent = project / 's1' / 'subagents' / 'agent-a1.jsonl'
        agent.parent.mkdir(parents=True)
        agent.write_text(kode_line('assistant', 'chatcmpl-9', {'input_tokens': 700, 'output_tokens': 70,
                                                              'cache_read_input_tokens': 0,
                                                              'cache_creation_input_tokens': 0}, sidechain=True))
        (project / 'notes.json').write_text('{}')
        self.assertEqual(sorted(p for p, _ in kode.SOURCE.files()), sorted([str(path), str(agent)]))
        self.assertEqual(self.scan(kode.SOURCE), 2)
        self.assertEqual(self.totals('kode'), {'input': 710, 'output': 270, 'cache_read': 9000, 'cache_write': 300,
                                               'reasoning': 0, 'requests': 2})
        self.assertEqual(self.totals('kode', sidechain=1, project='/w/kode')['input'], 700)
        records, offset, _ = kode.parse(str(path), 0, {})
        self.assertEqual(len(records), 2)
        with path.open('a') as handle:
            handle.write(kode_line('assistant', 'msg_2', {'input_tokens': 4, 'output_tokens': 6}))
        more, _, _ = kode.parse(str(path), offset, {})
        self.assertEqual([record.key for record in more], ['msg_2'])
        self.assertEqual(self.scan(kode.SOURCE), 1)
        self.assertEqual(self.totals('kode')['requests'], 3)
        self.assertNoSecret(records + more)

    def test_openai_style_usage_takes_the_cache_off_the_prompt(self):
        # usage.ts normalizeUsage output: input_tokens is the whole prompt, a gateway may add Anthropic's buckets
        openai = {'input_tokens': 5000, 'output_tokens': 50, 'cache_read_input_tokens': 4000,
                  'cache_creation_input_tokens': 0, 'prompt_tokens': 5000, 'completion_tokens': 50,
                  'promptTokens': 5000, 'completionTokens': 50, 'totalTokens': 5050}
        anthropic = {'input_tokens': 10, 'output_tokens': 5, 'cache_read_input_tokens': 4000,
                     'cache_creation_input_tokens': 100, 'service_tier': 'standard'}
        records = [kode._record(json.loads(kode_line('assistant', ident, usage)), False)
                   for ident, usage in (('chatcmpl-1', openai), ('msg_1', anthropic))]
        self.assertEqual([record.comps[:4] for record in records], [[1000, 50, 4000, 0], [10, 5, 4000, 100]])

    def test_root_overrides(self):
        custom = self.home / 'k'
        (custom / 'projects' / 'p').mkdir(parents=True)
        (custom / 'projects' / 'p' / 'a.jsonl').write_text('')
        os.environ['ANYKODE_CONFIG_DIR'] = str(custom)
        self.assertEqual([p for p, _ in kode.SOURCE.files()], [str(custom / 'projects' / 'p' / 'a.jsonl')])
        os.environ['KODE_CONFIG_DIR'] = '~/k'
        self.assertEqual([r for _, r in kode.SOURCE.files()], [str(custom)])
        os.environ['KODE_CONFIG_DIR'] = 'relative'           # resolved against Kode's own cwd: not followed
        self.assertEqual(list(kode.SOURCE.files()), [])


if __name__ == '__main__':
    unittest.main()
