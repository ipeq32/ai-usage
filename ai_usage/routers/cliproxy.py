"""CLIProxyAPI: the upstream accounts it routes through, with the quota their replies carried.

Checked against router-for-me/CLIProxyAPI @4b6f627:
- Port 8317 (config.example.yaml:L35); management base /v0/management
  (internal/api/server_management.go:L28-29).
- Auth: Authorization: Bearer <management key> or X-Management-Key; one admin key, no read-only
  key. Localhost still needs it, remote callers need allow-remote, and every failed attempt,
  an empty key included, counts: five ban the address for 30 minutes
  (internal/api/handlers/management/handler.go:L361-373, L418-499).
- GET /v0/management/auth-files (server_management.go:L180) without page parameters returns
  {observed_at, files[]} (internal/api/handlers/management/auth_files.go:L108-179). Each file has
  auth_index, provider, label, email, status, status_message, disabled, unavailable,
  next_retry_after, quota{observed_at, signals}, model_quotas{model: {observed_at, signals}}
  and, for Codex, id_token{chatgpt_account_id, plan_type} (auth_files.go:L677-790, L936-971,
  L1091-1121).
- Signals are passive: the quota headers of the last upstream reply, kept as strings under
  canonical header names, for claude and codex only (sdk/cliproxy/auth/types.go:L359-376;
  sdk/cliproxy/auth/quota_signals.go:L18-25, L119-245). Claude's
  Anthropic-Ratelimit-Unified-<claim>-Utilization is a 0-1 fraction with a -Reset epoch;
  Codex's X-Codex-[<limit>-]Primary|Secondary-Used-Percent is 0-100 with -Window-Minutes,
  -Reset-At (epoch) or -Reset-After-Seconds (sdk/cliproxy/auth/quota_signals_test.go:L68-100;
  internal/runtime/executor/helps/codex_quota_test.go:L12-60). The account snapshot and the
  per-model ones come from the same replies (sdk/cliproxy/auth/conductor_cooldown.go:L3052-3056),
  so a model's snapshot only adds limits the account's newest one lacks.
Never called: /usage-queue (each read deletes what it returns), /plugins/{id}/quota (a live
upstream fetch) and anything but this one GET. No traffic: built-in usage statistics were
removed upstream (README.md:L174-180).
"""

import re
import time

from . import Client, Router, SourceError, number
from ..model import Account, Report, digest, identity, timestamp
from ..omni import AGENTS, DISPLAY
from ..quota import balance, window

NAME = 'CLIProxyAPI'
BASE = '/v0/management'
MAX_AGE = 3600            # signals only move when traffic passes; older ones count as stale

CLAUDE = re.compile(r'anthropic-ratelimit-unified-(.+)-(utilization|reset)')
CODEX = re.compile(r'x-codex-(?:(.+)-)?(primary|secondary)-(used-percent|window-minutes|reset-at|reset-after-seconds)')


def _float(value):
    try:
        return number(float(value)) if isinstance(value, (str, int, float)) and not isinstance(value, bool) else None
    except (TypeError, ValueError):
        return None


def _signals(raw):
    return {str(key).strip().lower(): str(value) for key, value in raw.items()} if isinstance(raw, dict) else {}


def claude_windows(signals):
    claims = {}
    for key, value in signals.items():
        match = CLAUDE.fullmatch(key)
        if match:
            claims.setdefault(match.group(1), {})[match.group(2)] = _float(value)
    out = []
    for claim, fields in sorted(claims.items()):
        if claim == 'overage' or fields.get('utilization') is None:
            continue
        minutes = 300 if claim.startswith('5h') else 10080 if claim.startswith('7d') else None
        main = claim in ('5h', '7d')
        item = window(claim, minutes, fields.get('reset'), used=100 * fields['utilization'],
                      scope='' if main else claim, general=main)
        if item:
            out.append(item)
    return out


def codex_windows(signals, observed):
    limits = {}
    for key, value in signals.items():
        match = CODEX.fullmatch(key)
        if match:
            limits.setdefault((match.group(1) or '', match.group(2)), {})[match.group(3)] = _float(value)
    out = []
    for (space, slot), fields in sorted(limits.items()):
        if fields.get('used-percent') is None:
            continue
        minutes = int(fields['window-minutes']) if fields.get('window-minutes') else None
        reset = fields.get('reset-at')
        if reset is None and fields.get('reset-after-seconds') is not None and observed:
            reset = observed + fields['reset-after-seconds']
        scope = ''
        if space:
            scope = signals.get(f'x-codex-{space}-limit-name') or space.removeprefix('additional-')
        label = '5h' if minutes == 300 else '7d' if minutes == 10080 else slot
        item = window(f'{scope} {label}'.strip(), minutes, reset, used=fields['used-percent'], scope=scope,
                      general=not scope)
        if item:
            out.append(item)
    return out


def windows(provider, raw, observed):
    signals = _signals(raw)
    provider = provider.lower()
    found = claude_windows(signals) if provider == 'claude' else codex_windows(signals, observed) \
        if provider == 'codex' else []
    for item in found:
        item.seen = observed
    return found, signals


def _files(url, token):
    if not token:     # an empty key is a failed attempt too: never send one
        raise SourceError(f'{NAME}: yönetim anahtarı gerekiyor; boş anahtar da hatalı deneme sayılır.')
    client = Client(NAME, url, token)
    try:
        body = client.get(BASE + '/auth-files')
    except SourceError as error:
        if '(HTTP 401)' in str(error):
            raise SourceError(f'{NAME}: yönetim anahtarı reddedildi (HTTP 401); beş hatalı deneme bu adresi '
                              '30 dakika engeller, anahtarı düzeltmeden yeniden denemeyin.') from None
        if '(HTTP 403)' in str(error):
            raise SourceError(f'{NAME}: erişim reddedildi (HTTP 403): uzaktan yönetim kapalı (allow-remote), '
                              'yönetim anahtarı tanımlı değil ya da bu adres hatalı denemeler yüzünden '
                              '30 dakikalığına engellendi.') from None
        raise
    files = body.get('files') if isinstance(body, dict) else None
    if not isinstance(files, list):
        raise SourceError(f'{NAME}: beklenmeyen auth-files yanıtı; sürümü kontrol edin.')
    return client.address, [item for item in files if isinstance(item, dict)]


def account(address, item, now):
    provider = str(item.get('provider') or item.get('type') or '')
    key = str(item.get('auth_index') or item.get('id') or item.get('name') or '')
    email = str(item.get('email') or '')
    label = str(item.get('label') or item.get('name') or '')
    claims = item.get('id_token') if isinstance(item.get('id_token'), dict) else {}
    quota = item.get('quota') if isinstance(item.get('quota'), dict) else {}
    seen = timestamp(quota.get('observed_at'))
    found, signals = windows(provider, quota.get('signals'), seen)
    plan = str(signals.get('x-codex-plan-type') or claims.get('plan_type') or '')
    plan = plan.title() if plan.islower() else plan
    disabled = item.get('disabled') is True or item.get('status') == 'disabled'
    acct = Account(digest('cliproxy', address, key), DISPLAY.get(provider.lower(), provider or NAME),
                   email or label or key[:12], plan, f'CLIProxyAPI · {label or key[:8]}', None if disabled else seen,
                   identity=identity(provider.lower(), email, str(claims.get('chatgpt_account_id') or '')),
                   agent=AGENTS.get(provider.lower(), ''), plan=plan, max_age=MAX_AGE)
    acct.origin = 'router'
    acct.windows = found
    labels = {own.label for own in found}
    model_quotas = item.get('model_quotas') if isinstance(item.get('model_quotas'), dict) else {}
    for model, observation in sorted(model_quotas.items()):
        if not isinstance(observation, dict):
            continue
        observed = timestamp(observation.get('observed_at'))
        for extra in windows(provider, observation.get('signals'), observed)[0]:
            if extra.label not in labels:      # the account's own, newer snapshot wins
                labels.add(extra.label)
                extra.general, extra.scope = False, extra.scope or str(model)
                acct.windows.append(extra)
    if signals.get('x-codex-credits-has-credits') == 'true':
        balance(acct, 'Credits', signals.get('x-codex-credits-balance'), 'credits')
    if signals.get('x-codex-limit-reached') == 'true' or signals.get('anthropic-ratelimit-unified-status') == 'rejected':
        acct.extras['limit_reached'] = True
    retry = timestamp(item.get('next_retry_after'))
    if retry and retry > now:
        acct.extras['rate_limited_until'] = retry
    acct.stale = seen is not None and now - seen > MAX_AGE
    if disabled:
        acct.note = 'Hesap kapalı'
    elif item.get('status') == 'error' or item.get('unavailable') is True:
        acct.note = str(item.get('status_message') or 'Hesap şu an kullanılamıyor')[:200]
    elif not acct.windows:
        acct.note = 'Kota bilgisi yok (sinyaller yalnızca Claude ve Codex yanıtlarından gelir)'
    elif acct.stale:
        acct.note = 'CLIProxyAPI bu hesabın kotasını bir süredir görmedi; yalnızca trafik geçtikçe güncellenir'
    return acct


def limits(url, token):
    """One account per upstream credential, with the quota windows its last replies carried."""
    address, files = _files(url, token)
    now = int(time.time())
    return Report(accounts=[account(address, item, now) for item in files
                            if item.get('auth_index') or item.get('id') or item.get('name')])


def whoami(url, token):
    _, files = _files(url, token)
    kinds = {}
    for item in files:
        provider = str(item.get('provider') or item.get('type') or '?')
        kinds[provider] = kinds.get(provider, 0) + 1
    detail = ', '.join(f'{count} {provider}' for provider, count in sorted(kinds.items()))
    return f'{len(files)} accounts' + (f' ({detail})' if detail else '')


ROUTER = Router(
    kind='cliproxy', name=NAME, port=8317, whoami=whoami, traffic=None, limits=limits, admin=True, verified=False,
    token_hint='The management key (remote-management secret-key or MANAGEMENT_PASSWORD); it is the admin key, '
               'and five wrong keys ban this address for 30 minutes.',
    notes='Shows only accounts and the quota their last Claude or Codex replies carried, since CLIProxyAPI no longer '
          'keeps usage statistics.',
)
