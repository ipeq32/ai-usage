import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .model import Account, Report, Window, day_row, digest, identity, number, timestamp
from .storage import read_json


class SourceError(Exception):
    """A source could not be read; ``status`` is the HTTP status when there was one."""

    def __init__(self, *args, status=None):
        super().__init__(*args)
        self.status = status


def profile_dir(provider):
    var = 'CODEX_HOME' if provider == 'codex' else 'CLAUDE_CONFIG_DIR'
    return Path(os.environ.get(var) or Path.home() / f'.{provider}').expanduser().resolve()


def cli_path():
    home = Path.home()
    data = Path(os.environ.get('XDG_DATA_HOME') or home / '.local/share')
    fnm = Path(os.environ.get('FNM_DIR') or data / 'fnm')
    directories = [part for part in os.get_exec_path() if os.path.isabs(part)]
    candidates = [home / '.local/bin', home / '.opencode/bin', fnm / 'aliases/default/bin', home / '.fnm/aliases/default/bin',
                  home / 'Library/Application Support/fnm/aliases/default/bin', home / '.volta/bin',
                  home / '.bun/bin', home / '.npm-global/bin', Path('/opt/homebrew/bin'), Path('/usr/local/bin')]
    if os.name == 'nt' and os.environ.get('APPDATA'):
        candidates.append(Path(os.environ['APPDATA']) / 'npm')
    directories.extend(str(path) for path in candidates if path.is_dir())
    return os.pathsep.join(dict.fromkeys(directories))


def find_cli(command):
    return shutil.which(command, path=cli_path())


def cli_env(binary, **profiles):
    env = dict(os.environ, **{key: str(value) for key, value in profiles.items()})
    directory = os.path.dirname(binary)
    env['PATH'] = os.pathsep.join(filter(None, (directory, cli_path())))
    env.pop('AI_USAGE_OMNI_TOKEN', None)
    return env


def used_window(label, minutes, used, reset):
    if number(used) is None or used > 100:
        return []
    return [Window(label, minutes, 100 - used, timestamp(reset))]


def codex_windows(payload):
    limits = (payload.get('rateLimitsByLimitId') or {}).get('codex') or payload.get('rateLimits') or {}
    result = []
    for key in ('primary', 'secondary'):
        data = limits.get(key) or {}
        minutes = data.get('windowDurationMins')
        label = {300: '5 saat', 10080: '7 gün'}.get(minutes, f'{minutes} dk' if minutes else 'Süre bilinmiyor')
        result.extend(used_window(label, minutes, data.get('usedPercent'), data.get('resetsAt')))
    return result


def claude_windows(data):
    result = []
    for key, label, minutes in [('five_hour', '5 saat', 300), ('seven_day', '7 gün', 10080)]:
        item = data.get(key) or {}
        result.extend(used_window(label, minutes, item.get('used_percentage'), item.get('resets_at')))
    return result


class Rpc:
    def __init__(self, command, env, cwd):
        self.proc = subprocess.Popen(command, env=env, cwd=cwd, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.lines = queue.Queue()
        self.seq = 0
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for line in self.proc.stdout:
                self.lines.put(line)
        finally:
            self.lines.put(None)

    def send(self, message):
        self.proc.stdin.write(json.dumps(message).encode() + b'\n')
        self.proc.stdin.flush()

    def call(self, method, params=None):
        self.seq += 1
        self.send({'id': self.seq, 'method': method, 'params': params})
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                line = self.lines.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                break
            if line is None:
                raise SourceError('Codex bağlantısı kapandı.')
            result = json.loads(line)
            if result.get('id') == self.seq:
                if 'error' in result:
                    raise SourceError('Codex bu veriyi sunmadı.')
                return result.get('result') or {}
        raise SourceError('Codex yanıt vermedi.')

    def close(self):
        self.proc.kill()
        self.proc.wait()
        self.reader.join(timeout=1)
        self.proc.stdout.close()
        self.proc.stdin.close()


def saved_sessions(profile, response, active, space_id):
    others = []
    for session in response.get('sessions') or []:
        active_session = session.get('isActive') or session.get('sessionId') == response.get('activeSessionId')
        email = session.get('email') or ''
        selected = session.get('selectedWorkspaceAccountId') or (space_id if active_session else None)
        workspaces = session.get('workspaces') or [{'accountId': selected}]
        for space in workspaces:
            workspace_id = space.get('accountId')
            marker = identity('codex', email, workspace_id)
            title = space.get('name') or {'personal': 'Kişisel', 'workspace': 'Çalışma alanı'}.get(space.get('kind'), '')
            if active_session and (workspace_id == selected or (not selected and len(workspaces) == 1)):
                active.identity = active.identity or marker
                if title and title not in active.workspace:
                    active.workspace = ' · '.join(filter(None, (title, active.workspace)))
                continue
            key = digest('codex-saved', str(profile), session.get('sessionId'), workspace_id)
            others.append(Account(key, 'Codex', email or session.get('displayName') or 'Kayıtlı oturum',
                                  title or (workspace_id or '')[:12], f'Yerel · {profile.name}', None,
                                  identity=marker, note='Kayıtlı · etkin değil; bu profilde canlı kota yok.'))
    return others


def read_codex(profile, executable=None, history=True):
    binary = executable or find_cli('codex')
    if not binary:
        raise SourceError('Codex CLI bulunamadı.')
    with tempfile.TemporaryDirectory() as cwd:
        rpc = Rpc([binary, 'app-server'], cli_env(binary, CODEX_HOME=profile), cwd)
        try:
            rpc.call('initialize', {'clientInfo': {'name': 'ai_usage', 'title': 'AI Usage', 'version': '0.3.0'},
                                    'capabilities': {'experimentalApi': True}})
            rpc.send({'method': 'initialized'})
            response = rpc.call('account/read', {'refreshToken': False})
            info = response.get('account') or {}
            if not info:
                return Report(notes=[f'Codex ({profile.name}): açık oturum bulunamadı.'])
            email = info.get('email') or ''
            plan = info.get('planType') or info.get('type') or ''
            workspace = info.get('workspaceName') or ''
            space_id = (response.get('workspaceRouting') or {}).get('chatgptAccountId') or info.get('workspaceId')
            marker = identity('codex', email, space_id)
            account = Account(digest('codex', str(profile), email, space_id or workspace, plan), 'Codex',
                              email or profile.name, ' · '.join(filter(None, (workspace, plan))),
                              f'Yerel · {profile.name}', None, identity=marker)
            report = Report([account])
            if info.get('type') != 'chatgpt':
                account.note = 'ChatGPT abonelik oturumu değil.'
                return report
            try:
                sessions = rpc.call('accountSession/list', {'refreshWorkspaceMetadata': False})
                report.accounts.extend(saved_sessions(profile, sessions, account, space_id))
            except SourceError:
                pass
            try:
                account.windows = codex_windows(rpc.call('account/rateLimits/read', {'excludeResetCreditDetails': True}))
                account.seen = int(time.time())
            except SourceError as error:
                account.note = str(error)
            if not history:
                return report
            try:
                usage = rpc.call('account/usage/read')
                for row in usage.get('dailyUsageBuckets') or []:
                    report.days.extend(day_row(account.key, 'tokens', row.get('startDate'), row.get('tokens')))
            except SourceError:
                pass
            return report
        finally:
            rpc.close()


def claude_info(profile):
    binary = find_cli('claude')
    if not binary:
        raise SourceError('Claude Code CLI bulunamadı.')
    with tempfile.TemporaryDirectory() as cwd:
        proc = subprocess.run([binary, 'auth', 'status', '--json'], cwd=cwd,
                              env=cli_env(binary, CLAUDE_CONFIG_DIR=profile), capture_output=True,
                              timeout=12, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if not proc.stdout:
        raise SourceError('Claude oturum durumu okunamadı.')
    data = json.loads(proc.stdout)
    if not data.get('loggedIn'):
        return None
    email, org = data.get('email') or '', data.get('orgId') or ''
    plan = data.get('subscriptionType') or data.get('authMethod') or ''
    return Account(digest('claude', str(profile), email, org, plan), 'Claude', email or profile.name,
                   ' · '.join(filter(None, (data.get('orgName'), plan))), f'Yerel · {profile.name}',
                   None, identity=identity('claude', email, org))


def read_claude(profile, root):
    account = claude_info(profile)
    if not account:
        return Report(notes=[f'Claude ({profile.name}): açık oturum bulunamadı.'])
    sample = read_json(root / 'claude' / (account.key + '.json'), {})
    account.windows = claude_windows(sample.get('limits', {}))
    account.seen = timestamp(sample.get('seen'))
    if not account.windows:
        account.note = 'Kota bekleniyor · Claude durum satırı bağlantısını kurun.'
    return Report([account])
