"""The JSONL agent logs in ai_usage.logs: Gemini CLI, Qwen Code, Kimi CLI, Pi and Copilot CLI.

Every fixture is synthetic and lives in a temporary folder; the agents' folder variables and
HOME point there, so the real home folder is never read."""

import hashlib
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from ai_usage.logs import COMPONENTS, copilot, gemini, kimi, pi, qwen
from ai_usage.scanner import TokenStore

AGENT_VARS = ('GEMINI_CLI_HOME', 'QWEN_HOME', 'QWEN_RUNTIME_DIR', 'KIMI_SHARE_DIR', 'PI_CODING_AGENT_DIR',
              'COPILOT_HOME')
START = datetime.now(timezone.utc) - timedelta(hours=3)     # recent, so the store keeps it


def iso(minute=0):
    return (START + timedelta(minutes=minute)).isoformat().replace('+00:00', 'Z')


def epoch(minute=0):
    return (START + timedelta(minutes=minute)).timestamp()


def write(path, rows, mode='w'):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, mode, encoding='utf-8') as handle:
        for row in rows:
            handle.write((row if isinstance(row, str) else json.dumps(row)) + '\n')


def roundtrip(state):
    return json.loads(json.dumps(state))         # the store keeps state as JSON


class AgentLogs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'home').mkdir()
        env = patch.dict(os.environ, {'HOME': str(self.root / 'home')})
        env.start()
        self.addCleanup(env.stop)
        for name in AGENT_VARS:
            os.environ.pop(name, None)

    def totals(self, source):
        store = TokenStore(str(self.root / 'tok.sqlite3'))
        store.scan([], [], sources={source.agent: source})
        rows = [row for row in store.rows() if row['agent'] == source.agent]
        return {name: sum(row[name] for row in rows) for name in COMPONENTS + ('requests',)}, rows

    def by_key(self, records):
        return {record.key: record for record in records}


class Gemini(AgentLogs):
    def setUp(self):
        super().setUp()
        os.environ['GEMINI_CLI_HOME'] = str(self.root / 'gh')
        self.dir = self.root / 'gh' / '.gemini'
        self.chats = self.dir / 'tmp' / 'app' / 'chats'
        self.dir.mkdir(parents=True)
        (self.dir / 'projects.json').write_text(json.dumps({'projects': {'/work/app': 'app'}}))

    def meta(self, session='s1', **extra):
        return dict({'sessionId': session, 'projectHash': 'h', 'startTime': iso(), 'lastUpdated': iso()}, **extra)

    def reply(self, ident, minute=1, tokens=None, model='gemini-2.5-pro'):
        return {'id': ident, 'timestamp': iso(minute), 'type': 'gemini', 'content': 'secret', 'model': model,
                'tokens': tokens}

    def test_normal_file_subtracts_cache_and_adds_thoughts_to_output(self):
        tokens = {'input': 1200, 'output': 80, 'cached': 900, 'thoughts': 40, 'tool': 10, 'total': 1330}
        path = self.chats / 'session-2026-12-01T10-00-s1aaaaaa.jsonl'
        write(path, [self.meta(kind='main'), {'id': 'u1', 'timestamp': iso(), 'type': 'user', 'content': 'hi'},
                     self.reply('m1', tokens=tokens), {'$set': {'lastUpdated': iso(2)}},
                     {'$patch': {'id': 'm1', 'content': 'edited'}}, {'$rewindTo': 'u1'}])
        records, offset, state = gemini.parse(str(path), 0, {})
        self.assertEqual(offset, path.stat().st_size)
        (record,) = records
        self.assertEqual(record.key, 's1:m1')
        self.assertEqual(record.comps, [1200 - 900 + 10, 80 + 40, 900, 0, 0, 40])
        self.assertEqual((record.model, record.route, record.project, record.sidechain),
                         ('gemini-2.5-pro', 'direct', '/work/app', 0))
        self.assertEqual(record.day, datetime.fromisoformat(iso(1)).astimezone().date().isoformat())

    def test_files_follow_gemini_cli_home_and_subagents_are_sidechain(self):
        main = self.chats / 'session-2026-12-01T10-00-s1aaaaaa.jsonl'
        sub = self.chats / 's1' / 'sub1.jsonl'
        legacy = self.dir / 'tmp' / 'app' / 'chats' / 'session-old.json'
        write(main, [self.meta()])
        write(sub, [self.meta('sub1', kind='subagent'),
                    self.reply('x1', tokens={'input': 10, 'output': 5, 'cached': 0})])
        legacy.write_text(json.dumps(dict(self.meta('s0'), messages=[])))
        (self.chats.parent / 'logs.json').write_text('{}')               # not a chat
        self.assertEqual(sorted(gemini.files()), sorted((str(p), str(self.dir)) for p in (main, sub, legacy)))
        (record,) = gemini.parse(str(sub), 0, {})[0]
        self.assertEqual((record.key, record.sidechain, record.project), ('sub1:x1', 1, '/work/app'))
        os.environ['GEMINI_CLI_HOME'] = str(self.root / 'missing')
        self.assertEqual(list(gemini.files()), [])

    def test_hash_named_folder_maps_through_the_registry(self):
        digest = hashlib.sha256(b'/work/app').hexdigest()
        path = self.dir / 'tmp' / digest / 'chats' / 'session-x.jsonl'
        write(path, [self.meta(), self.reply('m1', tokens={'input': 5, 'output': 1, 'cached': 0})])
        self.assertEqual(gemini.parse(str(path), 0, {})[0][0].project, '/work/app')

    def test_incremental_read_keeps_the_session_from_the_first_line(self):
        path = self.chats / 'session-2026-12-01T10-00-s1aaaaaa.jsonl'
        write(path, [self.meta(), self.reply('m1', tokens={'input': 100, 'output': 10, 'cached': 0})])
        records, offset, state = gemini.parse(str(path), 0, {})
        self.assertEqual([r.key for r in records], ['s1:m1'])
        write(path, [self.reply('m2', 2, {'input': 200, 'output': 20, 'cached': 50})], 'a')
        with open(path, 'a', encoding='utf-8') as handle:
            handle.write('{"id": "m3", "type": "gem')                    # still being written
        records, offset2, state = gemini.parse(str(path), offset, roundtrip(state))
        self.assertEqual([(r.key, r.comps[0], r.project) for r in records], [('s1:m2', 150, '/work/app')])
        self.assertLess(offset2, path.stat().st_size)
        self.assertEqual(gemini.parse(str(path), offset2, roundtrip(state))[0], [])

    def test_resumed_legacy_json_and_repeated_messages_count_once(self):
        first = {'input': 1000, 'output': 50, 'cached': 600, 'thoughts': 0}
        grown = dict(first, output=70)
        old = dict(self.meta(), messages=[{'id': 'u1', 'type': 'user', 'timestamp': iso(), 'content': 'hi'},
                                          self.reply('m1', tokens=first)])
        (self.chats).mkdir(parents=True)
        (self.chats / 'session-x.json').write_text(json.dumps(old))
        write(self.chats / 'session-x.jsonl', [
            self.meta(), self.reply('m1', tokens=None), self.reply('m1', tokens=first),
            self.reply('m1', tokens=grown),                                       # appended again when it changed
            {'$set': {'messages': [self.reply('m1', tokens=first)]}},             # legacy full checkpoint
            self.reply('m2', 3, {'input': 300, 'output': 30, 'cached': 0})])
        totals, rows = self.totals(gemini.SOURCE)
        self.assertEqual(totals['requests'], 2)
        self.assertEqual((totals['input'], totals['output'], totals['cache_read']), (400 + 300, 70 + 30, 600))
        self.assertEqual({row['project'] for row in rows}, {'/work/app'})


class Qwen(AgentLogs):
    def setUp(self):
        super().setUp()
        os.environ['QWEN_HOME'] = str(self.root / 'qh')
        self.chats = self.root / 'qh' / 'projects' / '-work-app' / 'chats'

    def user(self, auth, uuid='u0', session='s1'):
        return {'uuid': uuid, 'parentUuid': None, 'sessionId': session, 'timestamp': iso(), 'type': 'user',
                'cwd': '/work/app', 'message': {'parts': [{'text': 'secret'}]},
                'executionContext': {'modelId': 'qwen3-coder-plus', 'authType': auth}}

    def reply(self, uuid, usage, minute=1, session='s1', **extra):
        return dict({'uuid': uuid, 'parentUuid': 'u0', 'sessionId': session, 'timestamp': iso(minute),
                     'type': 'assistant', 'cwd': '/work/app', 'model': 'qwen3-coder-plus', 'usageMetadata': usage},
                    **extra)

    def test_normal_file_and_cache_subtraction(self):
        gemini_shape = {'promptTokenCount': 5000, 'candidatesTokenCount': 200, 'cachedContentTokenCount': 4000,
                        'thoughtsTokenCount': 50, 'totalTokenCount': 5250}
        openai_shape = {'promptTokenCount': 900, 'candidatesTokenCount': 120, 'cachedContentTokenCount': 1000,
                        'thoughtsTokenCount': 30, 'totalTokenCount': 1020}
        path = self.chats / 's1.jsonl'
        write(path, [self.user('qwen-oauth'), self.reply('a1', gemini_shape),
                     self.reply('a2', openai_shape, isSidechain=True),
                     {'uuid': 't1', 'type': 'tool_result', 'timestamp': iso(), 'cwd': '/work/app'},
                     self.reply('a3', {'promptTokenCount': 0, 'candidatesTokenCount': 0})])
        records = self.by_key(qwen.parse(str(path), 0, {})[0])
        self.assertEqual(set(records), {'a1', 'a2'})
        self.assertEqual(records['a1'].comps, [1000, 250, 4000, 0, 0, 50])          # thoughts on top
        self.assertEqual(records['a2'].comps, [900, 120, 1000, 0, 0, 30])           # thoughts inside; cache > prompt
        self.assertEqual((records['a1'].route, records['a1'].project, records['a1'].sidechain),
                         ('direct', '/work/app', 0))
        self.assertEqual(records['a2'].sidechain, 1)

    def test_route_follows_the_auth_type_and_survives_an_incremental_read(self):
        path = self.chats / 's1.jsonl'
        usage = {'promptTokenCount': 10, 'candidatesTokenCount': 5}
        write(path, [self.user('openai'), self.reply('a1', usage), self.user('ANTHROPIC', 'u1')])
        records, offset, state = qwen.parse(str(path), 0, {})
        self.assertEqual([r.route for r in records], ['direct'])
        write(path, [self.reply('a2', usage, 2)], 'a')
        records, _, _ = qwen.parse(str(path), offset, roundtrip(state))
        self.assertEqual([(r.key, r.route) for r in records], [('a2', 'anthropic')])
        self.assertEqual(qwen.parse(str(path), 0, roundtrip(state))[0][0].route, 'direct')   # offset 0 resets

    def test_branch_and_archive_copies_count_once(self):
        usage = {'promptTokenCount': 3000, 'candidatesTokenCount': 100, 'cachedContentTokenCount': 2000}
        write(self.chats / 's1.jsonl', [self.user('qwen-oauth'), self.reply('a1', usage)])
        fork = {'sessionId': 's1', 'messageUuid': 'a1'}
        write(self.chats / 's2.jsonl', [self.reply('a1', usage, session='s2', forkedFrom=fork),
                                        self.reply('a2', usage, 5, session='s2')])
        write(self.chats / 'archive' / 's1.jsonl', [self.reply('a1', usage)])
        self.assertEqual(len(qwen.files()), 3)
        totals, _ = self.totals(qwen.SOURCE)
        self.assertEqual((totals['requests'], totals['input'], totals['cache_read']), (2, 2000, 4000))

    def test_runtime_dir_is_scanned_besides_qwen_home(self):
        os.environ['QWEN_RUNTIME_DIR'] = str(self.root / 'runtime')
        write(self.root / 'runtime' / 'projects' / 'p' / 'chats' / 'r.jsonl', [])
        write(self.chats / 's1.jsonl', [])
        self.assertEqual({profile for _, profile in qwen.files()},
                         {str(self.root / 'runtime'), str(self.root / 'qh')})
        os.environ['QWEN_HOME'] = str(self.root / 'missing')
        os.environ['QWEN_RUNTIME_DIR'] = str(self.root / 'missing2')
        self.assertEqual(list(qwen.files()), [])


class Kimi(AgentLogs):
    def setUp(self):
        super().setUp()
        self.share = self.root / 'ks'
        os.environ['KIMI_SHARE_DIR'] = str(self.share)
        self.group = self.share / 'sessions' / hashlib.md5(b'/work/app').hexdigest()
        self.share.mkdir()
        (self.share / 'kimi.json').write_text(json.dumps({'work_dirs': [{'path': '/work/app', 'kaos': 'local'}]}))
        (self.share / 'config.toml').write_text('default_model = "k2"\n\n[models.k2]\nprovider = "moonshot"\n'
                                                'model = "kimi-k2-turbo"\n\n[providers.moonshot]\napi_key = "x"\n')

    def status(self, ident, minute=1, **usage):
        usage = dict({'input_other': 100, 'output': 40, 'input_cache_read': 900, 'input_cache_creation': 0},
                     **usage)
        return {'timestamp': epoch(minute),
                'message': {'type': 'StatusUpdate', 'payload': {'token_usage': usage, 'message_id': ident}}}

    def test_normal_file_reads_model_project_and_subagent_events(self):
        path = self.group / 'sid1' / 'wire.jsonl'
        nested = {'timestamp': epoch(2), 'message': {'type': 'SubagentEvent', 'payload': {
            'agent_id': 'a1', 'event': self.status('chat-sub')['message']}}}
        write(path, [{'type': 'metadata', 'protocol_version': '1.3'},
                     {'timestamp': epoch(), 'message': {'type': 'TurnBegin', 'payload': {'user_input': 'secret'}}},
                     self.status('chat-1', input_cache_creation=30),
                     {'timestamp': epoch(1), 'message': {'type': 'StatusUpdate', 'payload': {'context_usage': 0.3}}},
                     nested])
        self.assertEqual(kimi.files(), [(str(path), str(self.share))])
        records = self.by_key(kimi.parse(str(path), 0, {})[0])
        self.assertEqual(set(records), {'m:chat-1', 'm:chat-sub'})
        main = records['m:chat-1']
        self.assertEqual(main.comps, [100, 40, 900, 30, 0, 0])            # input_other is already uncached
        self.assertEqual((main.model, main.route, main.project, main.sidechain),
                         ('kimi-k2-turbo', 'direct', '/work/app', 0))
        self.assertEqual(records['m:chat-sub'].sidechain, 1)

    def test_model_falls_back_to_the_default_name_then_unknown(self):
        path = self.group / 'sid1' / 'wire.jsonl'
        write(path, [self.status('chat-1')])
        (self.share / 'config.toml').write_text('default_model = "kimi-for-coding"\n')
        self.assertEqual(kimi.parse(str(path), 0, {})[0][0].model, 'kimi-for-coding')
        (self.share / 'config.toml').unlink()
        self.assertEqual(kimi.parse(str(path), 0, {})[0][0].model, '?')
        os.environ['KIMI_SHARE_DIR'] = str(self.root / 'missing')
        self.assertEqual(list(kimi.files()), [])

    def test_incremental_read(self):
        path = self.group / 'sid1' / 'wire.jsonl'
        write(path, [{'type': 'metadata', 'protocol_version': '1.3'}, self.status('chat-1')])
        records, offset, state = kimi.parse(str(path), 0, {})
        self.assertEqual([r.key for r in records], ['m:chat-1'])
        write(path, [self.status('chat-2', 3)], 'a')
        records, offset2, _ = kimi.parse(str(path), offset, roundtrip(state))
        self.assertEqual([(r.key, r.project) for r in records], [('m:chat-2', '/work/app')])
        self.assertEqual(offset2, path.stat().st_size)

    def test_fork_and_subagent_copies_count_once(self):
        lines = [{'type': 'metadata', 'protocol_version': '1.3'}, self.status('chat-1'), self.status(None, 2)]
        write(self.group / 'sid1' / 'wire.jsonl', lines + [{'timestamp': epoch(3), 'message': {
            'type': 'SubagentEvent', 'payload': {'event': self.status('chat-sub')['message']}}}])
        write(self.group / 'sid2' / 'wire.jsonl', lines + [self.status('chat-3', 4)])     # a fork
        write(self.group / 'sid1' / 'subagents' / 'a1' / 'wire.jsonl', [self.status('chat-sub', 3)])
        self.assertEqual(len(kimi.files()), 3)
        totals, rows = self.totals(kimi.SOURCE)
        self.assertEqual((totals['requests'], totals['input'], totals['cache_read']), (4, 400, 3600))
        self.assertEqual(sum(row['requests'] for row in rows if row['sidechain']), 1)


class Pi(AgentLogs):
    def setUp(self):
        super().setUp()
        self.agent = self.root / 'pa'
        os.environ['PI_CODING_AGENT_DIR'] = str(self.agent)
        self.folder = self.agent / 'sessions' / '--work-app--'

    def header(self, ident='p1', cwd='/work/app'):
        return {'type': 'session', 'version': 3, 'id': ident, 'timestamp': iso(), 'cwd': cwd}

    def reply(self, ident, minute=1, response='msg_1', provider='Anthropic', **usage):
        usage = dict({'input': 40, 'output': 300, 'cacheRead': 8000, 'cacheWrite': 500, 'totalTokens': 8840,
                      'cost': {'total': 0.021}}, **usage)
        message = {'role': 'assistant', 'content': [{'type': 'text', 'text': 'secret'}], 'provider': provider,
                   'model': 'claude-sonnet-4-5', 'timestamp': int(epoch(minute) * 1000), 'usage': usage,
                   'stopReason': 'stop'}
        if response:
            message['responseId'] = response
        return {'type': 'message', 'id': ident, 'parentId': None, 'timestamp': iso(minute), 'message': message}

    def test_normal_file_keeps_input_and_splits_the_one_hour_cache(self):
        path = self.folder / '2026-12-01T10-00-00-000Z_p1.jsonl'
        write(path, [self.header(), {'type': 'model_change', 'id': 'e1', 'parentId': None, 'timestamp': iso(),
                                     'provider': 'anthropic', 'modelId': 'claude-sonnet-4-5'},
                     {'type': 'message', 'id': 'e2', 'timestamp': iso(), 'message': {'role': 'user', 'content': 'x'}},
                     self.reply('e5', cacheWrite1h=200, reasoning=100),
                     self.reply('e6', 2, response=None, provider='openrouter', input=7, cacheRead=0, cacheWrite=0),
                     self.reply('e7', 3, response='msg_x', input=0, output=0, cacheRead=0, cacheWrite=0)])
        self.assertEqual(pi.files(), [(str(path), str(self.agent))])
        records = self.by_key(pi.parse(str(path), 0, {})[0])
        self.assertEqual(set(records), {'r:msg_1', f'e:e6:{iso(2)}'})          # the empty response is skipped
        record = records['r:msg_1']
        self.assertEqual(record.comps, [40, 300, 8000, 300, 200, 100])        # input is already uncached
        self.assertEqual((record.model, record.route, record.project), ('claude-sonnet-4-5', 'anthropic', '/work/app'))
        self.assertEqual(records[f'e:e6:{iso(2)}'].route, 'openrouter')
        os.environ['PI_CODING_AGENT_DIR'] = str(self.root / 'missing')
        self.assertEqual(list(pi.files()), [])

    def test_incremental_read_keeps_the_header_cwd(self):
        path = self.folder / 's.jsonl'
        write(path, [self.header(), self.reply('e5')])
        records, offset, state = pi.parse(str(path), 0, {})
        write(path, [self.reply('e6', 2, response='msg_2')], 'a')
        records, _, _ = pi.parse(str(path), offset, roundtrip(state))
        self.assertEqual([(r.key, r.project) for r in records], [('r:msg_2', '/work/app')])

    def test_fork_and_clone_copies_count_once(self):
        entries = [self.reply('e5'), self.reply('e6', 2, response=None)]
        write(self.folder / 'a.jsonl', [self.header()] + entries)
        write(self.folder / 'b.jsonl', [self.header('p2')] + entries + [self.reply('e9', 4, response='msg_9')])
        totals, _ = self.totals(pi.SOURCE)
        self.assertEqual((totals['requests'], totals['input'], totals['output']), (3, 120, 900))


class Copilot(AgentLogs):
    def setUp(self):
        super().setUp()
        self.home = self.root / 'ch'
        os.environ['COPILOT_HOME'] = str(self.home)
        self.sessions = self.home / 'session-state'

    def start(self, session='sid1', cwd='/work/app'):
        return {'type': 'session.start', 'id': 'ev0', 'timestamp': iso(),
                'data': {'sessionId': session, 'context': {'cwd': cwd, 'gitRoot': '/work'}}}

    def usage(self, event, minute=1, call=None, source='sid1', sequence=1, **tokens):
        usage = dict({'model': 'claude-sonnet-4.5', 'inputTokens': 1000, 'outputTokens': 200, 'cacheReadTokens': 600,
                      'cacheWriteTokens': 100, 'reasoningTokens': 50, 'copilotUsage': {'totalNanoAiu': 10},
                      'accounting': {'sourceSessionId': source, 'sequence': sequence}}, **tokens)
        if call:
            usage['apiCallId'] = call
        return {'type': 'session.usage_record', 'id': event, 'timestamp': iso(minute), 'data': {'usage': usage}}

    def shutdown(self):
        metrics = {'claude-sonnet-4.5': {'requests': {'count': 9}, 'usage': {
            'inputTokens': 99999, 'outputTokens': 9999, 'cacheReadTokens': 0, 'cacheWriteTokens': 0}}}
        return {'type': 'session.shutdown', 'id': 'ev9', 'timestamp': iso(30), 'data': {'modelMetrics': metrics}}

    def test_normal_file_subtracts_both_cache_buckets(self):
        path = self.sessions / 'sid1' / 'events.jsonl'
        write(path, [self.start(), {'type': 'session.model_change', 'id': 'ev1', 'timestamp': iso(),
                                    'data': {'newModel': 'gpt-5'}},
                     {'type': 'user.message', 'id': 'ev2', 'timestamp': iso(), 'data': {'content': 'secret'}},
                     self.usage('ev3', call='call-1'),
                     self.usage('ev4', 2, model=None, outputTokens=10, reasoningTokens=40, sequence=2),
                     self.shutdown()])
        self.assertEqual(copilot.files(), [(str(path), str(self.home))])
        records = self.by_key(copilot.parse(str(path), 0, {})[0])
        self.assertEqual(set(records), {'c:call-1', 's:sid1:2'})
        record = records['c:call-1']
        self.assertEqual(record.comps, [1000 - 600 - 100, 200, 600, 100, 0, 50])
        self.assertEqual((record.model, record.route, record.project), ('claude-sonnet-4.5', 'direct', '/work/app'))
        other = records['s:sid1:2']
        self.assertEqual((other.model, other.comps[1], other.comps[5]), ('gpt-5', 50, 40))   # reasoning > output
        os.environ['COPILOT_HOME'] = str(self.root / 'missing')
        self.assertEqual(list(copilot.files()), [])

    def test_incremental_read_and_workspace_fallback(self):
        path = self.sessions / 'sid1' / 'events.jsonl'
        write(path, [self.start(), self.usage('ev1', call='call-1')])
        records, offset, state = copilot.parse(str(path), 0, {})
        write(path, [self.usage('ev2', 2, call='call-2')], 'a')
        records, _, _ = copilot.parse(str(path), offset, roundtrip(state))
        self.assertEqual([(r.key, r.project) for r in records], [('c:call-2', '/work/app')])
        other = self.sessions / 'sid2' / 'events.jsonl'
        write(other, [self.usage('ev1', source='sid2', sequence=0)])
        (other.parent / 'workspace.yaml').write_text('id: sid2\ncwd: "/work/other"\n')
        (record,) = copilot.parse(str(other), 0, {})[0]
        self.assertEqual((record.key, record.project), ('e:sid2:ev1', '/work/other'))

    def test_resumed_copies_count_once_and_shutdown_totals_add_nothing(self):
        write(self.sessions / 'sid1' / 'events.jsonl',
              [self.start(), self.usage('ev1', call='call-1'), self.usage('ev2', 2, sequence=2), self.shutdown(),
               {'type': 'session.usage_checkpoint', 'id': 'ev8', 'timestamp': iso(20),
                'data': self.shutdown()['data']}])
        write(self.sessions / 'sid2' / 'events.jsonl',
              [self.start('sid2'), self.usage('evA', call='call-1'), self.usage('evB', 2, sequence=2),
               self.usage('evC', 3, call='call-3', source='sid2'), self.shutdown()])
        totals, _ = self.totals(copilot.SOURCE)
        self.assertEqual((totals['requests'], totals['input'], totals['output'], totals['cache_read']),
                         (3, 900, 600, 1800))


if __name__ == '__main__':
    unittest.main()
