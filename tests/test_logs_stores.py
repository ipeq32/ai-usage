"""Parsers for agents whose token logs are SQLite databases or whole JSON files (ai_usage/logs).

Every test runs in a temporary home with the agents' environment variables cleared, so the real
home directory is never read.
"""

import json
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from ai_usage import logs
from ai_usage.logs import amp, codebuff, droid, goose, opencode, vscode_tasks
from ai_usage.scanner import TokenStore

AGENT_ENV = ('OPENCODE_DB', 'GOOSE_PATH_ROOT', 'FREEBUFF_CONFIG_DIR', 'VSCODE_APPDATA', 'XDG_DATA_HOME',
             'XDG_CONFIG_HOME')
SOURCES = (opencode.OPENCODE, opencode.KILO, goose.GOOSE, vscode_tasks.CLINE, vscode_tasks.ROO,
           vscode_tasks.KILOCODE, codebuff.CODEBUFF, droid.DROID, amp.AMP)
NAMES = ('input', 'output', 'cache_read', 'cache_write', 'reasoning', 'requests')


def ms(hours_ago):
    return int((time.time() - hours_ago * 3600) * 1000)


def iso(hours_ago):
    return datetime.fromtimestamp(time.time() - hours_ago * 3600, timezone.utc).isoformat().replace('+00:00', 'Z')


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return path


def bump(path, seconds=5):
    """Move a file's mtime forward, so a rewrite within the same second is still seen as a change."""
    moment = os.stat(path).st_mtime + seconds
    os.utime(path, (moment, moment))


def keys(records):
    return {record.key for record in records}


class Home(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / 'home'
        self.home.mkdir()
        env = {name: value for name, value in os.environ.items() if name not in AGENT_ENV}
        env['HOME'] = str(self.home)
        self.env = patch.dict(os.environ, env, clear=True)
        self.env.start()
        self.store = TokenStore(str(Path(self.tmp.name) / 'store' / 'tokens.sqlite3'))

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


class Discovery(Home):
    def test_missing_folders_list_nothing(self):
        for source in SOURCES:
            self.assertEqual(list(source.files()), [], source.agent)
            self.assertFalse(source.verified)
            self.assertTrue(source.notes)

    def test_every_source_is_registered(self):
        found = logs.sources()
        for source in SOURCES:
            self.assertIs(found.get(source.agent), source)


# OpenCode / Kilo -----------------------------------------------------------------------------------


def v2_data(created, output=100, model=None, provider='Anthropic', tokens=True):
    data = {'time': {'created': created}, 'agent': 'build', 'content': [{'type': 'text', 'text': 'private'}]}
    if model:
        data['model'] = {'id': model, 'providerID': provider}
    if tokens:
        data['tokens'] = {'input': 500, 'output': output, 'reasoning': 20, 'cache': {'read': 9000, 'write': 300}}
    return json.dumps(data)


def v1_data(created, model='claude-sonnet-4', tokens_in=500, output=100, reasoning=20, read=9000, write=300):
    return json.dumps({'role': 'assistant', 'time': {'created': created}, 'modelID': model, 'providerID': 'Anthropic',
                       'path': {'cwd': '/w/v1cwd', 'root': '/w'}, 'mode': 'build', 'cost': 0.01,
                       'tokens': {'input': tokens_in, 'output': output, 'reasoning': reasoning,
                                  'cache': {'read': read, 'write': write}}})


class OpenCode(Home):
    def setUp(self):
        super().setUp()
        self.data = self.home / '.local' / 'share' / 'opencode'
        self.data.mkdir(parents=True)
        self.db = self.data / 'opencode.db'
        self.created = ms(4)
        old, older = ms(2), ms(3)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.executescript('''
                CREATE TABLE session_v2 (id TEXT PRIMARY KEY, project_id TEXT, parent_id TEXT, directory TEXT NOT NULL,
                    title TEXT, time_created INTEGER, time_updated INTEGER);
                CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, type TEXT NOT NULL,
                    seq INTEGER NOT NULL, time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL, data TEXT NOT NULL);
                CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT NOT NULL, parent_id TEXT, time_updated INTEGER);
                CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, time_created INTEGER,
                    time_updated INTEGER, data TEXT NOT NULL);
            ''')
            conn.executemany('INSERT INTO session_v2 (id, parent_id, directory) VALUES (?,?,?)',
                             [('ses_1', None, '/w/app'), ('ses_2', 'ses_1', '/w/app')])
            conn.executemany('INSERT INTO session_message VALUES (?,?,?,?,?,?,?)', [
                ('msg_a', 'ses_1', 'assistant', 1, self.created, older, v2_data(self.created, model='claude-sonnet-4')),
                ('msg_b', 'ses_2', 'compaction', 2, self.created, old,
                 json.dumps({'time': {'created': self.created}, 'status': 'completed', 'summary': 'private',
                             'tokens': {'input': 50, 'output': 10, 'reasoning': 0, 'cache': {'read': 0, 'write': 0}}})),
                ('msg_u', 'ses_1', 'user', 3, self.created, older, json.dumps({'time': {'created': self.created}})),
                ('msg_p', 'ses_1', 'assistant', 4, self.created, older, v2_data(self.created, tokens=False)),
                ('msg_bad', 'ses_1', 'assistant', 5, self.created, older, '{not json'),
            ])
            conn.execute("INSERT INTO session VALUES ('ses_old', '/w/legacy', NULL, 0)")
            conn.executemany('INSERT INTO message VALUES (?,?,?,?,?)', [
                ('msg_a', 'ses_old', self.created, older, v1_data(self.created)),        # same id as v2
                ('msg_x', 'ses_old', self.created, older, v1_data(self.created)),        # a v2 copy under a new id
                ('msg_d', 'ses_old', self.created, old, v1_data(self.created + 1, tokens_in=7, output=3, reasoning=0,
                                                                read=0, write=0)),
            ])
        legacy = self.data / 'storage' / 'message'
        write_json(legacy / 'ses_1' / 'msg_a.json', json.loads(v1_data(self.created)) | {'id': 'msg_a'})
        write_json(legacy / 'ses_9' / 'msg_e.json', json.loads(v1_data(self.created, model='gpt-6', tokens_in=11,
                                                                       output=2, reasoning=0, read=0, write=0))
                   | {'id': 'msg_e', 'providerID': 'OpenAI'})
        write_json(legacy / 'ses_9' / 'msg_q.json', {'id': 'msg_q', 'role': 'user', 'time': {'created': self.created}})

    def test_files_list_databases_and_legacy_messages(self):
        listed = dict(opencode.OPENCODE.files())
        self.assertEqual(listed[str(self.db)], str(self.data))
        self.assertEqual(len(listed), 4)
        other = self.home / 'custom.db'
        sqlite3.connect(other).close()
        with patch.dict(os.environ, {'OPENCODE_DB': str(other)}):
            self.assertIn(str(other), dict(opencode.OPENCODE.files()))

    def test_tables_are_united_and_each_message_counts_once(self):
        before = self.db.read_bytes()
        self.assertEqual(self.scan(opencode.OPENCODE), 4)
        self.assertUntouched(self.db, before)
        # msg_a (v2, v1, JSON: once), msg_b (compaction), msg_d (v1 only), msg_e (JSON only); msg_x is
        # msg_a's usage under another id and is skipped; user, tokenless and malformed rows are ignored
        self.assertEqual(self.totals('opencode'), {'input': 568, 'output': 135, 'cache_read': 9000,
                                                   'cache_write': 300, 'reasoning': 20, 'requests': 4})
        self.assertEqual(self.totals('opencode', model='claude-sonnet-4', route='anthropic', project='/w/app'),
                         {'input': 500, 'output': 120, 'cache_read': 9000, 'cache_write': 300, 'reasoning': 20,
                          'requests': 1})
        self.assertEqual(self.totals('opencode', sidechain=1, model='?')['input'], 50)
        self.assertEqual(self.totals('opencode', project='/w/legacy')['input'], 7)
        self.assertEqual(self.totals('opencode', route='openai', model='gpt-6')['input'], 11)
        self.assertEqual(self.scan(opencode.OPENCODE), 0)

    def test_watermark_reads_only_recent_rows_and_growth_counts_once(self):
        records, offset, state = opencode._parse(str(self.db), 0, {})
        self.assertEqual(keys(records), {'msg_a', 'msg_b', 'msg_d'})
        self.assertEqual(set(state['marks']), {'session_message', 'message'})
        self.scan(opencode.OPENCODE)
        before = self.totals('opencode')
        # msg_a streams on (rewritten in place), msg_f is new
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute('UPDATE session_message SET data=?, time_updated=? WHERE id=?',
                         (v2_data(self.created, output=150, model='claude-sonnet-4'), ms(0), 'msg_a'))
            conn.execute('INSERT INTO session_message VALUES (?,?,?,?,?,?,?)',
                         ('msg_f', 'ses_1', 'assistant', 6, ms(0), ms(0), v2_data(ms(0), output=1, model='m2')))
        bump(self.db)
        records, _, state = opencode._parse(str(self.db), 0, state)
        # the newest old rows are read again within the safety margin; older ones are not
        self.assertEqual(keys(records), {'msg_a', 'msg_b', 'msg_f', 'msg_d'})
        snapshot = self.db.read_bytes()
        self.assertEqual(self.scan(opencode.OPENCODE), 1)
        self.assertUntouched(self.db, snapshot)
        after = self.totals('opencode')
        self.assertEqual(after['output'] - before['output'], 50 + 21)
        self.assertEqual(after['input'] - before['input'], 500)
        self.assertEqual(after['requests'] - before['requests'], 1)
        self.assertEqual(self.scan(opencode.OPENCODE), 0)

    def test_watermark_skips_rows_older_than_the_margin(self):
        _, _, state = opencode._parse(str(self.db), 0, {})
        state = {'marks': {table: mark + 2 * 3600 * 1000 for table, mark in state['marks'].items()}}
        records, _, _ = opencode._parse(str(self.db), 0, state)
        self.assertEqual(records, [])

    def test_an_empty_or_missing_database(self):
        empty = self.data / 'opencode-beta.db'
        sqlite3.connect(empty).close()
        self.assertEqual(opencode._parse(str(empty), 0, {})[0], [])
        with self.assertRaises(OSError):
            opencode._parse(str(self.data / 'gone.db'), 0, {})


class Kilo(Home):
    def test_message_table_without_time_columns_is_read_whole_and_counted_once(self):
        data = self.home / 'xdg' / 'kilo'
        data.mkdir(parents=True)
        db = data / 'kilo.db'
        created = ms(5)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute('CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, data TEXT NOT NULL)')
            conn.executemany('INSERT INTO message VALUES (?,?,?)', [
                ('m1', 's1', json.dumps({'role': 'assistant', 'time': {'created': created}, 'modelID': 'minimax/m2.5',
                                         'providerID': 'kilo', 'tokens': {'input': 1000, 'output': 200,
                                                                          'cache': {'read': 500, 'write': 100}}})),
                ('m2', 'ses_migrated_1', json.dumps({'role': 'assistant', 'providerID': 'legacy', 'modelID': 'legacy',
                                                     'time': {'created': created},
                                                     'tokens': {'input': 0, 'output': 0, 'reasoning': 0,
                                                                'cache': {'read': 0, 'write': 0}}})),
                ('m3', 's1', json.dumps({'role': 'assistant', 'modelID': 'x', 'tokens': {'input': 4, 'output': 1}})),
            ])
        with patch.dict(os.environ, {'XDG_DATA_HOME': str(self.home / 'xdg')}):
            self.assertEqual(list(opencode.KILO.files()), [(str(db), str(data))])
            before = db.read_bytes()
            self.assertEqual(self.scan(opencode.KILO), 1)
            self.assertUntouched(db, before)
            self.assertEqual(self.totals('kilo'), {'input': 1004, 'output': 201, 'cache_read': 500,
                                                   'cache_write': 100, 'reasoning': 0, 'requests': 2})
            self.assertEqual(self.totals('kilo', route='kilo', model='minimax/m2.5')['input'], 1000)
            with closing(sqlite3.connect(db)) as conn, conn:       # rewritten: m1 grew, m3 repeated
                conn.execute("UPDATE message SET data=json_set(data, '$.tokens.output', 260) WHERE id='m1'")
            bump(db)
            self.assertEqual(self.scan(opencode.KILO), 1)
            self.assertEqual(self.totals('kilo')['output'], 261)
            self.assertEqual(self.totals('kilo')['requests'], 2)


# Goose ---------------------------------------------------------------------------------------------


class Goose(Home):
    def setUp(self):
        super().setUp()
        self.folder = self.home / '.local' / 'share' / 'goose'
        (self.folder / 'sessions').mkdir(parents=True)
        self.db = self.folder / 'sessions' / 'sessions.db'
        self.started = datetime.now(timezone.utc) - timedelta(days=3)
        now = int(time.time()) - 3600
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.executescript('''
                CREATE TABLE sessions (id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', session_type TEXT NOT NULL
                    DEFAULT 'user', working_dir TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    accumulated_input_tokens INTEGER, accumulated_output_tokens INTEGER, provider_name TEXT,
                    model_config_json TEXT, parent_session_id TEXT);
                CREATE TABLE usage_ledger (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
                    created_timestamp INTEGER NOT NULL, model TEXT, input_tokens INTEGER, output_tokens INTEGER,
                    total_tokens INTEGER, cache_read_tokens INTEGER, cache_write_tokens INTEGER, cost REAL,
                    cost_source TEXT, is_compaction INTEGER DEFAULT 0);
            ''')
            conn.executemany('INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?)', [
                ('20261206_1', '', 'user', '/w/goose', self.started.strftime('%Y-%m-%d %H:%M:%S'), 6110, 555,
                 'Anthropic', '{"model_name":"claude-sonnet-4"}', None),
                ('20261206_2', '', 'sub_agent', '/w/goose', self.started.strftime('%Y-%m-%d %H:%M:%S'), 0, 0,
                 'google', '{"model_name":"gemini-2.5-pro"}', '20261206_1'),
            ])
            conn.executemany('INSERT INTO usage_ledger (session_id, created_timestamp, model, input_tokens, '
                             'output_tokens, total_tokens, cache_read_tokens, cache_write_tokens, cost_source) '
                             'VALUES (?,?,?,?,?,?,?,?,?)', [
                                 ('20261206_1', now, None, 1000, 200, 1200, 0, 0, 'carried_forward'),
                                 ('20261206_1', now, 'claude-sonnet-4', 5000, 300, 5300, 4000, 500, 'estimated'),
                                 ('20261206_2', now, 'gemini-2.5-pro', 100, 50, 180, 0, 0, 'estimated'),
                                 ('20261206_1', now, 'claude-sonnet-4', 10, 5, 15, 4000, 0, 'estimated'),
                                 ('20261206_1', now, 'claude-sonnet-4', 0, 0, 0, 0, 0, None),
                             ])

    def test_ledger_rows_once_with_carried_forward_and_no_session_totals(self):
        self.assertEqual(list(goose.GOOSE.files()), [(str(self.db), str(self.folder))])
        before = self.db.read_bytes()
        self.assertEqual(self.scan(goose.GOOSE), 1)
        self.assertUntouched(self.db, before)
        # input: 1000 carried + (5000 - 4000 - 500) + 100 + 10 (less than its cache: already net)
        self.assertEqual(self.totals('goose'), {'input': 1610, 'output': 585, 'cache_read': 8000, 'cache_write': 500,
                                                'reasoning': 30, 'requests': 4})
        carried = self.totals('goose', model='?', day=self.started.astimezone().date().isoformat())
        self.assertEqual((carried['input'], carried['output']), (1000, 200))
        self.assertEqual(self.totals('goose', route='anthropic', project='/w/goose')['requests'], 3)
        self.assertEqual(self.totals('goose', sidechain=1, route='google')['output'], 80)

    def test_ledger_id_watermark(self):
        records, _, state = goose._parse(str(self.db), 0, {})
        self.assertEqual(state, {'last_id': 5})
        self.assertEqual(len(records), 4)
        self.scan(goose.GOOSE)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("INSERT INTO usage_ledger (session_id, created_timestamp, model, input_tokens, output_tokens) "
                         "VALUES ('20261206_1', ?, 'claude-sonnet-4', 40, 4)", (int(time.time()),))
        bump(self.db)
        records, _, state = goose._parse(str(self.db), 0, state)
        self.assertEqual((keys(records), state), ({'20261206_1:6'}, {'last_id': 6}))
        self.assertEqual(self.scan(goose.GOOSE), 1)
        self.assertEqual(self.totals('goose')['input'], 1650)
        # a database that starts over (ids below the watermark) is read from the start
        self.assertEqual(len(goose._parse(str(self.db), 0, {'last_id': 99})[0]), 5)

    def test_a_locked_database_is_tried_again_later(self):
        holder = sqlite3.connect(self.db, isolation_level=None)
        quick = patch.object(goose, 'sqlite_ro', lambda path: logs.sqlite_ro(path, timeout=0.1))
        try:
            quick.start()
            holder.execute('BEGIN EXCLUSIVE')
            with self.assertRaises(OSError):
                goose._parse(str(self.db), 0, {})
            self.assertEqual(self.scan(goose.GOOSE), 1)          # skipped, not recorded as read
            self.assertEqual(self.store.file_count(), 0)
        finally:
            quick.stop()
            holder.execute('ROLLBACK')
            holder.close()
        self.assertEqual(self.scan(goose.GOOSE), 1)
        self.assertEqual(self.totals('goose')['requests'], 4)

    def test_goose_path_root(self):
        root = self.home / 'groot'
        (root / 'data' / 'sessions').mkdir(parents=True)
        sqlite3.connect(root / 'data' / 'sessions' / 'sessions.db').close()
        with patch.dict(os.environ, {'GOOSE_PATH_ROOT': str(root)}):
            self.assertEqual([path for path, _ in goose.GOOSE.files()],
                             [str(root / 'data' / 'sessions' / 'sessions.db')])


# Cline / Roo Code / Kilo Code -----------------------------------------------------------------------


def api_req(ts, tokens_in, tokens_out, reads=0, writes=0, protocol=None, model_info=None):
    payload = {'request': 'private prompt', 'tokensIn': tokens_in, 'tokensOut': tokens_out, 'cacheReads': reads,
               'cacheWrites': writes, 'cost': 0.01}
    if protocol:
        payload['apiProtocol'] = protocol
    entry = {'ts': ts, 'type': 'say', 'say': 'api_req_started', 'text': json.dumps(payload)}
    if model_info:
        entry['modelInfo'] = model_info
    return entry


class VSCodeTasks(Home):
    def task(self, editor, extension, task_id, entries):
        return write_json(self.home / '.config' / editor / 'User' / 'globalStorage' / extension / 'tasks' / task_id
                          / 'ui_messages.json', entries)

    def test_cline_keeps_buckets_apart_and_a_rewrite_counts_once(self):
        t1, t2 = ms(3), ms(2)
        info = {'providerId': 'Anthropic', 'modelId': 'claude-sonnet-4-5'}
        entries = [{'ts': t1 - 5, 'type': 'say', 'say': 'text', 'text': 'private'},
                   api_req(t1, 100, 50, reads=1000, writes=10, model_info=info),
                   {'ts': t2, 'type': 'say', 'say': 'api_req_started', 'text': json.dumps({'request': 'private'})}]
        path = self.task('Code', 'saoudrizwan.claude-dev', 'task1', entries)
        self.assertEqual(list(vscode_tasks.CLINE.files()),
                         [(str(path), str(path.parents[2]))])
        self.assertEqual(self.scan(vscode_tasks.CLINE), 1)
        self.assertEqual(self.totals('cline'), {'input': 100, 'output': 50, 'cache_read': 1000, 'cache_write': 10,
                                                'reasoning': 0, 'requests': 1})
        self.assertEqual(self.totals('cline', route='anthropic', model='claude-sonnet-4-5')['requests'], 1)
        # rewritten whole: the first request is repeated, the second one finished
        entries[2] = api_req(t2, 30, 7, model_info=info)
        write_json(path, entries)
        bump(path)
        self.assertEqual(self.scan(vscode_tasks.CLINE), 1)
        self.assertEqual(self.totals('cline'), {'input': 130, 'output': 57, 'cache_read': 1000, 'cache_write': 10,
                                                'reasoning': 0, 'requests': 2})

    def test_roo_input_includes_cache_only_from_the_boundary(self):
        before = int(datetime(2025, 10, 15, 12, tzinfo=timezone.utc).timestamp() * 1000)
        after = int(datetime(2025, 11, 10, 12, tzinfo=timezone.utc).timestamp() * 1000)
        path = self.task('Cursor', 'rooveterinaryinc.roo-cline', 'r1', [
            api_req(before, 1200, 10, reads=1000, writes=100, protocol='anthropic'),
            api_req(before + 1, 1200, 10, reads=1000, writes=100, protocol='openai'),
            api_req(after, 1200, 10, reads=1000, writes=100, protocol='anthropic'),
        ])
        inputs = {record.key.split(':')[1]: record.comps[0] for record in vscode_tasks._parser('roo')(str(path), 0, {})[0]}
        self.assertEqual(inputs, {str(before): 1200, str(before + 1): 100, str(after): 100})
        cline = {record.key: record.comps[0] for record in vscode_tasks._parser('cline')(str(path), 0, {})[0]}
        self.assertEqual(set(cline.values()), {1200})

    def test_roo_model_from_the_history_head_and_kilo_code_through_the_store(self):
        path = self.task('VSCodium', 'kilocode.kilo-code', 'k1', [api_req(ms(1), 1500, 40, reads=1000, writes=200)])
        (path.parent / 'api_conversation_history.json').write_text(json.dumps([
            {'role': 'user', 'content': [{'type': 'text', 'text': '<environment_details>\n<slug>code</slug>\n'
                                                                  '<model>claude-opus-4</model>\n</environment_details>'}]}]))
        self.assertEqual(self.scan(vscode_tasks.KILOCODE), 1)
        self.assertEqual(self.totals('kilocode', model='claude-opus-4', route='direct'),
                         {'input': 300, 'output': 40, 'cache_read': 1000, 'cache_write': 200, 'reasoning': 0,
                          'requests': 1})
        records, _, state = vscode_tasks._parser('kilocode')(str(path), 0, {})
        self.assertEqual(state, {'history_model': 'claude-opus-4'})

    def test_editor_roots(self):
        self.task('Code - Insiders', 'rooveterinaryinc.roo-cline', 'a', [])
        with patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.home / 'cfg')}):
            write_json(self.home / 'cfg' / 'Windsurf' / 'User' / 'globalStorage' / 'rooveterinaryinc.roo-cline'
                       / 'tasks' / 'b' / 'ui_messages.json', [])
            self.assertEqual(sorted(Path(path).parent.name for path, _ in vscode_tasks.ROO.files()), ['a', 'b'])


# Codebuff ------------------------------------------------------------------------------------------


class Codebuff(Home):
    def test_messages_count_once_across_rewrites(self):
        chat_id = (datetime.now(timezone.utc) - timedelta(hours=6)).strftime('%Y-%m-%dT%H-%M-%S.000Z')
        path = self.home / '.config' / 'manicode' / 'projects' / 'myproj' / 'chats' / chat_id / 'chat-messages.json'
        messages = [
            {'id': 'u1', 'variant': 'user', 'content': 'private'},
            {'id': 'm1', 'variant': 'ai', 'content': 'private', 'timestamp': iso(5),
             'metadata': {'model': 'anthropic/claude-sonnet-4.5',
                          'usage': {'inputTokens': 120, 'outputTokens': 30, 'cacheReadInputTokens': 4000}}},
            {'id': 'm2', 'role': 'assistant', 'metadata': {'codebuff': {'usage': {
                'input_tokens': 9, 'output_tokens': 1, 'cache_creation_input_tokens': 50, 'model': 'x-ai/grok'}}}},
        ]
        write_json(path, messages)
        self.assertEqual(list(codebuff.CODEBUFF.files()), [(str(path), str(self.home / '.config' / 'manicode'))])
        self.assertEqual(self.scan(codebuff.CODEBUFF), 1)
        self.assertEqual(self.totals('codebuff', project='myproj'),
                         {'input': 129, 'output': 31, 'cache_read': 4000, 'cache_write': 50, 'reasoning': 0,
                          'requests': 2})
        self.assertEqual(self.totals('codebuff', model='x-ai/grok')['input'], 9)
        messages.append({'id': 'm3', 'variant': 'agent', 'createdAt': ms(1),
                         'metadata': {'usage': {'inputTokens': 1, 'outputTokens': 1}}})
        write_json(path, messages)
        bump(path)
        self.assertEqual(self.scan(codebuff.CODEBUFF), 1)
        self.assertEqual(self.totals('codebuff')['requests'], 3)
        self.assertEqual(self.totals('codebuff')['input'], 130)


# Factory Droid --------------------------------------------------------------------------------------


class Droid(Home):
    def test_running_totals_become_deltas(self):
        folder = self.home / '.factory' / 'sessions' / '-w-proj'
        path = write_json(folder / 'abc.settings.json', {
            'model': 'claude-opus-4-5', 'providerLock': 'anthropic',
            'tokenUsage': {'inputTokens': 1000, 'outputTokens': 100, 'cacheReadTokens': 5000,
                           'cacheCreationTokens': 300, 'thinkingTokens': 20}})
        (folder / 'abc.jsonl').write_text(json.dumps({'type': 'session_start', 'cwd': '/w/proj'}) + '\n')
        write_json(self.home / 'elsewhere' / 'x.settings.json', {})
        self.assertEqual(list(droid.DROID.files()), [(str(path), str(self.home / '.factory'))])
        self.assertEqual(self.scan(droid.DROID), 1)
        first = {'input': 1000, 'output': 120, 'cache_read': 5000, 'cache_write': 300, 'reasoning': 20, 'requests': 0}
        self.assertEqual(self.totals('droid', project='/w/proj', model='claude-opus-4-5'), first)
        # the session went on: only the growth is added
        write_json(path, {'model': 'auto', 'effectiveFactoryRouterModel': {'modelId': 'gpt-5.2'},
                          'tokenUsage': {'inputTokens': 1500, 'outputTokens': 150, 'cacheReadTokens': 9000,
                                         'cacheCreationTokens': 300, 'thinkingTokens': 20}})
        bump(path)
        self.assertEqual(self.scan(droid.DROID), 1)
        self.assertEqual(self.totals('droid')['input'], 1500)
        self.assertEqual(self.totals('droid', model='gpt-5.2')['cache_read'], 4000)
        bump(path)                                      # touched without growth: nothing added
        self.assertEqual(self.scan(droid.DROID), 1)
        self.assertEqual(self.totals('droid')['input'], 1500)
        # the totals shrank: a new session in the same file, counted whole
        write_json(path, {'model': 'claude-opus-4-5', 'tokenUsage': {'inputTokens': 70, 'outputTokens': 7}})
        bump(path, 10)
        self.assertEqual(self.scan(droid.DROID), 1)
        self.assertEqual(self.totals('droid')['input'], 1570)
        self.assertEqual(self.totals('droid')['output'], 177)


# Amp -----------------------------------------------------------------------------------------------


class Amp(Home):
    def test_message_usage_only_never_the_ledger_as_well(self):
        created = ms(30)
        thread = {'id': 'T-abc', 'created': created, 'messages': [
            {'role': 'user', 'messageId': 0, 'content': [{'type': 'text', 'text': 'private'}]},
            {'role': 'assistant', 'messageId': 1, 'usage': {'model': 'claude-sonnet-4', 'inputTokens': 10,
                                                           'outputTokens': 200, 'cacheReadInputTokens': 3000,
                                                           'cacheCreationInputTokens': 500}},
            {'role': 'assistant', 'messageId': 3, 'usage': {'model': 'claude-sonnet-4', 'inputTokens': 5,
                                                           'outputTokens': 20}},
        ], 'usageLedger': {'events': [
            {'timestamp': iso(2), 'model': 'claude-sonnet-4', 'tokens': {'input': 3510, 'output': 200}, 'toMessageId': 1},
            {'timestamp': iso(1), 'model': 'claude-sonnet-4', 'tokens': {'input': 5, 'output': 20}, 'toMessageId': 3},
        ]}}
        path = write_json(self.home / '.local' / 'share' / 'amp' / 'threads' / 'T-abc.json', thread)
        write_json(path.parent / 'notes.json', {})
        self.assertEqual([p for p, _ in amp.AMP.files()], [str(path)])
        self.assertEqual(self.scan(amp.AMP), 1)
        self.assertEqual(self.totals('amp'), {'input': 15, 'output': 220, 'cache_read': 3000, 'cache_write': 500,
                                              'reasoning': 0, 'requests': 2})
        day, hour = logs.local_time(iso(2))
        self.assertEqual(self.totals('amp', day=day, hour=hour)['input'], 10)     # dated by its ledger event
        thread['messages'][2]['usage']['outputTokens'] = 25
        write_json(path, thread)
        bump(path)
        self.assertEqual(self.scan(amp.AMP), 1)
        self.assertEqual(self.totals('amp')['output'], 225)
        self.assertEqual(self.totals('amp')['requests'], 2)


if __name__ == '__main__':
    unittest.main()
