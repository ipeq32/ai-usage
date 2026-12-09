"""Local-login quota readers in ai_usage.quota, against fake credential files and SQLite databases.

Every test runs in a temporary HOME with the XDG and tool-specific variables pointed into it or removed,
so nothing here can read the real home. request_json is patched in every module with a fake that enforces
the host pin, checks the provider object and fails on any request a test did not expect.
"""

import base64
import dataclasses
import hashlib
import html
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from ai_usage.limits import LimitError
from ai_usage.quota import MONTH, providers
from ai_usage.quota import codebuff_cli, copilot, cursor, gemini_cli, grok, jetbrains, kimi_cli, kiro

MODULES = (cursor, copilot, jetbrains, kiro, grok, kimi_cli, codebuff_cli, gemini_cli)
HOSTS = {'cursor': ('cursor.com',), 'copilot': ('api.github.com',), 'jetbrains': (),
         'kiro': ('codewhisperer.us-east-1.amazonaws.com', 'q.eu-central-1.amazonaws.com'),
         'grok': ('cli-chat-proxy.grok.com',), 'kimi_cli': ('api.kimi.com',),
         'codebuff_cli': ('www.codebuff.com',), 'gemini_cli': ('cloudcode-pa.googleapis.com',)}
OVERRIDES = ('KIRO_DATA_DIR', 'GROK_HOME', 'KIMI_CODE_HOME', 'GEMINI_CLI_HOME', 'FREEBUFF_CONFIG_DIR',
             'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME')
NOW = time.time()
EMAIL = 'ada@example.invalid'


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat().replace('+00:00', 'Z')


def jwt(claims, signature):
    def part(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b'=').decode()
    return f"{part({'alg': 'RS256', 'typ': 'JWT'})}.{part(claims)}.{signature}"


def write(path, content, mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    if mode is not None:
        path.chmod(mode)
    return path


def write_json(path, data):
    return write(path, json.dumps(data))


def sqlite_db(path, ddl, rows, wal=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ('', '-wal', '-shm'):
        Path(str(path) + suffix).unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as db:
        if wal:
            db.execute('PRAGMA journal_mode=WAL')
        for statement in ddl:
            db.execute(statement)
        for table, key, value in rows:
            db.execute(f'INSERT INTO {table} (key, value) VALUES (?, ?)', (key, value))
        db.commit()
    return path


class Fake:
    """Stands in for request_json in one module: host pin, provider check, a record of every call."""

    def __init__(self, module, routes):
        self.module, self.routes, self.calls = module, routes, []

    def __call__(self, provider, method, url, headers=None, body=None, **kwargs):
        assert provider is self.module.PROVIDER, provider
        parts = urlsplit(url)
        assert parts.scheme == 'https' and parts.hostname in provider.hosts, url
        assert parts.hostname in HOSTS[provider.id], url
        assert method in ('GET', 'POST'), method
        self.calls.append({'method': method, 'url': url, 'headers': dict(headers or {}), 'body': body})
        if url not in self.routes:
            raise AssertionError('unexpected request ' + url)
        answer = self.routes[url]
        if isinstance(answer, Exception):
            raise answer
        return json.loads(json.dumps(answer))


def error_text(error):
    """Everything an error carries, down its __cause__/__context__ chain (JSONDecodeError.doc included)."""
    parts, seen = [], set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        parts += [str(error), repr(error), repr(error.args), repr(getattr(error, 'detail', '')), repr(vars(error))]
        error = error.__cause__ or error.__context__
    return '\n'.join(parts)


class LocalCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        env = patch.dict(os.environ, {'HOME': str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        for key in OVERRIDES:
            os.environ.pop(key, None)
        self.assertEqual(os.path.expanduser('~'), str(self.home))
        self.assertEqual(Path.home(), self.home)
        self.fakes = {}
        for module in MODULES:
            if hasattr(module, 'request_json'):
                self.route(module, {})

    def route(self, module, routes):
        fake = Fake(module, routes)
        patcher = patch.object(module, 'request_json', fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.fakes[module.PROVIDER.id] = fake
        return fake

    def state(self):
        """Every path under the temp home with a hash of each readable file."""
        found = {}
        for path in sorted(self.home.rglob('*')):
            key = str(path.relative_to(self.home))
            try:
                found[key] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else 'dir'
            except OSError:
                found[key] = 'unreadable'
        return found

    def assertClean(self, report, *secrets):
        text = json.dumps(dataclasses.asdict(report), default=str)
        for secret in secrets:
            self.assertNotIn(secret, text)

    def assertFails(self, module, code, *secrets):
        before = self.state()
        with self.assertRaises(LimitError) as caught:
            module.read({})
        self.assertEqual(caught.exception.code, code, error_text(caught.exception))
        text = error_text(caught.exception)
        for secret in secrets:
            self.assertNotIn(secret, text)
        self.assertEqual(self.state(), before)
        return caught.exception

    def read(self, module, *secrets):
        before = self.state()
        report = module.read({})
        self.assertEqual(self.state(), before)        # nothing written, created or moved
        self.assertClean(report, *secrets)
        self.assertEqual(len(report.accounts), 1)
        return report.accounts[0]

    def windows(self, row):
        return {item.label: item for item in row.windows}


# shared contract --------------------------------------------------------------------------------------------


def credential_paths(home):
    """Where each reader expects its credential, for the default (unset) environment."""
    return {
        'cursor': home / '.config/Cursor/User/globalStorage/state.vscdb',
        'copilot': home / '.config/github-copilot/hosts.json',
        'jetbrains': home / '.config/JetBrains/IntelliJIdea2025.3/options/AIAssistantQuotaManager2.xml',
        'kiro': home / '.local/share/kiro-cli/data.sqlite3',
        'grok': home / '.grok/auth.json',
        'kimi_cli': home / '.kimi-code/credentials/kimi-code.json',
        'codebuff_cli': home / '.config/manicode/credentials.json',
        'gemini_cli': home / '.gemini/oauth_creds.json',
    }


class ContractTests(LocalCase):
    def test_every_local_reader_is_discovered_with_exact_hosts(self):
        found = providers()
        for module in MODULES:
            provider = module.PROVIDER
            self.assertIs(found[provider.id], provider)
            self.assertEqual(provider.kind, 'local')
            self.assertEqual(provider.hosts, HOSTS[provider.id])
            self.assertFalse(provider.verified)
            self.assertTrue(provider.key_hint and provider.notes and callable(provider.detect))
        self.assertFalse(hasattr(jetbrains, 'request_json'))
        self.assertIn('June 2026', gemini_cli.PROVIDER.notes)

    def test_detect_is_false_in_an_empty_home(self):
        for module in MODULES:
            self.assertFalse(module.PROVIDER.detect(), module.PROVIDER.id)

    def test_detect_only_checks_existence_and_never_opens(self):
        for provider_id, path in credential_paths(self.home).items():
            write(path, 'SECRET-unreadable', mode=0)
        def refuse(*args, **kwargs):
            raise AssertionError('detect() opened a file')
        with patch('builtins.open', refuse), patch('io.open', refuse), patch('os.open', refuse), \
                patch('sqlite3.connect', refuse):
            for module in MODULES:
                self.assertTrue(module.PROVIDER.detect(), module.PROVIDER.id)

    def test_missing_login_is_no_login_without_requests(self):
        for module in MODULES:
            self.assertFails(module, 'no_login')
        self.assertTrue(all(not fake.calls for fake in self.fakes.values()))

    def test_unparseable_credentials_are_bad_credentials_and_never_leak(self):
        secret = 'SECRET-garbage-4d1f'
        for provider_id, path in credential_paths(self.home).items():
            write(path, '{"access_token": "%s", "key": ' % secret)
        for module in MODULES:
            self.assertFails(module, 'bad_credentials', secret)
        self.assertTrue(all(not fake.calls for fake in self.fakes.values()))

    def test_xdg_overrides_follow_each_owner(self):
        os.environ['XDG_CONFIG_HOME'] = str(self.home / 'xdg-config')
        os.environ['XDG_DATA_HOME'] = str(self.home / 'xdg-data')
        write(self.home / 'xdg-config/cursor/auth.json', '{}')
        write(self.home / 'xdg-config/github-copilot/apps.json', '{}')
        write(self.home / 'xdg-data/kiro-cli/data.sqlite3', '')
        write(self.home / 'xdg-config/manicode/credentials.json', '{}')     # Codebuff ignores XDG
        self.assertTrue(cursor.detect() and copilot.detect() and kiro.detect())
        self.assertFalse(codebuff_cli.detect())
        os.environ['KIMI_CODE_HOME'] = str(self.home / 'kimi-home')
        os.environ['GEMINI_CLI_HOME'] = str(self.home / 'gemini-home')
        os.environ['GROK_HOME'] = str(self.home / 'grok-home')
        write(self.home / 'kimi-home/credentials/kimi-code.json', '{}')
        write(self.home / 'gemini-home/.gemini/oauth_creds.json', '{}')
        write(self.home / 'grok-home/auth.json', '{}')
        self.assertTrue(kimi_cli.detect() and gemini_cli.detect() and grok.detect())


# Cursor -----------------------------------------------------------------------------------------------------

CURSOR_SIG = 'SECRET-cursor-sig-91ab'
CURSOR_TOKEN = jwt({'sub': 'auth0|user_01ABC', 'exp': int(NOW + 3600), 'email': EMAIL}, CURSOR_SIG)
CURSOR_DDL = ['CREATE TABLE ItemTable (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB)']
OWNER = '''
import sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute("INSERT INTO ItemTable VALUES ('later', 'x')")
db.commit()
print('ready', flush=True)
sys.stdin.readline()
db.close()
'''
SUMMARY = {'billingCycleEnd': iso(NOW + 10 * 86400), 'membershipType': 'pro', 'limitType': 'user',
           'individualUsage': {'plan': {'used': 900, 'limit': 2000, 'totalPercentUsed': 42.5,
                                        'autoPercentUsed': 10, 'apiPercentUsed': 75},
                               'onDemand': {'used': 500, 'limit': 2000}}}


class CursorTests(LocalCase):
    def db(self, token, wal=True):
        rows = [('ItemTable', 'cursorAuth/accessToken', token), ('ItemTable', 'other/key', 'x' * 100)]
        return sqlite_db(credential_paths(self.home)['cursor'], CURSOR_DDL, rows, wal=wal)

    def routes(self, **extra):
        return {'https://cursor.com/api/usage-summary': SUMMARY,
                'https://cursor.com/api/auth/me': {'email': EMAIL, 'sub': 'auth0|user_01ABC'}, **extra}

    def test_reads_the_idle_wal_database_without_touching_it(self):
        path = self.db(CURSOR_TOKEN)
        self.assertFalse(os.path.exists(str(path) + '-wal'))      # an idle WAL database
        fake = self.route(cursor, self.routes())
        row = self.read(cursor, CURSOR_TOKEN, CURSOR_SIG)
        self.assertEqual(fake.calls[0]['headers']['Cookie'],
                         f'WorkosCursorSessionToken=user_01ABC%3A%3A{CURSOR_TOKEN}')
        self.assertEqual(row.name, EMAIL)
        windows = self.windows(row)
        self.assertEqual(windows['Aylık'].remaining, 57.5)
        self.assertEqual(windows['Aylık'].minutes, MONTH)
        self.assertFalse(windows['Aylık'].general)
        self.assertEqual(windows['Aylık · API'].remaining, 25)
        self.assertEqual(windows['Aylık · Ek harcama'].remaining, 75)
        self.assertEqual(row.plan, 'Pro')

    def test_rollback_journal_database_and_utf16_blob(self):
        self.db(CURSOR_TOKEN.encode('utf-16-le'), wal=False)
        self.route(cursor, self.routes())
        self.assertEqual(self.read(cursor, CURSOR_TOKEN, CURSOR_SIG).name, EMAIL)

    def test_live_wal_database_is_read_while_the_owner_holds_it(self):
        # the owner is another process, as Cursor is: within one process SQLite shares one -shm mapping
        path = self.db(CURSOR_TOKEN)
        owner = subprocess.Popen([sys.executable, '-I', '-c', OWNER, str(path)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, text=True)
        self.addCleanup(owner.wait, 10)
        self.addCleanup(owner.stdin.close)
        self.addCleanup(owner.stdout.close)
        self.assertEqual(owner.stdout.readline().strip(), 'ready')
        self.assertTrue(os.path.exists(str(path) + '-wal') and os.path.exists(str(path) + '-shm'))
        self.route(cursor, self.routes())
        self.assertEqual(self.read(cursor, CURSOR_TOKEN, CURSOR_SIG).name, EMAIL)     # -shm bytes unchanged too

    def test_sidecars_left_by_a_killed_owner_are_read_not_rewritten(self):
        path = self.db(CURSOR_TOKEN)
        owner = subprocess.Popen([sys.executable, '-I', '-c', OWNER, str(path)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, text=True)
        self.addCleanup(owner.stdin.close)
        self.addCleanup(owner.stdout.close)
        self.assertEqual(owner.stdout.readline().strip(), 'ready')
        owner.kill()
        owner.wait(10)
        self.assertTrue(os.path.exists(str(path) + '-wal') and os.path.exists(str(path) + '-shm'))
        self.route(cursor, self.routes())
        self.assertEqual(self.read(cursor, CURSOR_TOKEN, CURSOR_SIG).name, EMAIL)

    def test_an_empty_token_is_no_login(self):
        self.db('')
        self.assertFails(cursor, 'no_login')

    def test_token_lookup_uses_the_index(self):
        path = self.db(CURSOR_TOKEN)
        with closing(sqlite3.connect(f'{path.as_uri()}?mode=ro&immutable=1', uri=True)) as db:
            plan = ' '.join(str(row) for row in db.execute('EXPLAIN QUERY PLAN ' + cursor.TOKEN_SQL, ('k',)))
        self.assertIn('USING INDEX', plan)
        self.assertNotIn('SCAN', plan)

    def test_expired_token_is_refused_before_any_request(self):
        self.db(jwt({'sub': 'auth0|user_01ABC', 'exp': int(NOW + 30)}, CURSOR_SIG))
        self.assertFails(cursor, 'expired', CURSOR_SIG)
        self.assertEqual(self.fakes['cursor'].calls, [])

    def test_encrypted_token_is_unsupported_unless_cursor_agent_has_one(self):
        self.db('cursor-safe-storage:v1:SECRET-encrypted-blob')
        self.assertFails(cursor, 'unsupported', 'SECRET-encrypted-blob')
        self.assertEqual(self.fakes['cursor'].calls, [])
        agent = self.home / '.config/cursor/auth.json'
        write_json(agent, {'accessToken': CURSOR_TOKEN, 'refreshToken': 'SECRET-agent-refresh'})
        self.route(cursor, self.routes())
        self.assertEqual(self.read(cursor, CURSOR_TOKEN, CURSOR_SIG, 'SECRET-agent-refresh').name, EMAIL)

    def test_rejected_app_token_falls_back_to_cursor_agent(self):
        self.db(jwt({'sub': 'auth0|user_OLD', 'exp': int(NOW + 3600)}, 'SECRET-old-sig'))
        write_json(self.home / '.config/cursor/auth.json', {'accessToken': CURSOR_TOKEN})
        fake = self.route(cursor, self.routes())
        answers = iter([LimitError('bad_credentials', '401')])

        def first_rejected(provider, method, url, headers=None, body=None, **kwargs):
            if 'user_OLD' in headers['Cookie']:
                raise next(answers)
            return fake(provider, method, url, headers, body)
        with patch.object(cursor, 'request_json', first_rejected):
            self.assertEqual(self.read(cursor, CURSOR_TOKEN, CURSOR_SIG, 'SECRET-old-sig').name, EMAIL)

    def test_unified_plan_reads_the_additional_spend_budget(self):
        self.db(CURSOR_TOKEN)
        summary = dict(SUMMARY, membershipType='unified_pro')
        fake = self.route(cursor, self.routes(**{
            'https://cursor.com/api/usage-summary': summary,
            'https://cursor.com/api/dashboard/v2/usage-status?scope=user': {
                'availability': 'available', 'monthlyUsage': {'usedCents': 300, 'limitCents': 1200,
                                                              'periodStart': iso(NOW - 86400),
                                                              'resetsAt': iso(NOW + 86400)}}}))
        windows = self.windows(self.read(cursor, CURSOR_TOKEN, CURSOR_SIG))
        self.assertEqual(windows['Aylık · Ek harcama'].remaining, 75)
        self.assertEqual(windows['Aylık'].remaining, 57.5)
        self.assertEqual(len(fake.calls), 3)

    def test_unreadable_database_is_bad_credentials(self):
        write(credential_paths(self.home)['cursor'], b'SQLite format 3\x00' + b'SECRET-junk' * 20)
        self.assertFails(cursor, 'bad_credentials', 'SECRET-junk')


# GitHub Copilot ---------------------------------------------------------------------------------------------

COPILOT_TOKEN = 'gho_SECRET-copilot-5e2a'
GHE_TOKEN = 'ghe_SECRET-enterprise-77c0'
COPILOT_URL = 'https://api.github.com/copilot_internal/user'


class CopilotTests(LocalCase):
    def test_premium_window_from_the_github_entry_only(self):
        write_json(credential_paths(self.home)['copilot'], {
            'ghe.example.com': {'user': 'corp', 'oauth_token': GHE_TOKEN},
            'github.com': {'user': 'octo', 'oauth_token': COPILOT_TOKEN}})
        fake = self.route(copilot, {COPILOT_URL: {
            'copilot_plan': 'individual', 'quota_reset_date': '2027-01-01',
            'quota_snapshots': {'premium_interactions': {'entitlement': 300, 'remaining': 120,
                                                         'percent_remaining': 40.0, 'unlimited': False},
                                'chat': {'entitlement': 0, 'remaining': 0, 'unlimited': True}}}})
        row = self.read(copilot, COPILOT_TOKEN, GHE_TOKEN)
        headers = fake.calls[0]['headers']
        self.assertEqual(headers['Authorization'], 'token ' + COPILOT_TOKEN)
        self.assertEqual(headers['Editor-Version'], 'vscode/1.96.2')
        self.assertEqual(headers['X-Github-Api-Version'], '2025-04-01')
        self.assertEqual(list(self.windows(row)), ['Aylık · Premium'])
        premium = row.windows[0]
        self.assertEqual(premium.remaining, 40)
        self.assertEqual(premium.reset, int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp()))
        self.assertEqual((row.name, row.plan), ('octo', 'Individual'))

    def test_free_tier_counts_from_apps_json(self):
        write_json(self.home / '.config/github-copilot/apps.json',
                   {'github.com:Iv1.b507a08c87ecfe98': {'user': 'octo', 'oauth_token': COPILOT_TOKEN}})
        self.route(copilot, {COPILOT_URL: {'copilot_plan': 'free', 'monthly_quotas': {'chat': 50, 'completions': 2000},
                                           'limited_user_quotas': {'chat': 25, 'completions': 1500}}})
        windows = self.windows(self.read(copilot, COPILOT_TOKEN))
        self.assertEqual(windows['Aylık · Tamamlama'].remaining, 75)
        self.assertEqual(windows['Aylık · Sohbet'].remaining, 50)

    def test_an_enterprise_only_login_never_reaches_github_com(self):
        write_json(credential_paths(self.home)['copilot'], {'ghe.example.com': {'oauth_token': GHE_TOKEN}})
        self.assertFails(copilot, 'no_login', GHE_TOKEN)
        self.assertEqual(self.fakes['copilot'].calls, [])

    def test_a_token_with_control_characters_is_not_sent(self):
        write_json(credential_paths(self.home)['copilot'], {'github.com': {'oauth_token': 'SECRET-bad\ninjected'}})
        self.assertFails(copilot, 'bad_credentials', 'SECRET-bad')
        self.assertEqual(self.fakes['copilot'].calls, [])


# JetBrains --------------------------------------------------------------------------------------------------


def quota_xml(current, maximum, top_up=None, refill=None):
    info = {'type': 'Available', 'current': str(current), 'maximum': str(maximum), 'until': iso(NOW + 20 * 86400),
            'tariffQuota': {'current': str(current), 'maximum': str(maximum), 'available': str(maximum - current)}}
    if top_up:
        info['topUpQuota'] = {'current': '0', 'maximum': str(top_up[0]), 'available': str(top_up[1])}
    refill = refill or {'type': 'Known', 'next': iso(NOW + 15 * 86400),
                        'tariff': {'amount': str(maximum), 'duration': 'PT720H'}}
    return ('<application>\n  <component name="AIAssistantQuotaManager2">\n'
            f'    <option name="nextRefill" value="{html.escape(json.dumps(refill), quote=True)}" />\n'
            f'    <option name="quotaInfo" value="{html.escape(json.dumps(info), quote=True)}" />\n'
            '  </component>\n</application>\n')


def log_line(seconds, state, mark='QuotaManager2Impl - New quota state is: '):
    stamp = datetime.fromtimestamp(seconds)
    return f"{stamp:%Y-%m-%d %H:%M:%S},{stamp.microsecond // 1000:03d} [  4242]   INFO - #c.i.m.l.q.{mark}{state}\n"


class JetBrainsTests(LocalCase):
    def ide(self, folder, current, maximum, age, **kwargs):
        path = write(self.home / f'.config/JetBrains/{folder}/options/AIAssistantQuotaManager2.xml',
                     quota_xml(current, maximum, **kwargs))
        os.utime(path, (NOW - age, NOW - age))
        return path

    def test_newest_ide_quota_file_with_top_up_credits(self):
        self.ide('PyCharm2024.1', 900_000, 1_000_000, age=86400)
        self.ide('IntelliJIdea2025.3', 250_000, 1_000_000, age=3600, top_up=(500_000, 250_000))
        row = self.read(jetbrains)
        self.assertEqual(row.name, 'IntelliJ IDEA 2025.3')
        monthly = self.windows(row)['Aylık']
        self.assertEqual((monthly.remaining, monthly.minutes), (75, MONTH))
        self.assertEqual(monthly.reset, int(NOW + 15 * 86400))
        self.assertEqual(monthly.seen, int(NOW - 3600))
        self.assertEqual(row.extras['balances'], [{'label': 'Ek kredi', 'amount': 2.5, 'unit': 'credits'}])

    def test_a_newer_idea_log_line_wins(self):
        self.ide('IntelliJIdea2025.3', 250_000, 1_000_000, age=3600)
        state = ('Available(current=600000, maximum=1000000, until=2027-01-01T00:00:00Z, '
                 'tariffQuota=QuotaDetails(current=600000, maximum=1000000, available=400000))')
        refill = 'Known(next=2027-01-01T00:00:00Z, tariff=QuotaRefillInfoTariff(amount=1000000, duration=PT720H))'
        write(self.home / '.cache/JetBrains/IntelliJIdea2025.3/log/idea.log',
              log_line(NOW - 7200, state.replace('600000', '100000')) + log_line(NOW - 60, state)
              + log_line(NOW - 50, refill, 'QuotaManager2Impl - New quota refill state is: '))
        monthly = self.windows(self.read(jetbrains))['Aylık']
        self.assertEqual(monthly.remaining, 40)
        self.assertEqual(monthly.reset, int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp()))

    def test_only_the_log_tail_is_read(self):
        self.ide('IntelliJIdea2025.3', 250_000, 1_000_000, age=3600)
        state = ('Available(current=900000, maximum=1000000, until=2027-01-01T00:00:00Z, '
                 'tariffQuota=QuotaDetails(current=900000, maximum=1000000, available=100000))')
        filler = 'x' * 1023 + '\n'
        write(self.home / '.cache/JetBrains/IntelliJIdea2025.3/log/idea.log',
              log_line(NOW - 60, state) + filler * (jetbrains.LOG_TAIL // len(filler) + 16))
        self.assertEqual(self.windows(self.read(jetbrains))['Aylık'].remaining, 75)

    def test_broken_xml_is_bad_credentials(self):
        write(credential_paths(self.home)['jetbrains'], '<application><component name="AIAssistantQuotaManager2">')
        self.assertFails(jetbrains, 'bad_credentials')


# Kiro -------------------------------------------------------------------------------------------------------

KIRO_TOKEN = 'aoaAAAA-SECRET-kiro-31f8'
KIRO_REFRESH = 'aorAAAA-SECRET-kiro-refresh'
KIRO_DDL = ['CREATE TABLE auth_kv (key TEXT PRIMARY KEY, value TEXT)',
            'CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT)']
EU_ARN = 'arn:aws:codewhisperer:eu-central-1:123456789012:profile/EXAMPLE'
KIRO_USAGE = {'usageBreakdownList': [
    {'resourceType': 'AGENTIC_REQUEST', 'usageLimitWithPrecision': 1, 'currentUsageWithPrecision': 1},
    {'resourceType': 'CREDIT', 'usageLimitWithPrecision': 1000.0, 'currentUsageWithPrecision': 250.0,
     'currentOveragesWithPrecision': 0, 'nextDateReset': int(NOW + 5 * 86400),
     'bonuses': [{'displayName': 'Welcome', 'currentUsageWithPrecision': 10, 'usageLimitWithPrecision': 50}]}]}


class KiroTests(LocalCase):
    def db(self, token=None, key='kirocli:odic:token', arn=EU_ARN, **fields):
        stored = {'access_token': KIRO_TOKEN, 'refresh_token': KIRO_REFRESH, 'expires_at': iso(NOW + 3600),
                  **fields}
        rows = [('auth_kv', key, json.dumps(token or stored))]
        if arn:
            rows.append(('state', 'api.codewhisperer.profile', json.dumps({'arn': arn, 'profileName': 'x'})))
        return sqlite_db(credential_paths(self.home)['kiro'], KIRO_DDL, rows)

    def test_credit_window_from_the_profile_region(self):
        self.db()
        fake = self.route(kiro, {'https://q.eu-central-1.amazonaws.com/': KIRO_USAGE})
        row = self.read(kiro, KIRO_TOKEN, KIRO_REFRESH)
        call = fake.calls[0]
        self.assertEqual((call['method'], call['body']), ('POST', {'profileArn': EU_ARN}))
        self.assertEqual(call['headers']['X-Amz-Target'], 'AmazonCodeWhispererService.GetUsageLimits')
        self.assertEqual(call['headers']['Content-Type'], 'application/x-amz-json-1.0')
        self.assertEqual(call['headers']['Authorization'], 'Bearer ' + KIRO_TOKEN)
        monthly = self.windows(row)['Aylık']
        self.assertEqual((monthly.remaining, monthly.reset), (75, int(NOW + 5 * 86400)))
        self.assertEqual(row.extras['balances'], [{'label': 'Bonus · Welcome', 'amount': 40.0, 'unit': 'credits'}])

    def test_social_login_without_profile_goes_to_us_east_1(self):
        self.db(key='kirocli:social:token', arn=None)
        fake = self.route(kiro, {'https://codewhisperer.us-east-1.amazonaws.com/': KIRO_USAGE})
        self.read(kiro, KIRO_TOKEN, KIRO_REFRESH)
        self.assertEqual(fake.calls[0]['body'], {})

    def test_expired_token_is_refused_before_any_request(self):
        self.db(expires_at=iso(NOW - 10))
        self.assertFails(kiro, 'expired', KIRO_TOKEN, KIRO_REFRESH)
        self.db(token={'access_token': KIRO_TOKEN, 'expiresAt': int((NOW - 10) * 1000)})
        self.assertFails(kiro, 'expired', KIRO_TOKEN)
        self.assertEqual(self.fakes['kiro'].calls, [])

    def test_unknown_region_fails_closed(self):
        self.db(arn='arn:aws:codewhisperer:ap-south-1:123456789012:profile/EXAMPLE')
        self.assertFails(kiro, 'unsupported', KIRO_TOKEN)
        self.assertEqual(self.fakes['kiro'].calls, [])

    def test_a_database_without_the_tables_is_no_login(self):
        sqlite_db(credential_paths(self.home)['kiro'], ['CREATE TABLE other (key TEXT, value TEXT)'], [])
        self.assertFails(kiro, 'no_login')


# Grok -------------------------------------------------------------------------------------------------------

GROK_TOKEN = 'xai-SECRET-grok-0c3d'
GROK_REFRESH = 'SECRET-grok-refresh'
GROK_URL = 'https://cli-chat-proxy.grok.com/v1/billing?format=credits'


class GrokTests(LocalCase):
    def auth(self, expires):
        write_json(credential_paths(self.home)['grok'], {
            'https://accounts.x.ai/sign-in': {'key': 'SECRET-legacy-session', 'email': 'old@example.invalid'},
            'https://auth.x.ai::client-1': {'key': GROK_TOKEN, 'refresh_token': GROK_REFRESH, 'expires_at': expires,
                                            'email': EMAIL, 'auth_mode': 'oidc'}})

    def test_monthly_credit_window_from_the_oidc_entry(self):
        self.auth(iso(NOW + 86400))
        fake = self.route(grok, {GROK_URL: {'config': {
            'creditUsagePercent': 30, 'subscriptionTier': 'SUPERGROK_HEAVY', 'prepaidBalance': {'val': '1250'},
            'currentPeriod': {'start': iso(NOW - 10 * 86400), 'end': iso(NOW + 20 * 86400)}}}})
        row = self.read(grok, GROK_TOKEN, GROK_REFRESH, 'SECRET-legacy-session')
        headers = fake.calls[0]['headers']
        self.assertEqual((headers['Authorization'], headers['x-xai-token-auth']), ('Bearer ' + GROK_TOKEN, 'xai-grok-cli'))
        monthly = self.windows(row)['Aylık']
        self.assertEqual((monthly.remaining, monthly.minutes), (70, MONTH))
        self.assertEqual((row.name, row.plan), (EMAIL, 'SuperGrok Heavy'))
        self.assertEqual(row.extras['balances'], [{'label': 'Ön ödemeli', 'amount': 12.5, 'unit': 'USD'}])

    def test_expired_token_is_refused_and_never_refreshed(self):
        self.auth(iso(NOW - 60))
        self.assertFails(grok, 'expired', GROK_TOKEN, GROK_REFRESH)
        self.assertEqual(self.fakes['grok'].calls, [])


# Kimi Code CLI ----------------------------------------------------------------------------------------------

KIMI_TOKEN = 'SECRET-kimi-access-8e1b'
KIMI_REFRESH = 'SECRET-kimi-refresh'
KIMI_URL = 'https://api.kimi.com/coding/v1/usages'


class KimiCliTests(LocalCase):
    def credentials(self, expires_at, home=None):
        base = Path(home) if home else self.home / '.kimi-code'
        write_json(base / 'credentials/kimi-code.json', {
            'access_token': KIMI_TOKEN, 'refresh_token': KIMI_REFRESH, 'expires_at': expires_at,
            'scope': 'kimi-code', 'token_type': 'Bearer', 'expires_in': 900})

    def test_five_hour_weekly_and_monthly_windows(self):
        self.credentials(NOW + 900)
        fake = self.route(kimi_cli, {KIMI_URL: {
            'usages': {'limit_5h': {'used_ratio': 0.25, 'reset_time': iso(NOW + 3600)},
                       'limit_7d': {'used_ratio': 0.5, 'reset_time': iso(NOW + 3 * 86400)},
                       'limit_month_total': {'used_ratio': 0.1, 'reset_time': iso(NOW + 9 * 86400)}},
            'user': {'membership': {'level': 'LEVEL_BASIC'}}}})
        row = self.read(kimi_cli, KIMI_TOKEN, KIMI_REFRESH)
        self.assertEqual(fake.calls[0]['headers'], {'Authorization': 'Bearer ' + KIMI_TOKEN})
        windows = self.windows(row)
        self.assertEqual((windows['5 saat'].remaining, windows['5 saat'].kind), (75, 'session'))
        self.assertEqual((windows['Haftalık'].remaining, windows['Haftalık'].kind), (50, 'weekly'))
        self.assertEqual(windows['Aylık'].remaining, 90)
        self.assertEqual(row.plan, 'Moderato')
        self.assertFalse((self.home / '.kimi-code/device_id').exists())

    def test_legacy_counters_and_kimi_code_home(self):
        os.environ['KIMI_CODE_HOME'] = str(self.home / 'kimi-home')
        self.credentials(NOW + 900, home=self.home / 'kimi-home')
        self.route(kimi_cli, {KIMI_URL: {
            'usage': {'limit': '100', 'remaining': '40', 'resetTime': iso(NOW + 86400)},
            'limits': [{'window': {'duration': 300, 'timeUnit': 'TIME_UNIT_MINUTE'},
                        'detail': {'limit': '20', 'used': '5', 'resetTime': iso(NOW + 600)}}]}})
        windows = self.windows(self.read(kimi_cli, KIMI_TOKEN))
        self.assertEqual(windows['Haftalık'].remaining, 40)
        self.assertEqual(windows['5 saat'].remaining, 75)

    def test_expired_or_undated_token_is_refused_before_any_request(self):
        for expires_at in (NOW - 1, NOW + 30, 0, None):
            self.credentials(expires_at)
            self.assertFails(kimi_cli, 'expired', KIMI_TOKEN, KIMI_REFRESH)
        self.assertEqual(self.fakes['kimi_cli'].calls, [])


# Codebuff CLI -----------------------------------------------------------------------------------------------

CODEBUFF_TOKEN = 'SECRET-codebuff-auth-4a2c'
CODEBUFF = 'https://www.codebuff.com'


class CodebuffCliTests(LocalCase):
    def test_credits_and_weekly_limit(self):
        write_json(credential_paths(self.home)['codebuff_cli'], {'default': {
            'id': 'u1', 'name': 'Ada', 'email': EMAIL, 'authToken': CODEBUFF_TOKEN, 'fingerprintId': 'fp-SECRET-device'}})
        fake = self.route(codebuff_cli, {
            CODEBUFF + '/api/v1/usage': {'usage': 250, 'quota': 1000, 'remainingBalance': 750,
                                         'next_quota_reset': iso(NOW + 9 * 86400)},
            CODEBUFF + '/api/user/subscription': {'subscription': {'displayName': 'Pro', 'status': 'active'},
                                                  'rateLimit': {'weeklyUsed': 20, 'weeklyLimit': 100,
                                                                'weeklyResetsAt': iso(NOW + 2 * 86400)}}})
        row = self.read(codebuff_cli, CODEBUFF_TOKEN, 'fp-SECRET-device')
        self.assertEqual(fake.calls[0]['method'], 'POST')
        self.assertEqual(fake.calls[0]['body'], {'fingerprintId': codebuff_cli.FINGERPRINT})
        windows = self.windows(row)
        self.assertEqual(windows['Kredi kotası'].remaining, 75)
        self.assertEqual((windows['Haftalık'].remaining, windows['Haftalık'].general), (80, True))
        self.assertEqual((row.name, row.plan), (EMAIL, 'Pro'))
        self.assertEqual(row.extras['balances'], [{'label': 'Kalan kredi', 'amount': 750.0, 'unit': 'credits'}])

    def test_a_keychain_login_is_unsupported(self):
        write_json(credential_paths(self.home)['codebuff_cli'], {'default': {'email': EMAIL, 'tokenStore': 'keychain'}})
        self.assertFails(codebuff_cli, 'unsupported')
        self.assertEqual(self.fakes['codebuff_cli'].calls, [])


# Gemini CLI -------------------------------------------------------------------------------------------------

GEMINI_TOKEN = 'ya29.SECRET-gemini-access'
GEMINI_REFRESH = '1//SECRET-gemini-refresh'
GEMINI_ID_SIG = 'SECRET-gemini-id-sig'
GEMINI = 'https://cloudcode-pa.googleapis.com/v1internal'


class GeminiCliTests(LocalCase):
    def credentials(self, expiry_ms, domain='corp.example'):
        claims = {'email': 'w@corp.example', **({'hd': domain} if domain else {})}
        write_json(credential_paths(self.home)['gemini_cli'], {
            'access_token': GEMINI_TOKEN, 'refresh_token': GEMINI_REFRESH, 'expiry_date': expiry_ms,
            'token_type': 'Bearer', 'id_token': jwt(claims, GEMINI_ID_SIG)})

    def test_lowest_daily_fraction_per_model(self):
        self.credentials(int((NOW + 3000) * 1000))
        fake = self.route(gemini_cli, {
            GEMINI + ':loadCodeAssist': {'currentTier': {'id': 'standard-tier'}, 'cloudaicompanionProject': 'proj-1',
                                         'paidTier': {'name': 'Gemini Code Assist Standard'}},
            GEMINI + ':retrieveUserQuota': {'buckets': [
                {'modelId': 'gemini-2.5-pro', 'remainingFraction': 0.8, 'resetTime': iso(NOW + 3600),
                 'tokenType': 'REQUESTS'},
                {'modelId': 'gemini-2.5-pro', 'remainingFraction': 0.6, 'resetTime': iso(NOW + 3600)},
                {'modelId': 'gemini-2.5-flash', 'remainingFraction': 1.0}]}})
        row = self.read(gemini_cli, GEMINI_TOKEN, GEMINI_REFRESH, GEMINI_ID_SIG)
        self.assertEqual(fake.calls[0]['body'], gemini_cli.LOAD_BODY)
        self.assertEqual(fake.calls[1]['body'], {'project': 'proj-1'})
        windows = self.windows(row)
        self.assertEqual(windows['Günlük · gemini-2.5-pro'].remaining, 60)
        self.assertEqual(windows['Günlük · gemini-2.5-flash'].remaining, 100)
        self.assertEqual((row.name, row.plan), ('w@corp.example', 'Gemini Code Assist Standard'))

    def test_api_key_setups_are_skipped(self):
        self.credentials(int((NOW + 3000) * 1000))
        write_json(self.home / '.gemini/settings.json', {'security': {'auth': {'selectedType': 'gemini-api-key'}}})
        self.assertFails(gemini_cli, 'unsupported', GEMINI_TOKEN)
        self.assertEqual(self.fakes['gemini_cli'].calls, [])

    def test_expired_token_is_refused_before_any_request(self):
        self.credentials(int((NOW - 5) * 1000))
        self.assertFails(gemini_cli, 'expired', GEMINI_TOKEN, GEMINI_REFRESH)
        self.assertEqual(self.fakes['gemini_cli'].calls, [])

    def test_consumer_shutdown_is_unsupported(self):
        self.credentials(int((NOW + 3000) * 1000), domain=None)
        fake = self.route(gemini_cli, {GEMINI + ':loadCodeAssist': {
            'ineligibleTiers': [{'tierId': 'free-tier', 'reasonCode': 'UNSUPPORTED_CLIENT'}]}})
        self.assertFails(gemini_cli, 'unsupported', GEMINI_TOKEN)
        self.assertEqual([call['url'] for call in fake.calls], [GEMINI + ':loadCodeAssist'])


if __name__ == '__main__':
    unittest.main()
