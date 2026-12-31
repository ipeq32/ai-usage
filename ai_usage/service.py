"""Everything the tray app and the command line share: sources, caches and reports."""

import json
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

from . import agents as agent_info
from . import limits, pricing, usage_view
from . import logs as agent_logs
from . import quota as quota_sources
from . import routers as router_kinds
from .local import SourceError, profile_dir, read_codex
from .model import Account, Report, Window, digest, fresh, pace, summary
from .omni import Unreachable, read_omni
from .providers import APIS, gemini_accounts, opencode_accounts, read_api, read_dashboard, reuse
from .scanner import TokenStore
from .storage import Store, broken, read_json, write_json

DEFAULTS = {
    'claude': True,          # Claude subscription limits from Claude Code's login
    'codex': True,           # ChatGPT/Codex limits from the Codex CLI's login
    'tokens': True,          # scan local Claude Code / Codex logs for token usage
    'local': False,          # extra local discovery: Gemini CLI and OpenCode accounts
    'omni': '',              # OmniRoute base URL
    'omni_traffic': True,    # also show OmniRoute's own traffic and cost
    'codex_profiles': [], 'claude_profiles': [],
    'codexbar': False, 'snapshot': '', 'api_accounts': [],
    'minutes': 300, 'excluded': [],
    'aliases': {},           # router alias -> real model id, for pricing
    'icon': 'min',           # 'min': most constrained window, 'average': account average
    'refresh': 60,           # seconds between limit checks
    'notify': True, 'notify_levels': [80, 95],
    'theme': 'system', 'language': 'auto',
    'period': '30d', 'agent': 'all', 'route': 'all', 'tab': 'limits',
    'limits_provider': 'all', 'limits_origin': 'all',   # the limits list's filter (view only)
    'claude_hint': True,     # offer Claude Code's setup in the limits list while no Claude account shows
    'icon_window': 'both',
    'routers': [],           # other routers: [{'id', 'kind', 'url', 'traffic'}]; keys in secrets router_tokens
    'local_quota': [],       # local-login quota readers the user turned on (each reads another tool's login)
    'update_check': True,    # look for a new version a few times a day (reads update.json from GitHub)
    'update_announced': '',  # the newest version a notification was shown for
    'usage_count': True,     # the anonymous usage count (usage_count.py): one ping a day
    'usage_id': '',          # its random install id, made on the first send
    'usage_day': '',         # the UTC day of the last ping that went through
    'agents_off': [],        # agents whose token logs are not scanned   # which windows drive the icon: 'both' (5 h and weekly), 'session', 'weekly'
}
SECRET_KEYS = ('omni_token', 'api_tokens', 'router_tokens')


def load_settings(root):
    path = root / 'settings.json'
    stored = read_json(path, None, keep=True)
    cfg = {**DEFAULTS, **(stored if isinstance(stored, dict) else {})}
    if stored is None and broken(path).exists():
        cfg['usage_count'] = False      # the lost settings may have said no: only the user turns it on again
    if not isinstance(cfg.get('aliases'), dict):
        cfg['aliases'] = {}
    return cfg


def save_settings(root, cfg):
    write_json(root / 'settings.json', {key: value for key, value in cfg.items() if key not in SECRET_KEYS})


def load_secrets(root):
    secrets = read_json(root / 'secrets.json', {}, keep=True)
    secrets = secrets if isinstance(secrets, dict) else {}
    if os.environ.get('AI_USAGE_OMNI_TOKEN'):
        secrets['omni_token'] = os.environ['AI_USAGE_OMNI_TOKEN']
    return secrets


def save_secrets(root, secrets):
    path = root / 'secrets.json'
    write_json(path, secrets)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def profiles(cfg, agent):
    found = [profile_dir(agent)]
    for item in cfg.get(f'{agent}_profiles') or []:
        try:
            found.append(Path(item).expanduser().resolve())
        except (OSError, RuntimeError):
            continue
    return [path for path in dict.fromkeys(found)]


# Serialisation -----------------------------------------------------------------------


def window_json(account, window, now):
    return {'label': window.label, 'kind': window.kind or ('session' if window.minutes == 300 else
                                                            'weekly' if window.minutes == 10080 else ''),
            'scope': window.scope, 'minutes': window.minutes, 'used': round(window.used, 2),
            'remaining': round(window.remaining, 2), 'reset': window.reset, 'general': window.general,
            'fresh': fresh(account, window, now), 'pace': pace(window, now) if not account.stale else None,
            'capacity': window.capacity, 'unit': window.unit}


def origin(account):
    """Where an account's numbers come from, for the limits filter."""
    if account.origin:
        return account.origin
    source = account.source or ''
    if source.startswith('Yerel'):
        return 'local'
    if source.startswith('OmniRoute'):
        return 'router'
    return 'api'


def provider_name(provider):
    """One spelling per provider: routers report ids ('claude'), the CLIs names ('Claude')."""
    if provider and provider == provider.lower():
        return agent_info.PROVIDERS.get(provider, agent_info.name(provider))
    return provider


ORIGIN_RANK = {'local': 0, 'api': 1, 'router': 2}


def copies(account):
    """Every place a card's numbers were read: one entry, or one per copy of a merged login."""
    return account.sources or [{'key': account.key, 'origin': origin(account), 'source': account.source, 'shown': True}]


def combine(accounts):
    """One card per login. A login read on this computer and through a router (or by two routers)
    carries the same identity in every copy, and shows once.

    Copies are ranked local, API, router. The numbers come whole from the first healthy copy (no
    error, not stale, measured at all: an inactive router connection has no time), so the card keeps
    its shape while this computer's reading works and falls back to a router only when it fails;
    with none healthy, the first copy shows its error. Windows are never mixed across copies, so
    each window's freshness still matches the copy it came from. The key, the place in the list and
    the source stay the first copy's, so the card does not move and 'İkona kat' keeps its state
    whichever copy wins. Accounts without an identity never merge."""
    groups = {}
    for account in accounts:
        groups.setdefault(('id', account.identity) if account.identity else ('key', account.key), []).append(account)
    out = []
    for group in groups.values():
        if len(group) == 1:
            out.append(group[0])
            continue
        group = sorted(group, key=lambda item: (ORIGIN_RANK.get(origin(item), 3), item.source, item.key))
        first = group[0]
        healthy = [item for item in group if not item.error and not item.stale and item.windows and item.seen is not None]
        best = healthy[0] if healthy else first
        out.append(replace(best, key=first.key, source=first.source, origin=origin(first),
                           sources=[{'key': item.key, 'origin': origin(item), 'source': item.source, 'shown': item is best}
                                    for item in group]))
    return out


def hidden(accounts, excluded):
    """Keys left out of the icon: a merged card is out when any of its copies was left out."""
    excluded = set(excluded or ())
    return excluded | {account.key for account in accounts
                       if any(item['key'] in excluded for item in account.sources)}


def account_json(account, now, excluded=()):
    every = copies(account)
    return {'key': account.key, 'origin': origin(account), 'next_check': account.next_check,
            'provider': provider_name(account.provider), 'agent': account.agent or account.provider.lower(),
            'name': account.name, 'workspace': account.workspace, 'plan': account.plan, 'source': account.source,
            'seen': account.seen, 'stale': account.stale, 'error': account.error, 'note': account.note,
            'included': not any(item['key'] in excluded for item in every), 'extras': account.extras,
            'identity': bool(account.identity),
            # a login read in several places: every key (for 'İkona kat'), origin (for the filter) and source (badges)
            'keys': [item['key'] for item in every], 'origins': list(dict.fromkeys(item['origin'] for item in every)),
            'sources': [{'origin': item['origin'], 'source': item['source'], 'shown': item['shown']} for item in every],
            'windows': [window_json(account, window, now) for window in account.windows]}


def account_from_cache(data):
    windows = [Window(**item) for item in data.get('windows', [])]
    fields = {key: value for key, value in data.items() if key != 'windows' and key in Account.__dataclass_fields__}
    return Account(windows=windows, **fields)


# Limits ------------------------------------------------------------------------------


class LimitCache:
    """Last good fetch per account, so a failed refresh still shows numbers (marked stale)."""

    def __init__(self, path):
        self.path = path
        data = read_json(path, {})
        self.data = data if isinstance(data, dict) else {}
        self.lock = threading.Lock()   # local and OmniRoute limits are read in parallel

    def remember(self, account):
        with self.lock:
            self.data[account.key] = asdict(account)

    def recall(self, key, now):
        stored = self.data.get(key)
        if not stored:
            return None
        try:
            account = account_from_cache(stored)
        except (TypeError, ValueError):
            return None
        for window in account.windows:
            # a window whose reset time has passed is known to be unused again
            if window.reset and window.reset < now:
                window.remaining, window.reset = 100.0, None
        account.stale = True
        return account

    def save(self):
        with self.lock:
            snapshot = dict(self.data)
        try:
            write_json(self.path, snapshot)
        except OSError:
            pass


def failed(key, provider, agent, name, source, error, cache, now):
    account = cache.recall(key, now) or Account(key, provider, name, '', source, None, agent=agent)
    account.error, account.stale = error.code, bool(account.windows)
    account.note = error.detail or ''
    return account


class Pacer:
    """How often each source may be asked, learned from its answers.

    The usage endpoints publish no request limit, and the CLIs share the same logins, so the
    limit is learned: a rate limit (HTTP 429) doubles the source's gap (or takes the wait the
    service names in Retry-After), and every run of calm answers shortens it by a tenth again,
    never below the user's refresh interval. Server errors (5xx) only pause the source, with a
    doubling wait. The gaps are kept on disk, so a restarted service does not ask too early.
    """

    LONGEST = 3600     # never wait longer than an hour between two questions
    CALM = 12          # answers in a row before the gap may shrink again

    def __init__(self, path=None):
        self.path = path
        self.lock = threading.Lock()
        data = read_json(path, {}) if path else {}
        self.data = {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}
        self.changed = False

    def waiting(self, key, now):
        """(until, reason) while the source rests, otherwise None."""
        with self.lock:
            entry = self.data.get(key) or {}
            until = entry.get('until') or 0
            return (int(until), entry.get('reason') or '') if until > now else None

    def ok(self, key, now, floor):
        with self.lock:
            entry = self.data.setdefault(key, {})
            gap, calm = entry.get('gap') or 0, (entry.get('calm') or 0) + 1
            if gap and calm % self.CALM == 0:
                gap = int(gap * 0.9)
            if gap <= floor:
                gap = 0
            new = {'gap': gap, 'calm': calm, 'until': now + gap if gap else 0, 'reason': 'paced' if gap else '',
                   'fail': 0}
            if new != entry:
                self.data[key] = new
                self.changed = True

    def failed(self, key, error, now, floor):
        """Record a failure; returns (until, reason) when the source now rests, else None."""
        detail = str(error.detail or '')
        limited = error.code == 'http' and detail == '429'
        server = error.code == 'http' and detail[:1] == '5'
        if not (limited or server):
            return None
        with self.lock:
            entry = dict(self.data.get(key) or {})
            told = getattr(error, 'retry_after', None) or 0
            if limited:
                gap = min(self.LONGEST, max(2 * max(entry.get('gap') or 0, floor), told))
                entry.update(gap=gap, calm=0, until=now + max(gap, told), reason='rate_limited')
            else:
                fail = (entry.get('fail') or 0) + 1
                wait = min(self.LONGEST, max(told, floor * 2 ** fail))
                entry.update(fail=fail, until=now + wait, reason='server')
            self.data[key] = entry
            self.changed = True
            return int(entry['until']), entry['reason']

    def save(self):
        if not self.path or not self.changed:
            return
        with self.lock:
            data, self.changed = dict(self.data), False
        try:
            write_json(self.path, data)
        except OSError:
            pass


_pacers = {}


def pacer_for(root):
    path = Path(root) / 'pacing.json'
    if path not in _pacers:
        _pacers[path] = Pacer(path)
    return _pacers[path]


def resting(key, provider, agent, name, source, until, reason, cache, now):
    """A source that is not asked this time: its last numbers, current while they are young."""
    account = cache.recall(key, now)
    if account is None:
        account = Account(key, provider, name, '', source, None, agent=agent)
        account.error = 'rate_limited' if reason == 'rate_limited' else 'http' if reason == 'server' else ''
    else:
        account.error = ''
        account.stale = account.seen is None or now - account.seen > account.max_age
    account.next_check = until
    account.extras = {**(account.extras or {}), 'rest': reason}
    return account


def paced(key, provider, agent, name, source, fetch, cache, now, pacer, floor, on_error=None):
    """Ask one paced source, or show its last numbers while it rests (see Pacer)."""
    rest = pacer.waiting(key, now) if pacer else None
    if rest:
        return Report([resting(key, provider, agent, name, source, rest[0], rest[1], cache, now)])
    try:
        account = fetch()
    except limits.LimitError as error:
        rest = pacer.failed(key, error, now, floor) if pacer else None
        if rest:
            return Report([resting(key, provider, agent, name, source, rest[0], rest[1], cache, now)])
        if on_error:
            answer = on_error(error)
            if answer is not None:
                return answer
        return Report([failed(key, provider, agent, name, source, error, cache, now)])
    account.key = key
    if pacer:
        pacer.ok(key, now, floor)
        rest = pacer.waiting(key, now + 1)
        account.next_check = rest[0] if rest else None
    cache.remember(account)
    return Report([account])


def claude_job(profile, cache, now, pacer=None, floor=60):
    def other_profile(error):
        if error.code == 'claude_no_login' and profile != profile_dir('claude'):
            return Report(notes=[f'Claude · {profile.name}: oturum bulunamadı.'])
    return paced(digest('claude-direct', str(profile)), 'Claude', 'claude', 'Claude Code', f'Yerel · {profile}',
                 lambda: limits.fetch_claude(profile), cache, now, pacer, floor, other_profile)


def codex_job(profile, cache, now, history=False, pacer=None, floor=60):
    key = digest('codex-direct', str(profile))

    def fallback(error):
        if error.code == 'codex_expired':
            # The CLI renews its own login; let it answer instead of refreshing tokens ourselves.
            try:
                # starts the Codex CLI: at most every five minutes while the login stays expired
                report = reuse(('codex-cli', str(profile), history), 300,
                               lambda: read_codex(profile, history=history))
                active = [item for item in report.accounts if item.windows]
                if active:
                    active[0].key, active[0].agent = key, 'codex'
                    cache.remember(active[0])
                    return Report([active[0]])
            except (SourceError, OSError, ValueError, subprocess.SubprocessError):
                pass
        if error.code == 'codex_no_login' and profile != profile_dir('codex'):
            return Report(notes=[f'Codex · {profile.name}: oturum bulunamadı.'])
    return paced(key, 'Codex', 'codex', 'Codex', f'Yerel · {profile}', lambda: limits.fetch_codex(profile),
                 cache, now, pacer, floor, fallback)


QUOTA_EVERY = 300     # seconds: API keys and other tools' logins are asked at most this often
_quota_asked, _quota_lock = {}, threading.Lock()


def quota_job(provider, connection, secret, cache, now, pacer=None, floor=60):
    """One API key or local login through its ``ai_usage.quota`` reader, at most every
    QUOTA_EVERY seconds, failures included, and paced like the CLI logins (a 429 doubles the
    gap). An API key the service rejected is not sent again until it is replaced. A failure
    shows the last good numbers, marked stale; a reader bug never breaks the other sources."""
    cid = str(connection.get('id') or provider.id)
    key = digest('quota', provider.id, cid)
    source = 'API anahtarı' if provider.kind == 'key' else 'Yerel oturum'
    label = connection.get('label') or provider.name
    origin = 'api' if provider.kind == 'key' else 'local'
    floor = max(floor, QUOTA_EVERY)
    secret_id = router_kinds.fingerprint(secret)
    with _quota_lock:
        last = dict(_quota_asked.get(key) or {})
    same = bool(last) and last.get('secret') == secret_id
    refused = same and provider.kind == 'key' and last.get('error') == 'bad_credentials'
    recent = same and now - last.get('at', 0) < floor
    rest = pacer.waiting(key, now) if pacer else None
    extra, report = [], None
    if (refused or recent) and not rest:
        if last.get('error'):
            account = failed(key, provider.name, provider.id, label, source,
                             limits.LimitError(last['error'], last.get('note') or ''), cache, now)
            account.next_check = None if refused else last['at'] + floor
            report = Report([account])
        elif cache.recall(key, now) is not None:
            report = Report([resting(key, provider.name, provider.id, label, source, last['at'] + floor, 'paced',
                                     cache, now)])
            extra = [account for account in (cache.recall(k, now) for k in last.get('extra') or ()) if account]
            for account in extra:
                account.stale = account.seen is None or now - account.seen > account.max_age
    if report is None:
        asked = []

        def fetch():
            asked.append(True)
            options = {**(connection.get('options') or {}), 'id': cid}
            try:
                found = provider.read(secret, options) if provider.kind == 'key' else provider.read(options)
            except limits.LimitError:
                raise
            except Exception as error:
                raise limits.LimitError('unknown', type(error).__name__) from None
            if not found.accounts:
                raise limits.LimitError('http', 'no data')
            extra.extend(found.accounts[1:])
            return found.accounts[0]
        report = paced(key, provider.name, provider.id, label, source, fetch, cache, now, pacer, floor)
        for account in extra:
            cache.remember(account)
        if asked:              # a source that rested was not asked: nothing new to remember
            first = report.accounts[0]
            error = first.error if first.error and not (first.extras or {}).get('rest') else ''
            with _quota_lock:
                _quota_asked[key] = {'at': now, 'extra': tuple(account.key for account in extra), 'secret': secret_id,
                                     'error': error, 'note': first.note if error else ''}
            if error:
                first.next_check = None if provider.kind == 'key' and error == 'bad_credentials' else now + floor
    report.accounts += extra
    for account in report.accounts:
        account.origin = account.origin or origin
        if connection.get('label') and connection['label'] not in (account.workspace or ''):
            account.workspace = ' · '.join(filter(None, (connection['label'], account.workspace)))
    return report


_omni_last = {}                 # address -> (when, the accounts of the last read that worked)
_omni_lock = threading.Lock()


def omni_job(address, token, now=None):
    """OmniRoute's accounts. When OmniRoute gives no usable answer (busy, restarting, or the computer
    just woke up), the last good accounts stay on screen, marked stale with the reason, instead of
    their cards dropping until the next read. Only for that kind of failure (a refused key is said
    at once) and only while the last good read is within OmniRoute's own freshness window. Kept in
    memory: right after the app starts there is nothing to keep, and the failure is a note."""
    now = now or time.time()
    try:
        report = read_omni(address, token, False)
    except Unreachable as error:
        with _omni_lock:
            at, last = _omni_last.get(address, (0, []))
        if not last or now - at > max(account.max_age for account in last):
            raise
        return Report(accounts=[replace(account, stale=True, note=str(error)) for account in last])
    with _omni_lock:
        _omni_last[address] = (now, [replace(account) for account in report.accounts])
    return report


def router_limits_job(kind, router, token):
    """Quotas and budgets a router reports (a key's budget, upstream accounts)."""
    rid = router.get('id')
    if router_kinds.refused(rid, token):
        raise SourceError(f'{kind.name}: anahtar reddedildi; yeni anahtar girilene kadar sorulmuyor.')
    try:
        report = reuse(('router-limits', rid, router_kinds.fingerprint(token)), 60, lambda: kind.limits(router['url'], token))
    except SourceError as error:
        router_kinds.remember_refusal(rid, token, error)
        raise
    for account in report.accounts:
        account.origin = 'router'
        if not account.source:
            account.source = f'{kind.name} · {router["url"]}'
    return report


def local_detected():
    """Which local-login readers find their credential file (existence only, never opened)."""
    out = {}
    for pid, provider in quota_sources.providers().items():
        if provider.kind != 'local':
            continue
        try:
            out[pid] = bool(provider.detect and provider.detect())
        except Exception:
            out[pid] = False
    return out


def agents_detected():
    """Which agents' token logs exist on this machine."""
    out = {}
    for agent, source in agent_logs.sources().items():
        try:
            out[agent] = next(iter(source.files()), None) is not None
        except Exception:
            out[agent] = False
    return out


def catalog():
    """What the settings can offer: router kinds, API-key services, local logins and agents."""
    routers = [{'kind': 'omniroute', 'name': 'OmniRoute', 'port': 20128, 'hint': '', 'admin': False, 'verified': True}]
    routers += [{'kind': r.kind, 'name': r.name, 'port': r.port, 'hint': r.token_hint, 'admin': r.admin,
                 'verified': r.verified, 'traffic': r.traffic is not None, 'limits': r.limits is not None,
                 'placeholder': (r.extra or {}).get('placeholder', '')}
                for r in sorted(router_kinds.routers().values(), key=lambda item: item.name.lower())]
    found = quota_sources.providers()
    keys = [{'id': p.id, 'name': p.name, 'hint': p.key_hint, 'verified': p.verified,
             'admin': bool((p.extra or {}).get('admin')),
             'options': [{'name': o[0], 'choices': list(o[1])} if isinstance(o, tuple) else {'name': o, 'choices': []}
                         for o in p.options]}
            for p in sorted(found.values(), key=lambda item: item.name.lower()) if p.kind == 'key']
    local = [{'id': p.id, 'name': p.name, 'hint': p.key_hint, 'verified': p.verified}
             for p in sorted(found.values(), key=lambda item: item.name.lower()) if p.kind == 'local']
    agents = [{'id': s.agent, 'name': s.name, 'verified': s.verified}
              for s in sorted(agent_logs.sources().values(), key=lambda item: item.name.lower())]
    return {'routers': routers, 'keys': keys, 'local': local, 'agents': agents}


def collect_limits(cfg, root, secrets, cache=None, parts=('local', 'omni')):
    """Limits from every enabled source. ``parts`` lets a caller read the slow, remote
    OmniRoute source separately from the local CLI logins."""
    now = int(time.time())
    cache = cache or LimitCache(root / 'limits-cache.json')
    pacer = pacer_for(root)
    floor = max(30, int(cfg.get('refresh') or 60))
    report = Report()
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = {}
        local = 'local' in parts
        if cfg.get('claude') and local:
            for profile in profiles(cfg, 'claude'):
                if profile.is_dir():
                    jobs[pool.submit(claude_job, profile, cache, now, pacer=pacer, floor=floor)] = f'Claude · {profile.name}'
        if cfg.get('codex') and local:
            for profile in profiles(cfg, 'codex'):
                if profile.is_dir():
                    jobs[pool.submit(codex_job, profile, cache, now, pacer=pacer, floor=floor)] = f'Codex · {profile.name}'
        if cfg.get('local') and local:
            jobs[pool.submit(gemini_accounts)] = 'Gemini CLI'
            jobs[pool.submit(reuse, 'opencode', 900, opencode_accounts)] = 'OpenCode'
        if cfg.get('omni') and 'omni' in parts:
            jobs[pool.submit(omni_job, cfg['omni'], secrets.get('omni_token', ''))] = 'OmniRoute'
        if (cfg.get('snapshot') or cfg.get('codexbar')) and local:
            snapshot = cfg.get('snapshot', '')
            jobs[pool.submit(reuse, ('dashboard', snapshot), 0 if snapshot else 300, read_dashboard,
                             snapshot)] = 'Çoklu sağlayıcı'
        readers = quota_sources.providers() if local else {}
        for connection in (cfg.get('api_accounts') or []) if local else []:
            provider = connection.get('provider')
            secret = (secrets.get('api_tokens') or {}).get(connection.get('id'), '')
            if provider in readers and readers[provider].kind == 'key':
                jobs[pool.submit(quota_job, readers[provider], connection, secret, cache, now, pacer, floor)] = readers[provider].name
            elif provider in APIS:
                jobs[pool.submit(read_api, provider, secret, connection)] = APIS[provider][0]
        for pid in (cfg.get('local_quota') or []) if local else []:
            if pid in readers and readers[pid].kind == 'local':
                jobs[pool.submit(quota_job, readers[pid], {'id': pid}, '', cache, now, pacer, floor)] = readers[pid].name
        kinds = router_kinds.routers() if 'omni' in parts else {}
        for router in (cfg.get('routers') or []) if 'omni' in parts else []:
            kind = kinds.get(router.get('kind'))
            if kind and kind.limits and router.get('url'):
                token = (secrets.get('router_tokens') or {}).get(router.get('id'), '')
                jobs[pool.submit(router_limits_job, kind, router, token)] = kind.name
        for future in as_completed(jobs):
            try:
                report.extend(future.result())
            except SourceError as error:
                label, text = jobs[future], str(error)
                report.notes.append(text if text.startswith(label) else f'{label}: {text}')
            except Exception:     # one broken source never hides the others
                report.notes.append(f'{jobs[future]}: veri okunamadı veya zaman aşımına uğradı.')
    cache.save()
    pacer.save()
    order = {'claude': 0, 'codex': 1}
    report.accounts.sort(key=lambda item: (order.get(item.agent, 2), item.source.startswith('OmniRoute'),
                                                item.provider.lower(), item.source, item.name))
    return report


ICON_WINDOWS = {'both': (300, 10080), 'session': (300,), 'weekly': (10080,)}


def used_up(account, now):
    """None while the account can be used; once a current 5-hour or weekly window is used up, when it
    opens again (the latest such reset; 0 when the source gives none). Every general window counts,
    whatever kinds the icon shows: a full weekly limit stops the 5-hour one too."""
    resets = [window.reset or 0 for window in account.windows
              if window.general and window.minutes in (300, 10080) and window.remaining < 0.5
              and fresh(account, window, now)]
    if not resets:
        return None
    return 0 if 0 in resets else max(resets)


def tightest(accounts, now, excluded=(), windows='both'):
    """The window the icon reads in 'min' mode and the Limits tab shows on top, or None.

    Of every included account with a current measurement, the general 5-hour and weekly windows
    (or only one kind, see ``windows``) count, and the least remaining wins. An account whose 5-hour
    or weekly limit is used up cannot be used until it resets: while another account still can, it
    is skipped, so the number follows what can still be used instead of staying at 0. With every
    account used up, the one that opens first is shown at 0. Monthly quotas and balances never
    count: their percentages do not compare with these.

    Returns {'account', 'window', 'skipped' (accounts left out as used up), 'opens' (when the first
    of them opens again, or None), 'all_used'}."""
    kinds = ICON_WINDOWS.get(windows, ICON_WINDOWS['both'])
    found = [(account, window) for account in accounts if account.key not in excluded and not account.stale
             for window in account.windows if window.general and window.minutes in kinds
             and fresh(account, window, now)]
    if not found:
        return None
    closed = {account.key: used_up(account, now) for account, _ in found}
    usable = [pair for pair in found if closed[pair[0].key] is None]
    if usable:
        account, window = min(usable, key=lambda pair: pair[1].remaining)
        skipped = {key for key, opens in closed.items() if opens is not None}
        times = [closed[key] for key in skipped if closed[key]]
        return {'account': account, 'window': window, 'skipped': len(skipped),
                'opens': min(times) if times else None, 'all_used': False}
    # every account is used up: the one that opens first, at the window that keeps it shut (it may
    # be of a kind the icon does not show: a full weekly limit with the icon on sessions reads 0)
    account = min({account.key: account for account, _ in found}.values(), key=lambda item: closed[item.key] or float('inf'))
    spent = [window for window in account.windows if window.general and window.minutes in (300, 10080)
             and window.remaining < 0.5 and fresh(account, window, now)]
    window = max(spent, key=lambda item: item.reset or 0)
    return {'account': account, 'window': window, 'skipped': 0, 'opens': closed[account.key] or None, 'all_used': True}


def icon_value(accounts, now, mode='min', minutes=300, excluded=(), windows='both'):
    """Number for the tray icon: remaining percent, or None when nothing current is known.
    'min' reads the window ``tightest`` picks; 'average' averages every included account (a used-up
    one counts as 0 there: it is the share of the whole that is left)."""
    kinds = ICON_WINDOWS.get(windows, ICON_WINDOWS['both'])
    if mode == 'average':
        value, _, count = summary(accounts, kinds[0] if len(kinds) == 1 else minutes, now, excluded)
        return value
    chosen = tightest(accounts, now, excluded, windows)
    return int(chosen['window'].remaining + 0.5) if chosen else None


# Tokens ------------------------------------------------------------------------------


class Service:
    def __init__(self, root, cfg=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.cfg = cfg or load_settings(self.root)
        self.secrets = load_secrets(self.root)
        self.history = Store(self.root)
        self.tokens = TokenStore(str(self.root / 'tokens.sqlite3'))
        self.cache = LimitCache(self.root / 'limits-cache.json')
        self.prices = None
        self.auto_aliases = {}   # router aliases resolved from OmniRoute's call log

    def limits(self, parts=('local', 'omni')):
        report = collect_limits(self.cfg, self.root, self.secrets, self.cache, parts)
        try:
            self.history.record(report, int(time.time()))
        except Exception:
            pass
        return report

    def scan(self, progress=None):
        if not self.cfg.get('tokens'):
            return 0
        claude = [str(path) for path in profiles(self.cfg, 'claude') if path.is_dir()]
        codex = [str(path) for path in profiles(self.cfg, 'codex') if path.is_dir()]
        off = set(self.cfg.get('agents_off') or [])
        sources = {agent: source for agent, source in agent_logs.sources().items() if agent not in off}
        return self.tokens.scan(claude, codex, progress, sources=sources)

    def load_prices(self, online=True):
        aliases = {**(self.auto_aliases or {}), **{k.lower(): v for k, v in (self.cfg.get('aliases') or {}).items()}}
        self.prices = pricing.load(str(self.root), aliases, online)
        return self.prices

    def token_report(self, period='30d', agent='all', route='all', today=None):
        today = today or date.today()
        prices = self.prices or self.load_prices(online=False)
        first_day = self.tokens.first_day()
        first, last, _ = usage_view.period_range(period, today, first_day)
        # an agent turned off in the settings is neither scanned nor shown; its history is kept
        # and comes back when it is turned on again
        off = set(self.cfg.get('agents_off') or [])
        agent = 'all' if agent in off else agent     # a filter on a hidden agent would show nothing
        rows = [row for row in self.tokens.rows(first.isoformat(), last.isoformat()) if row['agent'] not in off]
        everyone = self.tokens.agents()
        slot_map = agent_info.slots(everyone)          # colours stay put when an agent is hidden
        known = [name for name in everyone if name not in off]
        report = usage_view.build(rows, prices, period, agent, route, today, first_day, slot_map)
        report['first_scan_day'] = first_day
        # every agent with history (for the filter) and its fixed colour slot
        report['known'] = [{'id': name, 'name': agent_info.name(name), 'slot': slot_map.get(name)} for name in known]
        report['names'] = {name: agent_info.name(name) for name in known}
        return report

    def snapshot(self, period=None, agent=None, route=None):
        """JSON-ready state for the command line."""
        now = int(time.time())
        report = self.limits()
        self.scan()
        self.load_prices()
        accounts = combine(report.accounts)
        excluded = hidden(accounts, self.cfg.get('excluded'))
        return {'generated': now,
                'icon': icon_value(accounts, now, self.cfg.get('icon', 'min'), self.cfg.get('minutes', 300), excluded,
                                   self.cfg.get('icon_window', 'both')),
                'accounts': [account_json(account, now, excluded) for account in accounts],
                'notes': report.notes,
                'tokens': self.token_report(period or self.cfg.get('period', '30d'), agent or 'all', route or 'all')}


def dump(value):
    return json.dumps(value, ensure_ascii=False, indent=2)
