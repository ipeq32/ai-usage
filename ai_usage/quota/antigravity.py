"""Google Antigravity: the quotas the running Antigravity app's own language server reports on
127.0.0.1, read-only. Nothing is started; with the app closed the reader says 'not_running' and the
last good numbers stay on screen, marked stale. Linux, Windows and macOS (see _codeium.py,
_winproc.py and _macproc.py for the process, port and request rules). On macOS current hubs hand the
app's server its token in the environment variable ANTIGRAVITY_SERVER_CSRF_TOKEN; that one variable
is read from the server's own process (nothing else of its environment is kept).

Sources (repo @ commit, file:lines, what each range shows):
- CodexBar @ d4cbf118 (steipete/CodexBar), Sources/CodexBarCore/Providers/Antigravity/:
  - AntigravityStatusProbe.swift:1325-1345 an Antigravity server is a language server with
    ``--app_data_dir antigravity`` (``antigravity-ide`` for the IDE) or an ``/antigravity/`` path;
    1297-1305 its ``--csrf_token`` (IDE servers must have one); 1594-1603 request body
    ``{"metadata": {"ideName": "antigravity", "extensionName": "antigravity", "ideVersion":
    "unknown", "locale": "en"}}``; 1021-1042 GetUserStatus: ``userStatus.email``, plan from
    ``userTier.name`` before ``planStatus.planInfo``; 1073-1098 per-model ``label``,
    ``modelOrAlias.model``, ``quotaInfo.remainingFraction`` and ``resetTime`` (ISO-8601, else epoch
    seconds); ``code`` other than 0/"ok"/"success" is an error; 320-404 a bucket's cadence from
    ``window``, else its id/name: ``5h``/``session``/``five-hour`` = 300 min, ``weekly`` = 10080 min.
  - AntigravityStatusProbe+ResponseModels.swift:3-77 the response fields above, planInfo name order
    (planDisplayName, displayName, productName, planName, planShortName).
  - AntigravityQuotaSummaryParser.swift:63-86,104-171 RetrieveUserQuotaSummary:
    ``response|summary|<root>.groups[].{displayName|name, buckets[]}``, bucket ``bucketId|id``,
    ``displayName|name``, ``disabled``, ``window``, ``resetTime``, ``remainingFraction`` or
    ``remaining.remainingFraction`` (or ``remaining: {case: "remainingFraction", value}``).
  - docs/antigravity.md:179-186 the summary holds two groups ("Gemini Models", "Claude and GPT
    models"), each with a weekly and a five-hour limit; 196-203 the IDE's server has no summary
    (404), only GetUserStatus; 432-434 a row without ``remainingFraction`` is unknown, not exhausted;
    486-487 a reset time alone does not prove a five-hour cycle; 274-286 token sources.
  - AntigravityStatusProbe.swift:1629-1632 sends ``{"forceRefresh": true}`` to
    RetrieveUserQuotaSummary. NOT followed: no "force" parameter is ever sent. The body here is the
    metadata body, as Henrik-3 sends it (below).
- Henrik-3/AntigravityQuota @ 34238a2: src/core/quota_manager.ts:107-124 GetUserStatus and
  RetrieveUserQuotaSummary, both with ``{metadata}`` and no force flag; 205-257 ``response.groups[]
  .buckets[].{bucketId, displayName, window, resetTime, remainingFraction}``; 268-284 prompt credits
  ``planStatus.availablePromptCredits`` / ``planInfo.monthlyPromptCredits``.
  src/core/process_finder.ts:50-55 Linux names ``language_server_linux_x64`` / ``_arm`` and ``agy``;
  181-182 the ``agy --hub`` server speaks HTTP, the language server HTTPS.
  src/core/platform_strategies.ts:13-43 newer hubs keep the token off argv, in
  ``~/.gemini/antigravity/daemon/hub_<--hub-port>.json`` (``pid`` must match, ``csrfToken``);
  296-318 ``--app_data_dir[= ]...antigravity`` / ``agy --hub``; src/test/platform_strategies.test.ts:
  123-127,182-201 fixtures ``agy --hub --hub-port=N --app_data_dir=antigravity``.
- getagentseal/codeburn @ ad1c7f9, src/quota/antigravity.ts:90-139 markers, IDE servers, hub file
  (103-123: the newest pid-matched ``hub_*.json`` when argv has no token); 234-254 groups under
  ``response`` (2.16+) or at the root; 272-278 userTier.name before planName; 280-292 summary, then
  GetUserStatus.
- wusimpl/AntigravityQuotaWatcher @ 55e8556: src/types.ts:19-43 ``planStatus.planInfo.
  {monthlyPromptCredits, monthlyFlowCredits}``, ``availablePromptCredits``, ``availableFlowCredits``;
  src/quotaService.ts:502-516 GetUserStatus body; src/platformDetector.ts:77-88 Linux process
  ``language_server_linux``; src/unixProcessDetector.ts:77-88,140-147 Linux markers and token;
  src/auth/antigravityTokenExtractor.ts:18-27 Linux config folder ``~/.config/Antigravity``.
- codavidgarcia/antigravity-pulse @ 93ec31b, src/quota-fetcher.ts:62-83,292-298
  ``userTier.availableCredits[].{creditType, creditAmount}`` (Google One AI credits).
- anshuman55a/usagedock-vscode @ 1377703, src/util/platform.ts:53-65 ``${XDG_CONFIG_HOME:-~/.config}/
  Antigravity`` on Linux.

UNVERIFIED (nothing could be tried here; Antigravity is not installed):
- The Linux process and argv of current releases. Hub 2.34+ launchers keep the token out of argv
  (macOS: the environment variable above, from CodexBar; elsewhere: the hub file above, from Henrik-3
  and codeburn). The hub-file read (``hub_token``) is the only file this reader opens; its Linux
  behaviour is unverified. /proc/<pid>/environ is never read; on macOS only the app server's
  ANTIGRAVITY_SERVER_CSRF_TOKEN is (never an IDE server's or agy's: CodexBar docs/antigravity.md:276-284
  takes it for app servers only). UNVERIFIED on a real macOS install.
- Per-model GetUserStatus rows carry no window length: they are shown with an unknown length
  (``minutes=None``). Summary buckets use 300/10080 from their cadence. Neither is plan-wide (two model
  families with separate pools), so no window is ``general``.
- A missing ``remainingFraction``: CodexBar treats it as unknown, Henrik-3/wusimpl/pulse as exhausted.
  The row is skipped.
- Units of prompt/flow credits (shown as reported) and of ``availableCredits``.
Not supported: the tokenless ``agy`` CLI server (1.2.2+ rejects tokenless requests, docs/antigravity.md
84-87), Google OAuth (needs token refresh).
Windows (Henrik-3 process_finder.ts:36-55): ``language_server_windows_x64.exe`` / ``_arm.exe`` and
``agy.exe``; the same flags decide, and the hub file sits in %USERPROFILE%\\.gemini\\antigravity\\daemon
(os.homedir() there, platform_strategies.ts:14-40). UNVERIFIED on a real Windows install.
"""

import json
import math
import os
import re
import stat
import sys
import time

from . import LimitError, Provider, Report, _codeium, account, balance, home_path, number, timestamp, window

METADATA = {'ideName': 'antigravity', 'extensionName': 'antigravity', 'ideVersion': 'unknown', 'locale': 'en'}
DAEMON = ('.gemini', 'antigravity', 'daemon')
HUB_LIMIT = 64 * 1024
_HUB_FILE = re.compile(r'hub_[0-9]{1,5}\.json')
SESSION = frozenset({'session', '5h', '5-hour', 'five hour', 'five-hour'})


def _config_home():
    if sys.platform == 'darwin':
        return os.path.join(os.path.expanduser('~'), 'Library', 'Application Support')
    if sys.platform == 'win32':
        value = os.environ.get('APPDATA', '')
        return value if os.path.isabs(value) else os.path.join(os.path.expanduser('~'), 'AppData', 'Roaming')
    value = os.environ.get('XDG_CONFIG_HOME', '')
    return value if os.path.isabs(value) else os.path.join(os.path.expanduser('~'), '.config')


def detect_paths():
    return os.path.join(_config_home(), 'Antigravity'), home_path(*DAEMON[:2])


def detect():
    return any(os.path.exists(path) for path in detect_paths())


# the server ---------------------------------------------------------------------------


def hub_token(pid, argv):
    """UNVERIFIED on Linux: the token a hub keeps in ~/.gemini/antigravity/daemon/hub_<port>.json.
    Only a regular file of this user, not a link, that names this very pid."""
    folder = home_path(*DAEMON)
    present, port = _codeium.flag(argv, '--hub-port')
    if present:
        names = [f'hub_{port}.json'] if port and port.isascii() and port.isdigit() and len(port) <= 5 else []
    else:
        try:
            names = sorted(name for name in os.listdir(folder) if _HUB_FILE.fullmatch(name))[:64]
        except OSError:
            names = []
    best = None
    for name in names:
        raw, modified = _hub_file(os.path.join(folder, name))
        data = None
        if raw is not None:
            try:
                data = json.loads(raw)
            except ValueError:
                pass
        if not isinstance(data, dict):
            continue
        owner, token = data.get('pid'), data.get('csrfToken')
        if isinstance(owner, bool) or not isinstance(owner, int) or owner != pid:
            continue
        if isinstance(token, str) and _codeium.TOKEN.fullmatch(token) and (best is None or modified > best[0]):
            best = (modified, token)
    return best[1] if best else None


def _hub_file(path):
    windows = sys.platform == 'win32'
    if windows:                     # no O_NOFOLLOW: refuse a link or any other reparse point first
        try:
            before = os.lstat(path)
        except OSError:
            return None, 0
        if not stat.S_ISREG(before.st_mode) or getattr(before, 'st_file_attributes', 0) & 0x400:
            return None, 0
        flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0)
    else:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        handle = os.open(path, flags)
    except OSError:
        return None, 0
    try:
        info = os.fstat(handle)
        mine = windows or info.st_uid == os.getuid()        # Windows: the file is in this user's profile
        if not stat.S_ISREG(info.st_mode) or not mine or info.st_size > HUB_LIMIT:
            return None, 0
        return os.read(handle, HUB_LIMIT + 1)[:HUB_LIMIT], info.st_mtime
    except OSError:
        return None, 0
    finally:
        os.close(handle)


def _app_server(argv):
    """The Antigravity app's own language server (not the IDE extension's, not agy): only it may get
    its token from the environment (CodexBar docs/antigravity.md:276-284)."""
    base = argv[0].replace('\\', '/').rsplit('/', 1)[-1].lower()
    _, app_dir = _codeium.flag(argv, '--app_data_dir')
    return base != 'agy' and not base.startswith('agy.') and (app_dir or '').lower() != 'antigravity-ide'


def servers():
    """(any Antigravity server of this user seen, usable servers, reasons the others are not)."""
    seen, usable, reasons = False, [], []
    for pid, argv in _codeium.processes():
        if _codeium.product(argv) != 'antigravity':
            continue
        seen = True
        token = _codeium.argv_token(argv) or hub_token(pid, argv) or (_app_server(argv) and _codeium.env_token(pid, argv))
        if not token:
            reasons.append('token')
            continue
        ports = _codeium.listening_ports(pid)
        if not ports:
            reasons.append('port')
            continue
        usable.append(_codeium.Server(pid, argv, ports, token))
    return seen, usable, reasons


# parsing ------------------------------------------------------------------------------


def _dict(value):
    return value if isinstance(value, dict) else {}


def _text(value, limit=200):
    return value.strip()[:limit] if isinstance(value, str) else ''


def _ok(code):
    if code is None:
        return True
    if isinstance(code, int) and not isinstance(code, bool):
        return code == 0
    return isinstance(code, str) and code.strip().lower() in ('ok', 'success', '0')


def _fraction(value):
    value = number(value)
    return None if value is None else min(1.0, value)


def _reset(value):
    if isinstance(value, str):
        try:
            seconds = float(value)
        except ValueError:
            return timestamp(value)
        return timestamp(seconds) if math.isfinite(seconds) else None
    return timestamp(value)


def _cadence(bucket):
    explicit = _text(bucket.get('window'))
    values = [explicit] if explicit else [_text(bucket.get('bucketId') or bucket.get('id')),
                                          _text(bucket.get('displayName') or bucket.get('name'))]
    found = set()
    for raw in values:
        text = raw.lower().replace('_', '-')
        if not text:
            continue
        for form in [text] + ([text[:-len(' limit')]] if text.endswith(' limit') else []):
            found.add(form)
            found.update(alias for alias in SESSION | {'weekly'} if form.endswith('-' + alias))
    return 300 if found & SESSION else 10080 if 'weekly' in found else None


def _bucket_fraction(bucket):
    if 'remainingFraction' in bucket:
        return _fraction(bucket.get('remainingFraction'))
    remaining = _dict(bucket.get('remaining'))
    if 'remainingFraction' in remaining:
        return _fraction(remaining.get('remainingFraction'))
    if remaining.get('case') == 'remainingFraction':
        return _fraction(remaining.get('value'))
    return None


def _keep(found, item):
    """One window per label: the most constrained one (CodexBar docs/antigravity.md:413)."""
    if item and (item.label not in found or item.remaining < found[item.label].remaining):
        found[item.label] = item


def summary_windows(answer):
    """Windows from RetrieveUserQuotaSummary; [] when it has none."""
    answer = _dict(answer)
    if not _ok(answer.get('code')):
        return []
    payload = _dict(answer.get('response')) or _dict(answer.get('summary')) or answer
    found = {}
    groups = payload.get('groups')
    for group in groups if isinstance(groups, list) else []:
        group = _dict(group)
        name = _text(group.get('displayName') or group.get('name')) or 'Kota'
        buckets = group.get('buckets')
        for bucket in buckets if isinstance(buckets, list) else []:
            bucket = _dict(bucket)
            bucket_id = _text(bucket.get('bucketId') or bucket.get('id'))
            fraction = _bucket_fraction(bucket)
            if not bucket_id or bucket.get('disabled') is True or fraction is None:
                continue
            minutes = _cadence(bucket)
            label = (f'5 saat · {name}' if minutes == 300 else f'Haftalık · {name}' if minutes == 10080 else
                     f"{_text(bucket.get('displayName') or bucket.get('name')) or bucket_id} · {name}")
            _keep(found, window(label, minutes, _reset(bucket.get('resetTime')), left=100 * fraction,
                                scope=name, general=False))
    return list(found.values())


def model_windows(user):
    """Per-model windows from GetUserStatus; their length is unknown."""
    found = {}
    configs = _dict(user.get('cascadeModelConfigData')).get('clientModelConfigs')
    for config in configs if isinstance(configs, list) else []:
        config = _dict(config)
        quota = _dict(config.get('quotaInfo'))
        label = _text(config.get('label')) or _text(_dict(config.get('modelOrAlias')).get('model'))
        fraction = _fraction(quota.get('remainingFraction'))
        if not label or fraction is None:
            continue
        _keep(found, window(label, None, _reset(quota.get('resetTime')), left=100 * fraction, scope=label,
                            general=False))
    return list(found.values())


def _plan(user):
    tier = _text(_dict(user.get('userTier')).get('name'))
    if tier:
        return tier
    info = _dict(_dict(user.get('planStatus')).get('planInfo'))
    for key in ('planDisplayName', 'displayName', 'productName', 'planName', 'planShortName'):
        if _text(info.get(key)):
            return _text(info.get(key))
    return ''


def _amount(value):
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    return number(value)


def _credits(row, user):
    status = _dict(user.get('planStatus'))
    info = _dict(status.get('planInfo'))
    for label, monthly, available in (('Prompt kredisi', 'monthlyPromptCredits', 'availablePromptCredits'),
                                      ('Flow kredisi', 'monthlyFlowCredits', 'availableFlowCredits')):
        size, left = _amount(info.get(monthly)), _amount(status.get(available))
        if size and left is not None:
            balance(row, label, left, 'credits')
    extra = _dict(user.get('userTier')).get('availableCredits')
    for credit in extra if isinstance(extra, list) else []:
        credit = _dict(credit)
        kind, amount = _text(credit.get('creditType'), 60), _amount(credit.get('creditAmount'))
        if kind and amount is not None:
            balance(row, f'AI kredisi · {kind}', amount, 'credits')


def parse(status, summary=None):
    """A report from a GetUserStatus answer and, when there was one, a RetrieveUserQuotaSummary answer."""
    status = _dict(status)
    user = status.get('userStatus')
    if not _ok(status.get('code')) or not isinstance(user, dict):
        raise LimitError('http', 'unexpected response')
    email = _text(user.get('email'))
    row = account(PROVIDER, name=email, plan=_plan(user), key_parts=(email,) if email else ())
    row.windows = summary_windows(summary) or model_windows(user)
    _credits(row, user)
    if not (row.windows or row.extras.get('balances') or row.plan or email):
        raise LimitError('http', 'unexpected response')
    return Report(accounts=[row])


# reading ------------------------------------------------------------------------------


def _ask(server, deadline):
    """GetUserStatus on the first of the server's own ports and schemes that answers it, then the
    quota summary on that same endpoint (the IDE's server has none: the per-model rows stay)."""
    last = None
    for port in server.ports:
        for scheme in _codeium.SCHEMES:
            try:
                status = _codeium.call(server, port, scheme, 'GetUserStatus', {'metadata': METADATA}, deadline)
            except LimitError as error:
                if error.code == 'not_running':
                    raise
                last = error
                continue
            if not isinstance(status.get('userStatus'), dict):
                last = LimitError('http', 'unexpected response')
                continue
            try:
                summary = _codeium.call(server, port, scheme, 'RetrieveUserQuotaSummary', {'metadata': METADATA},
                                        deadline)
            except LimitError:
                summary = None
            return parse(status, summary)
    raise last or LimitError('network', 'no answer')


_PRIORITY = ('http', 'network', 'unsupported', 'not_running')


def _read():
    if not (sys.platform.startswith('linux') or sys.platform in ('win32', 'darwin')):
        raise LimitError('unsupported', 'platform')
    seen, usable, reasons = servers()
    if not seen:
        raise LimitError('not_running')
    if not usable:
        raise LimitError('unsupported', reasons[0] if reasons else 'server')
    deadline = time.monotonic() + _codeium.DEADLINE
    errors = []
    for server in usable:
        try:
            return _ask(server, deadline)
        except LimitError as error:
            errors.append(error)
    errors.sort(key=lambda error: _PRIORITY.index(error.code) if error.code in _PRIORITY else 0)
    raise LimitError(errors[0].code, errors[0].detail)


def read(options=None):
    try:
        return _read()
    except LimitError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, IndexError, ArithmeticError, OSError):
        pass
    raise LimitError('http', 'unexpected response')


PROVIDER = Provider(
    id='antigravity', name='Antigravity', kind='local', hosts=('127.0.0.1',), read=read, detect=detect,
    key_hint=("Asks the running Antigravity app's own language server on 127.0.0.1 for its quotas; the token "
              "comes from that process (its arguments; on macOS the one variable that carries it; or its hub file in "
              "~/.gemini/antigravity/daemon). Nothing is sent "
              "off this machine."),
    verified=False,
    notes=('Per-model-family quotas (5-hour and weekly) and per-model quotas while the Antigravity app runs; '
           'when it is closed the last numbers stay, marked stale. Linux, Windows and macOS. Model quotas '
           'are never treated as the plan-wide 5-hour/weekly window. Hub token file, current Linux process '
           'layout and the Windows and macOS readers are unverified against a real Antigravity.'),
)
