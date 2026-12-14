import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request

from . import net
from .local import SourceError
from .model import Account, Report, Window, day_row, digest, identity, number, timestamp


def validate_url(address):
    address = address.strip().rstrip('/')
    parsed = urlsplit(address)
    if (not parsed.hostname or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or '\\' in address or any(ord(char) < 33 for char in address)
            or parsed.scheme not in ('https', 'http') or (parsed.scheme == 'http' and
            parsed.hostname not in ('localhost', '127.0.0.1', '::1'))):
        raise ValueError('HTTPS veya yerel HTTP adresi girin; adrese anahtar eklemeyin.')
    _ = parsed.port
    return address


OPENER = net.opener()   # redirects refused: the token must never reach another host


def omni_window(label, row, provider):
    if not isinstance(row, dict) or row.get('unlimited') or row.get('fractionReported') is False:
        return None
    cap, left, used = (number(row.get(key)) for key in ('total', 'remaining', 'used'))
    percent = number(row.get('remainingPercentage'))
    if percent is None and cap:
        left = left if left is not None else (cap - used if used is not None else None)
        if left is not None:
            percent = 100 * left / cap
    if percent is None or not 0 <= percent <= 100:
        return None
    key = re.sub(r'[^a-z0-9]', '', label.lower())
    durations = {'5h': 300, 'fivehour': 300, 'session5h': 300, '7d': 10080,
                 'weekly': 10080, 'weekly7d': 10080, 'sevenday': 10080}
    if provider in ('codex', 'claude'):
        durations['session'] = 300
    minutes = durations.get(key)
    if minutes and number(row.get('windowSeconds')):
        minutes = row['windowSeconds'] / 60
    return Window(label, minutes, percent, timestamp(row.get('resetAt')), cap,
                  row.get('unit') if row.get('unit') in ('tokens', 'requests') else '', minutes is not None,
                  timestamp(row.get('observedAt')))


def apply_codex_pool(account, pool):
    for child in pool.get('children') or []:
        if (child.get('key') or {}).get('scope') != 'codex':
            continue
        quota = child.get('quota') or {}
        observed = timestamp(quota.get('observedAt'))
        if not observed or (account.seen and observed <= account.seen):
            continue
        for period, minutes in [('5h', 300), ('7d', 10080)]:
            row = (quota.get('windows') or {}).get(period) or {}
            used = number(row.get('usedPercentage'))
            if used is None or used > 100:
                continue
            for item in account.windows:
                if item.seen is None:
                    item.seen = account.seen
            account.windows = [item for item in account.windows if not (item.general and item.minutes == minutes)]
            account.windows.append(Window(period, minutes, 100 - used, timestamp(row.get('resetAt')), seen=observed))
            account.seen = max(observed, account.seen or 0)


AGENTS = {'claude': 'claude', 'cc': 'claude', 'anthropic': 'claude', 'codex': 'codex', 'cx': 'codex'}
DISPLAY = {'claude': 'Claude', 'cc': 'Claude', 'anthropic': 'Claude', 'codex': 'Codex', 'cx': 'Codex',
           'gemini': 'Gemini', 'openai': 'OpenAI', 'kimi': 'Kimi', 'qwen': 'Qwen', 'github': 'GitHub Copilot'}


def omni_accounts(address, connections, caches, interval_minutes=70, now=None):
    now = now or time.time()
    # OmniRoute refreshes its quota cache on a timer; a value is current until the next sync is overdue.
    max_age = int((number(interval_minutes) or 70) * 60 + 900)
    result = []
    for conn in connections:
        if not isinstance(conn, dict) or not conn.get('id'):
            continue
        conn_id = str(conn['id'])
        provider = str(conn.get('provider') or 'OmniRoute')
        data = conn.get('providerSpecificData') or {}
        cached = caches.get(conn_id) or {}
        plan = str(cached.get('plan') or data.get('planType') or '')
        workspace = data.get('workspaceName') or data.get('organizationName') or ''
        space_id = data.get('chatgptAccountId') or data.get('organizationId') or data.get('workspaceId')
        email = conn.get('email') or ''
        label = str(conn.get('name') or conn.get('displayName') or '')
        name = email or label or conn_id[:12]          # the login; the router's own label goes to the source
        seen = timestamp(cached.get('_observedAt') or cached.get('fetchedAt'))
        inactive = conn.get('isActive') is False
        stale = bool(cached.get('_stale') or cached.get('stale')) or (seen is not None and now - seen > max_age)
        plan = plan.title() if plan.islower() else plan                       # 'team' -> 'Team'
        title = DISPLAY.get(provider.lower(), provider)                         # 'codex' -> 'Codex'
        acct = Account(digest('omni', address, conn_id), title, name,
                       ' · '.join(filter(None, (workspace, plan))), f'OmniRoute · {label or conn_id[:8]}',
                       None if inactive else seen, identity=identity(provider, email, space_id),
                       agent=AGENTS.get(provider.lower(), ''), plan=plan, stale=stale, max_age=max_age)
        for label, row in {**(cached.get('modelQuotas') or {}), **(cached.get('quotas') or {})}.items():
            window = omni_window(label, row, provider)
            if window:
                acct.windows.append(window)
        if provider == 'codex' and not inactive:
            apply_codex_pool(acct, conn.get('codexAccountPool') or {})
            if acct.seen and now - acct.seen <= max_age and not cached.get('_stale'):
                acct.stale = False
        extras = {}
        credits = cached.get('paidCredits') or {}
        if isinstance(credits, dict) and (credits.get('hasCredits') or credits.get('unlimited')):
            extras['credits'] = {'balance': credits.get('balance'), 'unlimited': bool(credits.get('unlimited'))}
        if cached.get('limitReached') or cached.get('rateLimitReachedType'):
            extras['limit_reached'] = cached.get('rateLimitReachedType') or True
        speed = cached.get('speed') or {}
        if number(speed.get('avgTps')):
            extras['speed'] = {'tps': round(speed['avgTps'], 1), 'ttft_ms': number(speed.get('avgTtftMs'))}
        if conn.get('lastError') and conn.get('testStatus') not in (None, 'active', 'success', 'ok'):
            extras['connection_error'] = str(conn.get('lastError'))[:200]
        if conn.get('rateLimitedUntil') and (timestamp(conn['rateLimitedUntil']) or 0) > now:
            extras['rate_limited_until'] = timestamp(conn['rateLimitedUntil'])
        acct.extras = extras
        if inactive:
            acct.note = 'Bağlantı kapalı'
        elif cached.get('message'):
            acct.note = str(cached['message'])[:200]
        elif stale:
            acct.note = 'OmniRoute bu hesabın kotasını bir süredir yenilemedi'
        elif not acct.windows:
            acct.note = 'Kota bilgisi yok'
        result.append(acct)
    return result


def analytics(report, address, data):
    key = digest('omni-all', address)
    report.labels[key] = f'OmniRoute · {urlsplit(address).netloc} · tüm trafik'
    for row in data.get('dailyTrend', []):
        report.days.extend(day_row(key, 'tokens', row.get('date'), row.get('totalTokens')))
        if data.get('includesFlatRateEstimates') is True and (row.get('cost') or row.get('totalTokens') == 0):
            report.days.extend(day_row(key, 'usd', row.get('date'), row.get('cost')))
    for row in data.get('dailyByModel', []):
        for model in data.get('modelNames', []):
            if model not in row:
                continue
            model_key = digest(key, model)
            report.labels[model_key] = f'OmniRoute · {model} · tüm hesaplar'
            report.days.extend(day_row(model_key, 'tokens', row.get('date'), row[model]))


class Unreachable(SourceError):
    """OmniRoute gave no usable answer: down, not answering in time, or not JSON (not a refused key)."""


def failure(error, timeout):
    """Why a read failed, in words that tell the cases apart: OmniRoute down (refused), running but
    not answering (timeout: busy or frozen), or answering with something that is not JSON."""
    reason = getattr(error, 'reason', None)
    if isinstance(error, TimeoutError) or isinstance(reason, TimeoutError):
        return f'OmniRoute {timeout:g} saniye içinde yanıt vermedi; çalışıyor ama meşgul ya da donmuş olabilir.'
    if isinstance(error, ConnectionRefusedError) or isinstance(reason, ConnectionRefusedError):
        return "OmniRoute'a bağlanılamadı (bağlantı reddedildi); kapalı ya da yeniden başlıyor olabilir."
    if isinstance(error, ValueError):
        return 'OmniRoute geçerli JSON göndermedi.'
    return 'OmniRoute yanıt vermedi.'


class OmniClient:
    """Read-only client for an OmniRoute server's management API (GET requests only).

    Needs an access token with ``read`` scope (``omniroute tokens create --scope read``)
    unless the server runs without a login. Redirects are never followed, so the token
    cannot leak to another host.
    """

    def __init__(self, address, token='', timeout=8):
        self.address = validate_url(address)
        self.opener = OPENER
        self.timeout = timeout
        self.headers = {'Accept': 'application/json', 'User-Agent': 'ai-usage/1.0'}
        if token:
            self.headers['Authorization'] = f'Bearer {token}'

    def get(self, path, expected=dict):
        try:
            request = Request(self.address + path, headers=self.headers)
            with self.opener.open(request, timeout=self.timeout) as response:
                body = response.read(8_000_001)
            if len(body) > 8_000_000:
                raise SourceError('Yanıt boyut sınırını aşıyor.')
            parsed = json.loads(body)
        except HTTPError as error:
            if error.code == 401:
                raise SourceError('OmniRoute erişim anahtarı gerekiyor (HTTP 401). '
                                  "Ayarlar'a read yetkili bir anahtar girin.") from None
            if error.code == 403:
                raise SourceError('OmniRoute anahtarı reddedildi veya yetkisi yetmiyor (HTTP 403).') from None
            raise SourceError(f'OmniRoute HTTP {error.code}.') from None
        except (URLError, OSError, ValueError) as error:
            raise Unreachable(failure(error, self.timeout)) from None
        if expected is not None and not isinstance(parsed, expected):
            raise SourceError('Beklenmeyen OmniRoute yanıtı; sürümü kontrol edin.')
        return parsed


def read_omni(address, token, history=True):
    client = OmniClient(address, token)
    connections = client.get('/api/providers').get('connections')
    if not isinstance(connections, list):
        raise SourceError('Bağlantı listesi okunamadı. OmniRoute sürümünü kontrol edin.')
    report = Report()
    interval = 70
    try:
        limits = client.get('/api/usage/provider-limits')
        caches = limits.get('caches') if isinstance(limits.get('caches'), dict) else {}
        interval = number(limits.get('intervalMinutes')) or 70
    except SourceError:
        caches = {}
        report.notes.append('OmniRoute: kota önbelleğine erişilemedi.')
    report.accounts = omni_accounts(client.address, connections, caches, interval)
    if history:
        try:
            analytics(report, client.address, client.get('/api/usage/analytics?range=365d&includeFlatRateEstimates=true'))
        except SourceError:
            report.notes.append('OmniRoute geçmişi okunamadı; bağlantılar ayrı izleniyor.')
    return report


def whoami(address, token):
    """Check a token: returns {'ok', 'scope', 'name', 'connections', 'message'}."""
    client = OmniClient(address, token, timeout=6)
    info = {}
    try:
        info = client.get('/api/cli/whoami')
    except SourceError:
        info = {}
    connections = client.get('/api/providers').get('connections') or []
    return {'ok': True, 'scope': info.get('scope'), 'name': info.get('name'),
            'connections': len(connections) if isinstance(connections, list) else 0}


RANGES = {'today': '1d', '7d': '7d', '30d': '30d', '90d': '90d', '365d': '365d', 'all': 'all'}


def traffic(address, token, period='30d', first=None, last=None):
    """OmniRoute's own view of routed traffic: every client and account behind the router.

    Tokens here overlap with local CLI logs for sessions that were routed through
    OmniRoute, so the two are shown side by side and never added up.
    """
    client = OmniClient(address, token)
    if period in RANGES:
        query = f'range={RANGES[period]}'
    else:
        query = f'startDate={first}&endDate={last}'
    data = client.get(f'/api/usage/analytics?{query}&includeFlatRateEstimates=true')
    summary_in = data.get('summary') or {}

    def tokens(row):
        total = number(row.get('totalTokens'))
        if total is None:
            total = (number(row.get('promptTokens')) or 0) + (number(row.get('completionTokens')) or 0)
        return total

    def rows(name, key):
        out = []
        for row in data.get(name) or []:
            if isinstance(row, dict):
                out.append({'name': str(row.get(key) or '?'), 'provider': str(row.get('provider') or ''),
                            'requests': number(row.get('requests')) or 0, 'tokens': tokens(row),
                            'prompt': number(row.get('promptTokens')) or 0,
                            'completion': number(row.get('completionTokens')) or 0,
                            'cached': number(row.get('cachedInputTokens')) or 0,
                            'cost': number(row.get('cost')), 'latency_ms': number(row.get('avgLatencyMs')),
                            'last_used': row.get('lastUsed') if isinstance(row.get('lastUsed'), str) else None})
        return sorted(out, key=lambda item: item['tokens'], reverse=True)

    daily = [{'day': row.get('date'), 'tokens': tokens(row), 'requests': number(row.get('requests')) or 0,
              'cost': number(row.get('cost'))} for row in data.get('dailyTrend') or [] if isinstance(row, dict)]
    return {
        'address': client.address,
        'summary': {'requests': number(summary_in.get('totalRequests')) or 0,
                    'tokens': number(summary_in.get('totalTokens')) or 0,
                    'prompt': number(summary_in.get('promptTokens')) or 0,
                    'completion': number(summary_in.get('completionTokens')) or 0,
                    'cached': number(summary_in.get('cachedInputTokens')) or 0,
                    'cost': number(summary_in.get('totalCost')),
                    'success_rate': number(summary_in.get('successRatePct')),
                    'latency_ms': number(summary_in.get('avgLatencyMs')),
                    'fallbacks': number(summary_in.get('fallbackCount')) or 0,
                    'accounts': number(summary_in.get('uniqueAccounts')) or 0},
        'estimated': bool(data.get('includesFlatRateEstimates') or summary_in.get('estimated')),
        'models': rows('byModel', 'model'),
        'providers': rows('byProvider', 'provider'),
        'accounts': rows('byAccount', 'account'),
        'daily': [row for row in daily if row['day']],
    }


def combo_aliases(address, token, limit=500):
    """Map router aliases (combo names, requested ids) to the upstream model that served them.

    Clients log the name they asked for (an OmniRoute combo such as ``codex``); the
    router's call log knows which real model answered. The most frequent target wins.
    """
    client = OmniClient(address, token)
    data = client.get(f'/api/usage/call-logs?limit={int(limit)}&excludeTests=true', expected=None)
    entries = data if isinstance(data, list) else (data.get('logs') or data.get('items') or []) if isinstance(data, dict) else []
    counts = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        model = entry.get('model')
        if not isinstance(model, str) or not model:
            continue
        for alias in (entry.get('comboName'), entry.get('requestedModel')):
            if isinstance(alias, str) and alias and alias.lower() != model.lower():
                bucket = counts.setdefault(alias.lower(), {})
                bucket[model] = bucket.get(model, 0) + 1
    return {alias: max(models.items(), key=lambda kv: kv[1])[0] for alias, models in counts.items()}
