"""Antigravity (local language server) and Windsurf (cached plan) readers, against a fake /proc tree,
fake loopback connections and temporary SQLite files.

Every test runs with HOME, XDG_CONFIG_HOME and _codeium.PROC pointed into a temporary directory, so
nothing here reads the real home or the real /proc. http.client's connection classes are replaced by
a fake that pins the host to 127.0.0.1 and fails on any request a test did not expect: no socket is
opened.
"""

import dataclasses
import hashlib
import http.client
import json
import os
import socket
import sqlite3
import ssl
import struct
import subprocess
import sys
import tempfile
import time
import types
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from ai_usage.limits import LimitError
from ai_usage.quota import _codeium, _macproc, antigravity, providers, windsurf

NOW = time.time()
TOKEN = 'SECRET-csrf-0f9e8d7c'
HUB_TOKEN = 'SECRET-hub-5a6b7c8d'
EMAIL = 'ada@example.invalid'
UID = os.getuid()
SERVER = '/usr/share/antigravity/resources/app/extensions/antigravity/bin/language_server_linux_x64'


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat().replace('+00:00', 'Z')


def error_text(error):
    """Everything an error carries, down its __cause__/__context__ chain."""
    parts, seen = [], set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        parts += [str(error), repr(error), repr(error.args), repr(getattr(error, 'detail', '')), repr(vars(error))]
        error = error.__cause__ or error.__context__
    return '\n'.join(parts)


def antigravity_argv(token=TOKEN, *extra):
    argv = [SERVER]
    if token is not None:
        argv += ['--csrf_token', token]
    return tuple(argv + ['--extension_server_port', '43210', '--app_data_dir', 'antigravity', *extra])


# upstream-shaped answers: CodexBar AntigravityStatusProbe+ResponseModels.swift:3-77,
# AntigravityQuotaSummaryParser.swift:104-171; wusimpl types.ts:19-43; antigravity-pulse quota-fetcher.ts:62-83
STATUS = {'userStatus': {
    'email': EMAIL,
    'planStatus': {'planInfo': {'planName': 'Pro', 'monthlyPromptCredits': 50000, 'monthlyFlowCredits': 150000},
                   'availablePromptCredits': 42000, 'availableFlowCredits': 149000},
    'userTier': {'id': 'g1-ultra-tier', 'name': 'Google AI Ultra',
                 'availableCredits': [{'creditType': 'GOOGLE_ONE_AI', 'creditAmount': '1000',
                                       'minimumCreditAmountForUsage': '50'}]},
    'cascadeModelConfigData': {'clientModelConfigs': [
        {'label': 'Gemini 3 Pro (High)', 'modelOrAlias': {'model': 'MODEL_PLACEHOLDER_M7'},
         'quotaInfo': {'remainingFraction': 0.6, 'resetTime': iso(NOW + 3600)}},
        {'label': 'Gemini 3 Pro (High)', 'modelOrAlias': {'model': 'MODEL_PLACEHOLDER_M8'},
         'quotaInfo': {'remainingFraction': 0.8, 'resetTime': iso(NOW + 3600)}},
        {'label': 'Claude Sonnet 4.5', 'modelOrAlias': {'model': 'MODEL_CLAUDE'},
         'quotaInfo': {'resetTime': iso(NOW + 7200)}},                       # no fraction: unknown
        {'label': '', 'modelOrAlias': {'model': 'MODEL_GPT_OSS'},
         'quotaInfo': {'remainingFraction': 1, 'resetTime': str(int(NOW + 600))}},
        {'label': 'No quota', 'modelOrAlias': {'model': 'MODEL_NONE'}},
    ]}}}
SUMMARY = {'response': {'groups': [
    {'displayName': 'Gemini Models', 'buckets': [
        {'bucketId': 'gemini-5h', 'displayName': 'Five-hour limit', 'window': '5h', 'remainingFraction': 0.75,
         'resetTime': iso(NOW + 3600)},
        {'bucketId': 'gemini-weekly', 'displayName': 'Weekly limit', 'remaining': {'remainingFraction': 0.5},
         'resetTime': iso(NOW + 3 * 86400)}]},
    {'displayName': 'Claude and GPT models', 'buckets': [
        {'bucketId': 'claude-gpt-5h', 'remaining': {'case': 'remainingFraction', 'value': 0.2},
         'resetTime': iso(NOW + 1800)},
        {'bucketId': 'claude-gpt-weekly', 'disabled': True, 'remainingFraction': 0.9},
        {'bucketId': 'claude-gpt-image', 'displayName': 'Images', 'remainingFraction': 0.3},
        {'bucketId': 'claude-gpt-unknown', 'resetTime': iso(NOW + 600)}]}]}}


def tcp_hex(address):
    """An address as /proc/net/tcp{,6} prints it: 32-bit words in host byte order."""
    if ':' not in address:
        return '%08X' % struct.unpack('=I', socket.inet_aton(address))[0]
    packed = socket.inet_pton(socket.AF_INET6, address)
    return ''.join('%08X' % struct.unpack('=I', packed[index:index + 4])[0] for index in range(0, 16, 4))


class FakeProc:
    """A /proc tree: <pid>/{status,cmdline,fd/*} and net/{tcp,tcp6}."""

    def __init__(self, root):
        self.root = root
        self.rows = {'tcp': [], 'tcp6': []}
        (root / 'net').mkdir(parents=True)
        self.flush()

    def process(self, pid, argv, uid=UID, inodes=(), uids=None):
        folder = self.root / str(pid)
        (folder / 'fd').mkdir(parents=True)
        self.argv(pid, argv)
        values = uids or (uid, uid, uid, uid)
        (folder / 'status').write_text('Name:\tlanguage_server\nUmask:\t0022\nState:\tS (sleeping)\n'
                                       f'Uid:\t{values[0]}\t{values[1]}\t{values[2]}\t{values[3]}\n'
                                       f'Gid:\t{uid}\t{uid}\t{uid}\t{uid}\n')
        os.symlink('/dev/null', folder / 'fd' / '0')
        os.symlink('pipe:[77]', folder / 'fd' / '1')
        for index, inode in enumerate(inodes):
            os.symlink(f'socket:[{inode}]', folder / 'fd' / str(index + 3))

    def argv(self, pid, argv):
        (self.root / str(pid) / 'cmdline').write_bytes(b'\0'.join(part.encode() for part in argv) + b'\0')

    def listen(self, port, inode, address='127.0.0.1', state='0A'):
        table = 'tcp6' if ':' in address else 'tcp'
        number = len(self.rows[table])
        remote = '0' * len(tcp_hex(address))
        self.rows[table].append(f'{number:4d}: {tcp_hex(address)}:{port:04X} {remote}:0000 {state} '
                                f'00000000:00000000 00:00000000 00000000  {UID}        0 {inode} 1 '
                                f'0000000000000000 100 0 0 10 0')
        self.flush()

    def flush(self):
        header = '  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode'
        for table, rows in self.rows.items():
            (self.root / 'net' / table).write_text('\n'.join([header, *rows]) + '\n')


class Response:
    def __init__(self, status, payload):
        self.status = status
        self.payload = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def read(self, amount=None):
        return self.payload if amount is None else self.payload[:amount]


class Loopback:
    """Stands in for http.client's connection classes. ``routes`` maps a method name, or
    (scheme, port, method), to (status, payload) or an exception."""

    def __init__(self, routes=None):
        self.routes, self.calls = dict(routes or {}), []

    def connection(self, scheme):
        loopback = self

        class Connection:
            def __init__(self, host, port, timeout=None, context=None):
                assert host == '127.0.0.1', host
                assert timeout is not None and 0 < timeout <= _codeium.REQUEST_TIMEOUT, timeout
                if scheme == 'https':
                    assert isinstance(context, ssl.SSLContext) and context.verify_mode == ssl.CERT_NONE
                self.port, self.answer = port, None

            def request(self, method, path, body=None, headers=None):
                name = path.rsplit('/', 1)[-1]
                loopback.calls.append({'scheme': scheme, 'port': self.port, 'method': method, 'path': path,
                                       'name': name, 'body': json.loads(body), 'headers': dict(headers)})
                answer = loopback.routes.get((scheme, self.port, name), loopback.routes.get(name))
                if answer is None:
                    raise AssertionError(f'unexpected request {scheme}:{self.port}{path}')
                if isinstance(answer, BaseException):
                    raise answer
                self.answer = answer

            def getresponse(self):
                return Response(*self.answer)

            def close(self):
                pass

        return Connection


class CodeiumCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / 'home'
        self.home.mkdir()
        env = patch.dict(os.environ, {'HOME': str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('XDG_CONFIG_HOME', None)
        self.assertEqual(os.path.expanduser('~'), str(self.home))
        self.proc = FakeProc(self.root / 'proc')
        # the /proc branch, whatever system runs the tests (the Windows and macOS classes switch
        # their own branch on after this)
        for target, name, value in ((_codeium, 'PROC', str(self.root / 'proc')),
                                    (_codeium, 'WINDOWS', False), (_codeium, 'MAC', False),
                                    (antigravity, 'sys', types.SimpleNamespace(platform='linux'))):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.loop = self.route({})

    def route(self, routes):
        loopback = Loopback(routes)
        for name, scheme in (('HTTPSConnection', 'https'), ('HTTPConnection', 'http')):
            patcher = patch.object(_codeium.http.client, name, loopback.connection(scheme))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.loop = loopback
        return loopback

    def state(self):
        found = {}
        for path in sorted(self.root.rglob('*')):
            key = str(path.relative_to(self.root))
            if path.is_symlink():
                found[key] = 'link:' + os.readlink(path)
            elif path.is_file():
                found[key] = hashlib.sha256(path.read_bytes()).hexdigest()
            else:
                found[key] = 'dir'
        return found

    def fails(self, module, code, *secrets):
        before = self.state()
        with self.assertRaises(LimitError) as caught:
            module.read({})
        self.assertEqual(caught.exception.code, code, error_text(caught.exception))
        for secret in secrets:
            self.assertNotIn(secret, error_text(caught.exception))
        self.assertEqual(self.state(), before)
        return caught.exception

    def report(self, module, *secrets):
        before = self.state()
        report = module.read({})
        self.assertEqual(self.state(), before)
        text = json.dumps(dataclasses.asdict(report), default=str)
        for secret in secrets:
            self.assertNotIn(secret, text)
        self.assertEqual(len(report.accounts), 1)
        return report.accounts[0]

    def running(self, pid=4242, argv=None, ports=((43001, '127.0.0.1'), (43002, '0.0.0.0'))):
        """An Antigravity server owning ``ports``; returns its port numbers."""
        inodes = [9000 + index for index in range(len(ports))]
        self.proc.process(pid, argv or antigravity_argv(), inodes=inodes)
        for (port, address), inode in zip(ports, inodes):
            self.proc.listen(port, inode, address)
        return [port for port, _ in ports]


# discovery --------------------------------------------------------------------------------------------------


class ContractTests(CodeiumCase):
    def test_providers_are_discovered_with_exact_hosts(self):
        found = providers()
        self.assertNotIn('_codeium', found)
        for module, hosts in ((antigravity, ('127.0.0.1',)), (windsurf, ())):
            provider = module.PROVIDER
            self.assertIs(found[provider.id], provider)
            self.assertEqual((provider.kind, provider.hosts, provider.verified), ('local', hosts, False))
            self.assertTrue(provider.key_hint and provider.notes and callable(provider.detect))

    def test_detect_only_checks_existence(self):
        self.assertFalse(antigravity.detect())
        self.assertFalse(windsurf.detect())
        for path in (self.home / '.config/Antigravity', self.home / '.gemini/antigravity',
                     self.home / '.config/Windsurf/User/globalStorage/state.vscdb'):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('SECRET') if path.suffix else path.mkdir()
            path.chmod(0)

        def refuse(*args, **kwargs):
            raise AssertionError('detect() opened or listed something')
        with patch('builtins.open', refuse), patch('io.open', refuse), patch('os.open', refuse), \
                patch('os.listdir', refuse), patch('os.scandir', refuse), patch('sqlite3.connect', refuse), \
                patch.object(_codeium, 'processes', refuse):
            self.assertTrue(antigravity.detect())
            self.assertTrue(windsurf.detect())
        (self.home / '.config/Antigravity').chmod(0o700)
        (self.home / '.config/Antigravity').rmdir()
        self.assertTrue(antigravity.detect())        # ~/.gemini/antigravity alone is enough
        (self.home / '.gemini/antigravity').chmod(0o700)

    def test_detect_follows_xdg_config_home(self):
        os.environ['XDG_CONFIG_HOME'] = str(self.home / 'xdg')
        (self.home / 'xdg/Antigravity').mkdir(parents=True)
        self.assertTrue(antigravity.detect())
        os.environ['XDG_CONFIG_HOME'] = 'relative/ignored'
        self.assertFalse(antigravity.detect())

    def test_classifier_keeps_products_apart(self):
        windsurf_server = '/usr/share/windsurf/resources/app/extensions/windsurf/bin/language_server_linux_x64'
        cases = [
            (antigravity_argv(), 'antigravity'),
            ((SERVER, '--app_data_dir=antigravity-ide', '--csrf_token', TOKEN), 'antigravity'),
            (('/opt/antigravity/bin/language_server_linux_arm', '--csrf_token', TOKEN), 'antigravity'),
            (('/home/u/.local/bin/agy', '--hub', '--hub-port=6000', '--app_data_dir=antigravity'), 'antigravity'),
            ((windsurf_server, '--ide_name', 'windsurf', '--csrf_token', TOKEN), 'windsurf'),
            ((windsurf_server, '--ide_name=windsurf-next', '--csrf_token', TOKEN), 'windsurf'),
            # a Windsurf server opened on a folder named antigravity stays Windsurf
            ((windsurf_server, '--ide_name', 'windsurf', '--workspace_id', 'file_home_u_antigravity',
              '--database_dir', '/home/u/antigravity/', '--csrf_token', TOKEN), 'windsurf'),
            # exact flags win over the install path
            (('/opt/antigravity/language_server_linux_x64', '--ide_name', 'vscode'), None),
            # both markers, or conflicting values: refused
            ((SERVER, '--ide_name', 'windsurf', '--app_data_dir', 'antigravity'), None),
            ((SERVER, '--app_data_dir', 'antigravity', '--app_data_dir', 'other'), None),
            # not a language server, or the tokenless agy CLI
            (('/usr/bin/antigravity', '--app_data_dir', 'antigravity'), None),
            (('/home/u/.local/bin/agy', '--app_data_dir=antigravity'), None),
            (('/usr/bin/python3', '/tmp/language_server_linux_x64', '--app_data_dir', 'antigravity'), None),
            (('/opt/x/language_server_linux_x64', '--app_data_dir', 'antigravityx'), None),
        ]
        for argv, expected in cases:
            self.assertEqual(_codeium.product(argv), expected, argv)

    def test_token_from_argv_is_exact(self):
        self.assertEqual(_codeium.argv_token(antigravity_argv()), TOKEN)
        self.assertEqual(_codeium.argv_token((SERVER, f'--csrf_token={TOKEN}')), TOKEN)
        self.assertIsNone(_codeium.argv_token((SERVER, '--csrf_token', '--app_data_dir', 'antigravity')))
        self.assertIsNone(_codeium.argv_token((SERVER, '--csrf_token', 'short')))
        self.assertIsNone(_codeium.argv_token((SERVER, '--csrf_token', 'bad token\r\nX: y')))
        self.assertIsNone(_codeium.argv_token((SERVER, '--csrf_token', TOKEN, '--csrf_token', 'other-token-1')))

    def test_server_repr_hides_the_token(self):
        server = _codeium.Server(1, antigravity_argv(), (1,), TOKEN)
        self.assertNotIn(TOKEN, repr(server))


class NotRunningTests(CodeiumCase):
    def test_no_process_is_not_running_without_requests(self):
        self.proc.process(100, ('/usr/bin/bash',))
        self.proc.process(101, ('/usr/lib/firefox/firefox', '--app_data_dir', 'antigravity'))
        self.fails(antigravity, 'not_running')
        self.assertEqual(self.loop.calls, [])

    def test_unreadable_proc_is_not_running(self):
        _codeium.PROC = str(self.root / 'missing')
        self.fails(antigravity, 'not_running')

    def test_another_users_server_is_ignored(self):
        self.running(pid=500)
        (self.proc.root / '500' / 'status').write_text(f'Uid:\t{UID + 1}\t{UID + 1}\t{UID + 1}\t{UID + 1}\n')
        self.fails(antigravity, 'not_running', TOKEN)
        self.proc.process(501, antigravity_argv(), uids=(UID, UID + 1, UID, UID), inodes=[9100])
        self.proc.listen(43100, 9100)
        self.fails(antigravity, 'not_running', TOKEN)            # a setuid-like mix is not ours either
        self.assertEqual(self.loop.calls, [])

    def test_a_windsurf_server_is_not_antigravity(self):
        argv = ('/usr/share/windsurf/bin/language_server_linux_x64', '--ide_name', 'windsurf', '--csrf_token', TOKEN,
                '--database_dir', '/home/u/antigravity/db')
        self.proc.process(600, argv, inodes=[9600])
        self.proc.listen(43600, 9600)
        self.fails(antigravity, 'not_running', TOKEN)
        self.assertEqual(self.loop.calls, [])

    def test_other_platforms_are_unsupported(self):
        self.running()
        for platform in ('freebsd14', 'sunos5'):
            with patch.object(antigravity, 'sys', types.SimpleNamespace(platform=platform)):
                self.fails(antigravity, 'unsupported', TOKEN)
        self.assertEqual(self.loop.calls, [])


# ports ------------------------------------------------------------------------------------------------------


class PortTests(CodeiumCase):
    def test_only_the_pids_own_reachable_listeners_count(self):
        self.proc.process(700, antigravity_argv(), inodes=[1, 2, 3, 4, 5, 6, 7])
        self.proc.listen(41001, 1, '127.0.0.1')
        self.proc.listen(41002, 2, '0.0.0.0')
        self.proc.listen(41003, 3, '::')
        self.proc.listen(41004, 4, '::ffff:127.0.0.1')
        self.proc.listen(41005, 5, '192.168.1.5')                # not reachable at 127.0.0.1
        self.proc.listen(41006, 6, '::1')                        # IPv6 loopback only
        self.proc.listen(41007, 7, '127.0.0.1', state='01')      # established, not listening
        self.proc.listen(41008, 88, '127.0.0.1')                 # another process's socket
        self.assertEqual(_codeium.listening_ports(700), (41001, 41002, 41003, 41004))

    def test_a_port_shared_with_a_foreign_socket_is_refused(self):
        self.proc.process(701, antigravity_argv(), inodes=[11, 12])
        self.proc.listen(42001, 11, '::')
        self.proc.listen(42001, 99, '127.0.0.1')                 # someone else holds 127.0.0.1:42001
        self.proc.listen(42002, 12, '127.0.0.1')
        self.assertEqual(_codeium.listening_ports(701), (42002,))

    def test_a_server_without_an_own_port_is_never_asked(self):
        self.proc.process(702, antigravity_argv(), inodes=[21])
        self.proc.listen(43210, 77, '127.0.0.1')                 # the --extension_server_port, not its own
        self.proc.listen(43211, 78, '127.0.0.1')
        self.fails(antigravity, 'unsupported', TOKEN)
        self.assertEqual(self.loop.calls, [])

    def test_unreadable_socket_table_proves_nothing(self):
        self.proc.process(703, antigravity_argv(), inodes=[31])
        self.proc.listen(43301, 31)
        (self.proc.root / 'net' / 'tcp').unlink()
        (self.proc.root / 'net' / 'tcp').mkdir()                 # unreadable as a file
        self.assertEqual(_codeium.listening_ports(703), ())

    def test_requests_only_reach_owned_ports_and_never_the_extension_port(self):
        self.running(ports=((43001, '127.0.0.1'),))
        self.proc.listen(43210, 4000, '127.0.0.1')               # --extension_server_port, owned by the IDE
        self.route({'GetUserStatus': (200, STATUS), 'RetrieveUserQuotaSummary': (404, b'')})
        self.report(antigravity, TOKEN)
        self.assertTrue(self.loop.calls)
        self.assertEqual({call['port'] for call in self.loop.calls}, {43001})

    def test_the_helper_refuses_unowned_ports_and_other_methods(self):
        server = _codeium.Server(4242, antigravity_argv(), (43001,), TOKEN)
        self.running()
        deadline = time.monotonic() + 5
        for port, scheme, method in ((43002, 'https', 'GetUserStatus'), (43001, 'ftp', 'GetUserStatus'),
                                     (43001, 'https', 'ResetUserQuota'), (43001, 'https', 'GetUnleashData')):
            with self.assertRaises(LimitError) as caught:
                _codeium.call(server, port, scheme, method, {}, deadline)
            self.assertEqual(caught.exception.code, 'unsupported')
        self.assertEqual(self.loop.calls, [])

    def test_a_reused_pid_gets_nothing(self):
        self.running()
        seen, usable, reasons = antigravity.servers()
        self.assertTrue(seen and usable)
        self.proc.argv(4242, ('/usr/bin/something-else', '--csrf_token', 'not-the-same'))
        with self.assertRaises(LimitError) as caught:
            _codeium.call(usable[0], 43001, 'https', 'GetUserStatus', {}, time.monotonic() + 5)
        self.assertEqual(caught.exception.code, 'not_running')
        self.assertEqual(self.loop.calls, [])


# reading ----------------------------------------------------------------------------------------------------


class AntigravityReadTests(CodeiumCase):
    def test_quota_summary_plan_email_and_credits(self):
        self.running()
        self.route({'GetUserStatus': (200, STATUS), 'RetrieveUserQuotaSummary': (200, SUMMARY)})
        row = self.report(antigravity, TOKEN)
        self.assertEqual((row.name, row.plan, row.provider, row.origin), (EMAIL, 'Google AI Ultra', 'Antigravity', 'local'))
        windows = {item.label: item for item in row.windows}
        self.assertEqual(set(windows), {'5 saat · Gemini Models', 'Haftalık · Gemini Models',
                                        '5 saat · Claude and GPT models', 'Images · Claude and GPT models'})
        self.assertEqual([(item.minutes, item.remaining, item.kind, item.general) for item in
                          (windows['5 saat · Gemini Models'], windows['Haftalık · Gemini Models'],
                           windows['5 saat · Claude and GPT models'], windows['Images · Claude and GPT models'])],
                         [(300, 75.0, 'scoped', False), (10080, 50.0, 'scoped', False),
                          (300, 20.0, 'scoped', False), (None, 30.0, '', False)])
        self.assertEqual(windows['Haftalık · Gemini Models'].scope, 'Gemini Models')
        self.assertEqual(windows['5 saat · Gemini Models'].reset, int(NOW + 3600))
        self.assertFalse(any(item.general for item in row.windows))
        self.assertEqual(row.extras['balances'], [
            {'label': 'Prompt kredisi', 'amount': 42000.0, 'unit': 'credits'},
            {'label': 'Flow kredisi', 'amount': 149000.0, 'unit': 'credits'},
            {'label': 'AI kredisi · GOOGLE_ONE_AI', 'amount': 1000.0, 'unit': 'credits'}])

    def test_requests_are_read_only_connect_calls_on_loopback(self):
        self.running()
        self.route({'GetUserStatus': (200, STATUS), 'RetrieveUserQuotaSummary': (200, SUMMARY)})
        self.report(antigravity, TOKEN)
        self.assertEqual([call['name'] for call in self.loop.calls], ['GetUserStatus', 'RetrieveUserQuotaSummary'])
        for call in self.loop.calls:
            self.assertEqual((call['scheme'], call['port'], call['method']), ('https', 43001, 'POST'))
            self.assertTrue(call['path'].startswith('/exa.language_server_pb.LanguageServerService/'))
            self.assertEqual(call['body'], {'metadata': {'ideName': 'antigravity', 'extensionName': 'antigravity',
                                                         'ideVersion': 'unknown', 'locale': 'en'}})
            self.assertNotIn('force', json.dumps(call['body']).lower())
            self.assertEqual(call['headers']['X-Codeium-Csrf-Token'], TOKEN)
            self.assertEqual(call['headers']['Connect-Protocol-Version'], '1')
            self.assertEqual(call['headers']['Content-Type'], 'application/json')

    def test_without_a_summary_the_per_model_rows_are_shown(self):
        self.running()
        self.route({'GetUserStatus': (200, STATUS), 'RetrieveUserQuotaSummary': (404, b'not found')})
        row = self.report(antigravity, TOKEN)
        windows = {item.label: item for item in row.windows}
        # duplicate labels keep the most constrained row; no fraction = unknown, skipped
        self.assertEqual(set(windows), {'Gemini 3 Pro (High)', 'MODEL_GPT_OSS'})
        self.assertEqual((windows['Gemini 3 Pro (High)'].remaining, windows['Gemini 3 Pro (High)'].minutes), (60.0, None))
        self.assertEqual(windows['MODEL_GPT_OSS'].reset, int(NOW + 600))   # epoch-seconds string
        self.assertFalse(any(item.general for item in row.windows))

    def test_a_summary_with_root_groups_or_an_error_code(self):
        root = {'groups': SUMMARY['response']['groups']}
        self.assertEqual(len(antigravity.summary_windows(root)), 4)
        self.assertEqual(antigravity.summary_windows({'code': 5, **root}), [])
        self.assertEqual(antigravity.summary_windows({'code': 'ok', **root}), antigravity.summary_windows(root))
        with self.assertRaises(LimitError):
            antigravity.parse({'code': 'permission_denied', **STATUS})

    def test_cadence_falls_back_to_the_bucket_id(self):
        for bucket, minutes in (({'bucketId': 'gemini-5h'}, 300), ({'bucketId': 'x', 'displayName': 'Weekly limit'}, 10080),
                                ({'bucketId': 'gpt_session'}, 300), ({'bucketId': 'x', 'window': 'weekly'}, 10080),
                                ({'bucketId': 'gemini-weekly', 'window': 'daily'}, None), ({'bucketId': 'other'}, None)):
            self.assertEqual(antigravity._cadence(bucket), minutes, bucket)

    def test_https_then_http_on_each_port(self):
        self.running(ports=((43001, '127.0.0.1'), (43002, '127.0.0.1')))
        refused = ConnectionRefusedError(111, 'refused')
        self.route({('https', 43001, 'GetUserStatus'): ssl.SSLError('wrong version number'),
                    ('http', 43001, 'GetUserStatus'): refused,
                    ('https', 43002, 'GetUserStatus'): refused,
                    ('http', 43002, 'GetUserStatus'): (200, STATUS),
                    ('http', 43002, 'RetrieveUserQuotaSummary'): (200, SUMMARY)})
        row = self.report(antigravity, TOKEN)
        self.assertEqual(len(row.windows), 4)
        self.assertEqual([(call['scheme'], call['port']) for call in self.loop.calls],
                         [('https', 43001), ('http', 43001), ('https', 43002), ('http', 43002), ('http', 43002)])

    def test_failures_never_carry_the_token(self):
        self.running()
        leaky = OSError(f'connection to 127.0.0.1 with X-Codeium-Csrf-Token: {TOKEN} failed')
        for answer, code in ((leaky, 'network'), (TimeoutError('timed out'), 'network'),
                             (http.client.RemoteDisconnected(TOKEN), 'network'), ((500, TOKEN.encode()), 'http'),
                             ((401, b'missing CSRF token'), 'http'), ((302, b''), 'http'),
                             ((200, b'{"userStatus": "' + TOKEN.encode() + b'"'), 'http'),
                             ((200, {'userStatus': None, 'echo': TOKEN}), 'http'), ((200, [TOKEN]), 'http')):
            with self.subTest(answer=repr(answer)[:40]):
                self.route({'GetUserStatus': answer})
                self.fails(antigravity, code, TOKEN)

    def test_a_large_answer_is_refused(self):
        self.running(ports=((43001, '127.0.0.1'),))
        with patch.object(_codeium, 'LIMIT', 64):
            self.route({'GetUserStatus': (200, STATUS)})
            error = self.fails(antigravity, 'http', TOKEN)
        self.assertEqual(error.detail, 'too large')

    def test_the_deadline_stops_further_attempts(self):
        self.running()
        with patch.object(_codeium, 'DEADLINE', 0):
            self.fails(antigravity, 'network', TOKEN)
        self.assertEqual(self.loop.calls, [])

    def test_a_server_without_a_token_is_unsupported(self):
        self.running(argv=antigravity_argv(None))
        error = self.fails(antigravity, 'unsupported')
        self.assertEqual(error.detail, 'token')
        self.assertEqual(self.loop.calls, [])


class HubTokenTests(CodeiumCase):
    def daemon(self, name, data, mode=0o600):
        folder = self.home / '.gemini/antigravity/daemon'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_text(json.dumps(data))
        path.chmod(mode)
        return path

    def hub(self, pid=800):
        argv = ('/home/u/.local/bin/agy', '--hub', '--hub-port=51445', '--app_data_dir=antigravity')
        self.running(pid=pid, argv=argv, ports=((51445, '127.0.0.1'),))
        self.route({'GetUserStatus': (200, STATUS), 'RetrieveUserQuotaSummary': (200, SUMMARY)})

    def test_the_hub_file_of_this_pid_supplies_the_token(self):
        self.hub()
        self.daemon('hub_51445.json', {'pid': 800, 'csrfToken': HUB_TOKEN, 'httpsPort': 51445})
        self.daemon('hub_1.json', {'pid': 800, 'csrfToken': 'SECRET-other-file'})   # not this hub's port
        self.report(antigravity, HUB_TOKEN)
        self.assertEqual({call['headers']['X-Codeium-Csrf-Token'] for call in self.loop.calls}, {HUB_TOKEN})

    def test_a_hub_file_for_another_pid_or_a_link_is_refused(self):
        self.hub()
        self.daemon('hub_51445.json', {'pid': 801, 'csrfToken': HUB_TOKEN})
        self.fails(antigravity, 'unsupported', HUB_TOKEN)
        (self.home / '.gemini/antigravity/daemon/hub_51445.json').unlink()
        target = self.daemon('elsewhere.json', {'pid': 800, 'csrfToken': HUB_TOKEN})
        os.symlink(target, self.home / '.gemini/antigravity/daemon/hub_51445.json')
        self.fails(antigravity, 'unsupported', HUB_TOKEN)
        (self.home / '.gemini/antigravity/daemon/hub_51445.json').unlink()
        self.daemon('hub_51445.json', {'pid': True, 'csrfToken': HUB_TOKEN})
        self.fails(antigravity, 'unsupported', HUB_TOKEN)
        self.daemon('hub_51445.json', '{"pid": 800, "csrfToken": "' + HUB_TOKEN)      # broken JSON
        self.fails(antigravity, 'unsupported', HUB_TOKEN)
        self.assertEqual(self.loop.calls, [])

    def test_a_server_without_hub_port_takes_the_newest_file_naming_its_pid(self):
        self.running(pid=900, argv=antigravity_argv(None))
        self.route({'GetUserStatus': (200, STATUS), 'RetrieveUserQuotaSummary': (200, SUMMARY)})
        old = self.daemon('hub_100.json', {'pid': 900, 'csrfToken': 'SECRET-old-token'})
        os.utime(old, (NOW - 600, NOW - 600))
        self.daemon('hub_200.json', {'pid': 900, 'csrfToken': HUB_TOKEN})
        self.daemon('hub_300.json', {'pid': 901, 'csrfToken': 'SECRET-other-pid'})
        self.daemon('notes.txt', {'pid': 900, 'csrfToken': 'SECRET-not-a-hub-file'})
        self.report(antigravity, HUB_TOKEN)
        self.assertEqual({call['headers']['X-Codeium-Csrf-Token'] for call in self.loop.calls}, {HUB_TOKEN})

    def test_argv_token_wins_over_the_hub_file(self):
        self.running(pid=950, argv=antigravity_argv(TOKEN, '--hub-port=51445'))
        self.route({'GetUserStatus': (200, STATUS), 'RetrieveUserQuotaSummary': (200, SUMMARY)})
        self.daemon('hub_51445.json', {'pid': 950, 'csrfToken': HUB_TOKEN})
        self.report(antigravity, TOKEN, HUB_TOKEN)
        self.assertEqual({call['headers']['X-Codeium-Csrf-Token'] for call in self.loop.calls}, {TOKEN})


# Windsurf ---------------------------------------------------------------------------------------------------

DDL = 'CREATE TABLE ItemTable (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB)'
OWNER = """
import sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute("INSERT INTO ItemTable VALUES ('later', 'x')")
db.commit()
print('ready', flush=True)
sys.stdin.readline()
db.close()
"""
API_KEY = 'SECRET-sk-ws-01-abcdef'


class WindsurfTests(CodeiumCase):
    def database(self, rows, wal=True):
        path = self.home / '.config/Windsurf/User/globalStorage/state.vscdb'
        path.parent.mkdir(parents=True, exist_ok=True)
        for suffix in ('', '-wal', '-shm'):
            Path(str(path) + suffix).unlink(missing_ok=True)
        with closing(sqlite3.connect(path)) as db:
            if wal:
                db.execute('PRAGMA journal_mode=WAL')
            db.execute(DDL)
            db.executemany('INSERT INTO ItemTable (key, value) VALUES (?, ?)', rows)
            db.commit()
        return path

    def cached(self, data, encode=None):
        value = json.dumps(data)
        rows = [(windsurf.KEY, encode(value) if encode else value),
                ('windsurfAuthStatus', json.dumps({'apiKey': API_KEY}))]
        return self.database(rows)

    def test_missing_database_or_row_is_no_login(self):
        self.fails(windsurf, 'no_login')
        self.database([('windsurfAuthStatus', json.dumps({'apiKey': API_KEY}))])
        self.fails(windsurf, 'no_login', API_KEY)

    def test_daily_and_weekly_quota(self):
        self.cached({'planName': 'Pro', 'quotaUsage': {'dailyRemainingPercent': 70, 'weeklyRemainingPercent': 45.5,
                                                       'dailyResetAtUnix': int(NOW + 3600),
                                                       'weeklyResetAtUnix': int(NOW + 4 * 86400)}})
        queried = []
        original = windsurf._lookup

        def lookup(connection, sql, params):
            queried.append(params)
            return original(connection, sql, params)
        with patch.object(windsurf, '_lookup', lookup):
            row = self.report(windsurf, API_KEY)
        self.assertEqual(queried, [(windsurf.KEY,)])                    # the API key row is never read
        windows = {item.label: item for item in row.windows}
        self.assertEqual(row.plan, 'Pro')
        self.assertEqual((windows['Günlük'].minutes, windows['Günlük'].remaining, windows['Günlük'].reset),
                         (1440, 70.0, int(NOW + 3600)))
        self.assertEqual((windows['Haftalık'].minutes, windows['Haftalık'].remaining, windows['Haftalık'].kind,
                          windows['Haftalık'].scope), (10080, 45.5, 'scoped', 'Windsurf'))
        self.assertFalse(any(item.general for item in row.windows))

    def test_past_periods_are_dropped(self):
        self.cached({'planName': 'Pro', 'quotaUsage': {'dailyRemainingPercent': 70, 'weeklyRemainingPercent': 45,
                                                       'dailyResetAtUnix': int(NOW - 60),
                                                       'weeklyResetAtUnix': int(NOW + 86400)}})
        row = self.report(windsurf)
        self.assertEqual([item.label for item in row.windows], ['Haftalık'])
        self.cached({'quotaUsage': {'dailyRemainingPercent': 70, 'dailyResetAtUnix': int(NOW - 60)},
                     'usage': {'messages': 500, 'usedMessages': 1}})
        error = self.fails(windsurf, 'unsupported')                     # nothing current, no plan: not a login problem
        self.assertEqual(error.detail, 'no current quota')

    def test_counters_stand_in_only_for_a_missing_percent(self):
        # CodexBar WindsurfStatusProbe.swift:205-219: messages replace the daily percent, flow actions the weekly one
        self.cached({'planName': 'Pro', 'quotaUsage': {'dailyRemainingPercent': None, 'weeklyRemainingPercent': -5,
                                                       'weeklyResetAtUnix': int(NOW + 600)},
                     'usage': {'messages': 100, 'remainingMessages': 40, 'flowActions': 10, 'usedFlowActions': 1}})
        row = self.report(windsurf)
        windows = {item.label: item.remaining for item in row.windows}
        self.assertEqual(windows, {'Mesajlar': 40.0, 'Haftalık': 0.0})   # a negative percent is clamped, as upstream

    def test_message_and_flow_counters_on_older_plans(self):
        self.cached({'planName': 'Teams', 'endTimestamp': int((NOW + 10 * 86400) * 1000),
                     'usage': {'messages': 500, 'usedMessages': 125, 'flowActions': 1000, 'remainingFlowActions': 900}},
                    encode=lambda text: text.encode('utf-16-le'))
        row = self.report(windsurf)
        windows = {item.label: item for item in row.windows}
        self.assertEqual((windows['Mesajlar'].remaining, windows['Mesajlar'].minutes, windows['Mesajlar'].reset),
                         (75.0, None, None))
        self.assertEqual(windows['Flow eylemleri'].remaining, 90.0)
        self.cached({'planName': 'Teams', 'endTimestamp': int((NOW - 86400) * 1000),
                     'usage': {'messages': 500, 'usedMessages': 125}})
        self.assertEqual(self.report(windsurf).windows, [])              # an ended period shows nothing

    def test_unreadable_cache_is_unsupported(self):
        self.database([(windsurf.KEY, b'\xff\xfe{not json')])
        self.fails(windsurf, 'unsupported')
        self.database([(windsurf.KEY, '[1, 2]')])
        self.fails(windsurf, 'unsupported')

    def test_a_running_windsurf_keeps_its_wal_untouched(self):
        path = self.cached({'planName': 'Pro', 'quotaUsage': {'weeklyRemainingPercent': 10,
                                                              'weeklyResetAtUnix': int(NOW + 600)}})
        # the owner is another process, as Windsurf is: within one process SQLite shares one -shm mapping
        owner = subprocess.Popen([sys.executable, '-I', '-c', OWNER, str(path)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, text=True)
        self.addCleanup(owner.wait, 10)
        self.addCleanup(owner.stdin.close)
        self.addCleanup(owner.stdout.close)
        self.assertEqual(owner.stdout.readline().strip(), 'ready')
        self.assertTrue(Path(str(path) + '-wal').exists() and Path(str(path) + '-shm').exists())
        row = self.report(windsurf)
        self.assertEqual(row.windows[0].remaining, 10.0)


if __name__ == '__main__':
    unittest.main()


# Windows ---------------------------------------------------------------------------------------------------


WIN_SERVER = r'C:\Users\u\AppData\Local\Programs\Antigravity\resources\app\extensions\antigravity\bin\language_server_windows_x64.exe'
WIN_AGY = r'C:\Users\u\AppData\Local\Programs\Antigravity\bin\agy.exe'


class WindowsTests(CodeiumCase):
    """The Windows branch with _winproc's answers standing in for the Win32 API (the real calls run
    only on Windows, in .github/workflows/antigravity-windows.yml)."""

    def setUp(self):
        super().setUp()
        self.procs, self.ports, self.opened = [], {}, []
        fake = types.SimpleNamespace(
            processes=lambda: list(self.procs),
            owned=lambda pid: any(p == pid for p, _ in self.procs),
            argv_of=lambda pid: next((a for p, a in self.procs if p == pid), None),
            listening_ports=lambda pid: tuple(self.ports.get(pid, ())))
        for target, name, value in ((_codeium, 'WINDOWS', True), (_codeium, '_winproc', fake),
                                    (antigravity, 'sys', types.SimpleNamespace(platform='win32'))):
            patcher = patch.object(target, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        # /proc is never looked at on Windows
        patcher = patch.object(_codeium, 'PROC', str(self.root / 'no-proc'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_windows_paths_and_exe_names_are_classified(self):
        cases = [
            ((WIN_SERVER, '--app_data_dir', 'antigravity', '--csrf_token', TOKEN), 'antigravity'),
            ((WIN_SERVER.replace('x64', 'arm'), '--app_data_dir=antigravity-ide', '--csrf_token', TOKEN), 'antigravity'),
            ((WIN_SERVER, '--csrf_token', TOKEN), 'antigravity'),                      # the install path alone
            ((WIN_AGY, '--hub', '--hub-port=51445', '--app_data_dir=antigravity'), 'antigravity'),
            ((WIN_AGY.upper(), '--hub', '--app_data_dir=antigravity'), 'antigravity'),
            ((WIN_SERVER, '--ide_name', 'windsurf', '--csrf_token', TOKEN), 'windsurf'),
            ((WIN_AGY, '--app_data_dir=antigravity'), None),                          # agy without --hub
            ((r'C:\Python\python.exe', WIN_SERVER, '--app_data_dir', 'antigravity'), None),
            ((r'C:\x\language_server_windows_x64.exe.bak', '--app_data_dir', 'antigravity'), None),
        ]
        for argv, expected in cases:
            self.assertEqual(_codeium.product(argv), expected, argv)

    def test_a_server_with_the_token_in_argv_is_read(self):
        self.procs = [(4242, (WIN_SERVER, '--app_data_dir', 'antigravity', '--csrf_token', TOKEN,
                              '--extension_server_port', '43001'))]
        self.ports = {4242: (43001,)}
        self.route({'GetUserStatus': (200, STATUS), 'RetrieveUserQuotaSummary': (200, SUMMARY)})
        self.report(antigravity, TOKEN)
        self.assertEqual({call['port'] for call in self.loop.calls}, {43001})
        self.assertEqual({call['headers']['X-Codeium-Csrf-Token'] for call in self.loop.calls}, {TOKEN})

    def test_the_hub_file_supplies_the_token(self):
        self.procs = [(800, (WIN_AGY, '--hub', '--hub-port=51445', '--app_data_dir=antigravity'))]
        self.ports = {800: (51445,)}
        folder = self.home / '.gemini/antigravity/daemon'
        folder.mkdir(parents=True)
        (folder / 'hub_51445.json').write_text(json.dumps({'pid': 800, 'csrfToken': HUB_TOKEN}))
        self.route({'GetUserStatus': (200, STATUS), 'RetrieveUserQuotaSummary': (200, SUMMARY)})
        self.report(antigravity, HUB_TOKEN)
        self.assertEqual({call['headers']['X-Codeium-Csrf-Token'] for call in self.loop.calls}, {HUB_TOKEN})

    def test_a_linked_hub_file_or_no_port_is_refused(self):
        self.procs = [(800, (WIN_AGY, '--hub', '--hub-port=51445', '--app_data_dir=antigravity'))]
        folder = self.home / '.gemini/antigravity/daemon'
        folder.mkdir(parents=True)
        target = folder / 'elsewhere.json'
        target.write_text(json.dumps({'pid': 800, 'csrfToken': HUB_TOKEN}))
        (folder / 'hub_51445.json').symlink_to(target)
        self.ports = {800: (51445,)}
        self.fails(antigravity, 'unsupported', HUB_TOKEN)
        (folder / 'hub_51445.json').unlink()
        (folder / 'hub_51445.json').write_text(json.dumps({'pid': 800, 'csrfToken': HUB_TOKEN}))
        self.ports = {}
        self.fails(antigravity, 'unsupported', HUB_TOKEN)
        self.assertEqual(self.loop.calls, [])

    def test_a_reused_pid_gets_nothing(self):
        argv = (WIN_SERVER, '--app_data_dir', 'antigravity', '--csrf_token', TOKEN)
        self.procs = [(4242, argv)]
        self.ports = {4242: (43001,)}
        real = antigravity.servers
        def swap():
            found = real()
            self.procs = [(4242, (r'C:\other.exe',))]          # the pid now runs something else
            return found
        self.route({'GetUserStatus': (200, STATUS)})
        with patch.object(antigravity, 'servers', swap):
            self.fails(antigravity, 'not_running', TOKEN)
        self.assertEqual(self.loop.calls, [])

    def test_detect_looks_in_appdata(self):
        with patch.dict(os.environ, {'APPDATA': str(self.home / 'Roaming')}):
            self.assertFalse(antigravity.detect())
            (self.home / 'Roaming/Antigravity').mkdir(parents=True)
            self.assertTrue(antigravity.detect())


# macOS ------------------------------------------------------------------------------------------------------

MAC_SERVER = '/Applications/Antigravity.app/Contents/Resources/app/extensions/antigravity/bin/language_server_macos_arm'
ENV_TOKEN = 'SECRET-env-1a2b3c4d'


def procargs(argv, env=(), exe=None, pad=3):
    """A KERN_PROCARGS2 block as macOS lays it out."""
    exe = (exe or argv[0]).encode()
    body = struct.pack('<i', len(argv)) + exe + b'\0' * (1 + pad)
    body += b''.join(item.encode() + b'\0' for item in argv)
    body += b''.join(item.encode() + b'\0' for item in env)
    return body + b'\0' + b'ptr_munge=xyz\0'


class MacBlockTests(unittest.TestCase):
    """The parsers of _macproc, against blocks and records built the way the kernel lays them out."""

    def test_argv_and_only_the_token_variable_are_taken(self):
        argv = (MAC_SERVER, '--app_data_dir', 'antigravity', '--workspace', 'a b')
        raw = procargs(argv, ('HOME=/Users/u', 'ANTIGRAVITY_SERVER_CSRF_TOKEN=' + ENV_TOKEN, 'OTHER_TOKEN=nope'))
        self.assertEqual(_macproc.parse_procargs(raw), (argv, None))
        self.assertEqual(_macproc.parse_procargs(raw, want_token=True), (argv, ENV_TOKEN))

    def test_a_block_without_environment_has_no_token(self):
        argv = (MAC_SERVER, '--app_data_dir', 'antigravity')
        raw = struct.pack('<i', len(argv)) + MAC_SERVER.encode() + b'\0\0' + b''.join(a.encode() + b'\0' for a in argv)
        self.assertEqual(_macproc.parse_procargs(raw, want_token=True), (argv, None))

    def test_the_variable_after_the_environment_ends_is_ignored(self):
        argv = (MAC_SERVER,)
        raw = procargs(argv, ('HOME=/Users/u',)) + b'ANTIGRAVITY_SERVER_CSRF_TOKEN=' + ENV_TOKEN.encode() + b'\0'
        self.assertEqual(_macproc.parse_procargs(raw, want_token=True), (argv, None))

    def test_malformed_blocks_give_nothing(self):
        for raw in (b'', b'\x01\x00', struct.pack('<i', 5) + b'/x\0a\0', struct.pack('<i', -1) + b'/x\0',
                    struct.pack('<i', 1) + b'/x\0\xff\xfe\0'):
            self.assertEqual(_macproc.parse_procargs(raw, want_token=True), (None, None), raw)

    @staticmethod
    def record(kind=2, state=1, port=43123, v6=False, address='127.0.0.1'):
        raw = bytearray(1024)
        struct.pack_into('<i', raw, _macproc._SOI_KIND, kind)
        struct.pack_into('<i', raw, _macproc._TCP_STATE, state)
        struct.pack_into('<I', raw, _macproc._LPORT, socket.htons(port))
        raw[_macproc._VFLAG] = 0x2 if v6 else 0x1
        if v6:
            raw[_macproc._LADDR:_macproc._LADDR + 16] = socket.inet_pton(socket.AF_INET6, address)
        else:
            raw[_macproc._LADDR + 12:_macproc._LADDR + 16] = socket.inet_aton(address)
        return bytes(raw)

    def test_listening_tcp_records(self):
        self.assertEqual(_macproc.parse_socket(self.record()), ('127.0.0.1', 43123))
        self.assertEqual(_macproc.parse_socket(self.record(v6=True, address='::')), ('::', 43123))
        self.assertIsNone(_macproc.parse_socket(self.record(state=4)))           # established
        self.assertIsNone(_macproc.parse_socket(self.record(kind=3)))            # a unix socket
        self.assertIsNone(_macproc.parse_socket(self.record()[:100]))


class MacTests(CodeiumCase):
    """The macOS branch with _macproc's answers standing in for libproc and sysctl (the real calls run
    only on macOS, in .github/workflows/antigravity-mac.yml)."""

    def setUp(self):
        super().setUp()
        self.procs, self.ports, self.env = [], {}, {}
        fake = types.SimpleNamespace(
            processes=lambda: list(self.procs),
            owned=lambda pid: any(p == pid for p, _ in self.procs),
            argv_of=lambda pid: next((a for p, a in self.procs if p == pid), None),
            listening_ports=lambda pid: tuple(self.ports.get(pid, ())),
            env_token=lambda pid, argv: self.env.get(pid))
        for target, name, value in ((_codeium, 'MAC', True), (_codeium, '_macproc', fake),
                                    (antigravity, 'sys', types.SimpleNamespace(platform='darwin'))):
            patcher = patch.object(target, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(_codeium, 'PROC', str(self.root / 'no-proc'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_app_server_gets_its_token_from_the_environment(self):
        self.procs = [(5150, (MAC_SERVER, '--app_data_dir', 'antigravity', '--extension_server_port', '43002'))]
        self.ports = {5150: (43002,)}
        self.env = {5150: ENV_TOKEN}
        self.route({'GetUserStatus': (200, STATUS), 'RetrieveUserQuotaSummary': (200, SUMMARY)})
        self.report(antigravity, ENV_TOKEN)
        self.assertEqual({call['headers']['X-Codeium-Csrf-Token'] for call in self.loop.calls}, {ENV_TOKEN})

    def test_the_argv_token_comes_first(self):
        self.procs = [(5150, (MAC_SERVER, '--app_data_dir', 'antigravity', '--csrf_token', TOKEN))]
        self.ports = {5150: (43002,)}
        self.env = {5150: ENV_TOKEN}
        self.route({'GetUserStatus': (200, STATUS), 'RetrieveUserQuotaSummary': (200, SUMMARY)})
        self.report(antigravity, TOKEN)
        self.assertEqual({call['headers']['X-Codeium-Csrf-Token'] for call in self.loop.calls}, {TOKEN})

    def test_ide_and_agy_servers_never_use_the_environment(self):
        for argv in ((MAC_SERVER, '--app_data_dir', 'antigravity-ide'),
                     ('/Applications/Antigravity.app/Contents/Resources/bin/agy', '--hub', '--app_data_dir=antigravity')):
            self.procs = [(5150, argv)]
            self.ports = {5150: (43002,)}
            self.env = {5150: ENV_TOKEN}
            self.fails(antigravity, 'unsupported', ENV_TOKEN)
        self.assertEqual(self.loop.calls, [])

    def test_a_malformed_environment_token_is_refused(self):
        self.procs = [(5150, (MAC_SERVER, '--app_data_dir', 'antigravity'))]
        self.ports = {5150: (43002,)}
        self.env = {5150: 'short'}
        self.fails(antigravity, 'unsupported', ENV_TOKEN)
        self.assertEqual(self.loop.calls, [])

    def test_detect_looks_in_application_support(self):
        with patch.object(antigravity.os.path, 'expanduser', lambda p: p.replace('~', str(self.home))):
            self.assertFalse(antigravity.detect())
            (self.home / 'Library/Application Support/Antigravity').mkdir(parents=True)
            self.assertTrue(antigravity.detect())
