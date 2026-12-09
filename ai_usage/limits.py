"""Subscription limits read straight from Claude and ChatGPT (Codex), read-only.

The OAuth tokens that Claude Code and the Codex CLI already keep on disk are used to ask
each service for the current rate-limit windows. Tokens are never refreshed or written:
both CLIs rotate their refresh tokens, and a second writer could log the user out. When a
token has expired the caller falls back to the CLI itself (Codex app-server, Claude
status line bridge) or shows the last good values as stale.
"""

import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import net
from .model import Account, Window, digest, identity, number, timestamp

CLAUDE_USAGE_URL = 'https://api.anthropic.com/api/oauth/usage'
CODEX_USAGE_URL = 'https://chatgpt.com/backend-api/wham/usage'
TIMEOUT = 15
USER_AGENT = 'ai-usage/1.0'


class LimitError(Exception):
    """A known failure: ``code`` is shown to the user as a translated, actionable message."""

    def __init__(self, code, detail='', retry_after=None):
        super().__init__(code)
        self.code = code
        self.detail = detail
        self.retry_after = retry_after     # seconds the service asked us to wait, if it said


def retry_after(headers):
    """Seconds from a Retry-After header (a number or an HTTP date), or None."""
    value = headers.get('Retry-After') if headers is not None else None
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        from email.utils import parsedate_to_datetime
        try:
            seconds = parsedate_to_datetime(value).timestamp() - time.time()
        except (TypeError, ValueError, IndexError):
            return None
    return int(max(0, min(seconds, 86400)))


OPENER = net.opener()


def get_json(url, headers, limit=4_000_000):
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT, 'Accept': 'application/json', **headers})
    try:
        with OPENER.open(request, timeout=TIMEOUT) as response:
            body = response.read(limit + 1)
    except urllib.error.HTTPError as error:
        raise LimitError('http', str(error.code), retry_after(error.headers)) from None
    except ValueError:
        # http.client quotes an invalid header value (the token) in its message
        raise LimitError('bad_credentials') from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise LimitError('network', str(getattr(error, 'reason', error))) from None
    if len(body) > limit:
        raise LimitError('http', 'too large')
    try:
        data = json.loads(body)
    except ValueError:
        raise LimitError('http', 'invalid JSON') from None
    if not isinstance(data, dict):
        raise LimitError('http', 'unexpected response')
    return data


def jwt_claims(token):
    try:
        payload = token.split('.')[1]
        return json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
    except (IndexError, ValueError, AttributeError):
        return {}


def used_window(label, minutes, used, reset, kind, scope='', general=True):
    used = number(used)
    if used is None:
        return None
    return Window(label, minutes, max(0.0, min(100.0, 100 - used)), timestamp(reset), general=general,
                  kind=kind, scope=scope)


# Claude ------------------------------------------------------------------------------


def claude_credentials(profile):
    path = Path(profile) / '.credentials.json'
    raw = None
    try:
        raw = path.read_text(encoding='utf-8')
    except OSError:
        default = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude').expanduser()
        if sys.platform == 'darwin' and Path(profile).expanduser() == default:
            # Claude Code on macOS keeps the login in the Keychain, not in a file.
            try:
                result = subprocess.run(['security', 'find-generic-password', '-s', 'Claude Code-credentials', '-w'],
                                        capture_output=True, text=True, timeout=8)
                raw = result.stdout.strip() if result.returncode == 0 else None
            except (OSError, subprocess.SubprocessError):
                raw = None
    if not raw:
        raise LimitError('claude_no_login')
    try:
        oauth = json.loads(raw)['claudeAiOauth']
        oauth['accessToken']
        return oauth
    except (ValueError, KeyError, TypeError):
        raise LimitError('bad_credentials') from None


CLAUDE_PLANS = {'max': 'Max', 'pro': 'Pro', 'team': 'Team', 'enterprise': 'Enterprise', 'free': 'Free'}


def claude_plan(oauth):
    plan = str(oauth.get('subscriptionType') or '')
    tier = str(oauth.get('rateLimitTier') or '')
    name = CLAUDE_PLANS.get(plan.lower(), plan.capitalize())
    if name == 'Max' and '20x' in tier:
        name = 'Max 20x'
    elif name == 'Max' and '5x' in tier:
        name = 'Max 5x'
    return name


def parse_claude_usage(data):
    """Windows and extras from the /api/oauth/usage response."""
    windows = []
    for key, label, minutes, kind in (('five_hour', '5 saat', 300, 'session'), ('seven_day', 'Haftalık', 10080, 'weekly')):
        item = data.get(key) or {}
        used = item.get('utilization_precise', item.get('utilization'))
        window = used_window(label, minutes, used, item.get('resets_at'), kind)
        if window:
            windows.append(window)
    for key, model in (('seven_day_opus', 'Opus'), ('seven_day_sonnet', 'Sonnet')):
        item = data.get(key) or {}
        window = used_window(f'Haftalık · {model}', 10080, item.get('utilization_precise', item.get('utilization')),
                             item.get('resets_at'), 'scoped', model, general=False)
        if window:
            windows.append(window)
    scoped = {w.scope for w in windows if w.kind == 'scoped'}
    for limit in data.get('limits') or []:
        if not isinstance(limit, dict) or limit.get('kind') != 'weekly_scoped':
            continue
        scope = (limit.get('scope') or {})
        model = ((scope.get('model') or {}).get('display_name')) or ((scope.get('surface') or {}).get('display_name'))
        if not model or model in scoped:
            continue
        window = used_window(f'Haftalık · {model}', 10080, limit.get('percent_precise', limit.get('percent')),
                             limit.get('resets_at'), 'scoped', model, general=False)
        if window:
            windows.append(window)
            scoped.add(model)
    extras = {}
    breakdown = data.get('seven_day_breakdown') or {}
    rows = [{'key': row.get('key'), 'label': row.get('display_name') or row.get('key'),
             'share': number(row.get('percent')), 'of_limit': number(row.get('percent_of_limit'))}
            for row in breakdown.get('rows') or [] if isinstance(row, dict)]
    if rows:
        extras['breakdown'] = [row for row in rows if row['share'] is not None]
    extra = data.get('extra_usage') or {}
    if isinstance(extra, dict) and extra.get('is_enabled'):
        extras['extra_usage'] = {'used': number(extra.get('used_credits')), 'limit': number(extra.get('monthly_limit')),
                                 'percent': number(extra.get('utilization')), 'currency': extra.get('currency') or 'USD'}
    severities = {limit.get('kind'): limit.get('severity') for limit in data.get('limits') or [] if isinstance(limit, dict)}
    if any(value not in (None, 'normal') for value in severities.values()):
        extras['severity'] = {k: v for k, v in severities.items() if v}
    return windows, extras


def claude_account_info(profile):
    """Email, organisation and plan label from Claude Code's own config (not a credential)."""
    profile = Path(profile).expanduser()
    paths = [profile / '.claude.json']
    if profile == Path.home() / '.claude':
        paths.insert(0, Path.home() / '.claude.json')
    for path in paths:
        try:
            with open(path, encoding='utf-8') as handle:
                account = json.load(handle).get('oauthAccount')
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(account, dict) and account.get('emailAddress'):
            return account
    return {}


def claude_identity(profile):
    info = claude_account_info(profile)
    email, org = info.get('emailAddress') or '', info.get('organizationUuid') or ''
    return info, identity('claude', email, org)


def fetch_claude(profile):
    profile = Path(profile)
    oauth = claude_credentials(profile)
    expires = number(oauth.get('expiresAt'))
    if expires and expires / 1000 < time.time():
        raise LimitError('claude_expired')
    data = get_json(CLAUDE_USAGE_URL, {'Authorization': 'Bearer ' + oauth['accessToken'],
                                       'anthropic-beta': 'oauth-2025-04-20'})
    windows, extras = parse_claude_usage(data)
    plan = claude_plan(oauth)
    info, marker = claude_identity(profile)
    name = info.get('emailAddress') or (profile.name if profile.name != '.claude' else 'Claude Code')
    workspace = ' · '.join(filter(None, (info.get('organizationName') if info.get('organizationType') != 'claude_max' else '', plan)))
    return Account(digest('claude-direct', str(profile)), 'Claude', name, workspace, f'Yerel · {profile}',
                   int(time.time()), windows, identity=marker, agent='claude', plan=plan, extras=extras)


# Codex -------------------------------------------------------------------------------

CODEX_PLANS = {'prolite': 'Pro Lite', 'pro': 'Pro', 'plus': 'Plus', 'team': 'Team', 'business': 'Business',
               'enterprise': 'Enterprise', 'edu': 'Edu', 'free': 'Free', 'go': 'Go'}


def codex_auth(profile):
    try:
        auth = json.loads((Path(profile) / 'auth.json').read_text(encoding='utf-8'))
    except OSError:
        raise LimitError('codex_no_login') from None
    except ValueError:
        raise LimitError('bad_credentials') from None
    tokens = auth.get('tokens') if isinstance(auth, dict) else None
    if not isinstance(tokens, dict) or not tokens.get('access_token'):
        if isinstance(auth, dict) and auth.get('OPENAI_API_KEY'):
            raise LimitError('codex_api_key')
        raise LimitError('codex_no_login')
    return auth


def parse_codex_usage(data):
    windows = []
    limits = data.get('rate_limit') or {}
    for slot in ('primary_window', 'secondary_window'):
        item = limits.get(slot) or {}
        if item.get('used_percent') is None:
            continue
        seconds = number(item.get('limit_window_seconds')) or 0
        # classify by window length, not slot: the slots have moved before
        minutes = int(seconds // 60) if seconds else None
        kind = 'session' if seconds and seconds <= 6 * 3600 else 'weekly'
        label = '5 saat' if minutes == 300 else 'Haftalık' if minutes == 10080 else (f'{minutes} dk' if minutes else 'Süre bilinmiyor')
        reset = item.get('reset_at')
        if reset is None and number(item.get('reset_after_seconds')) is not None:
            reset = time.time() + item['reset_after_seconds']
        window = used_window(label, minutes, item.get('used_percent'), reset, kind, general=minutes in (300, 10080))
        if window:
            windows.append(window)
    for extra in data.get('additional_rate_limits') or []:
        if not isinstance(extra, dict):
            continue
        name = extra.get('limit_name') or extra.get('metered_feature') or extra.get('limit_id') or 'Ek limit'
        for slot in ('primary_window', 'secondary_window'):
            item = (extra.get('rate_limit') or {}).get(slot) or {}
            seconds = number(item.get('limit_window_seconds')) or 0
            window = used_window(name, int(seconds // 60) or None, item.get('used_percent'), item.get('reset_at'),
                                 'scoped', str(name), general=False)
            if window:
                windows.append(window)
    review = (data.get('code_review_rate_limit') or {}).get('primary_window') or {}
    window = used_window('Kod incelemesi', int((number(review.get('limit_window_seconds')) or 0) // 60) or None,
                         review.get('used_percent'), review.get('reset_at'), 'scoped', 'Code review', general=False)
    if window:
        windows.append(window)
    windows.sort(key=lambda w: (w.kind != 'session', w.kind != 'weekly'))
    extras = {}
    credits = data.get('credits') or {}
    if isinstance(credits, dict) and (credits.get('has_credits') or credits.get('unlimited')):
        extras['credits'] = {'balance': credits.get('balance'), 'unlimited': bool(credits.get('unlimited'))}
    if limits.get('limit_reached') or data.get('rate_limit_reached_type'):
        extras['limit_reached'] = data.get('rate_limit_reached_type') or True
    resets = (data.get('rate_limit_reset_credits') or {}).get('available_count')
    if number(resets):
        extras['reset_credits'] = resets
    return windows, extras


def fetch_codex(profile):
    profile = Path(profile)
    auth = codex_auth(profile)
    tokens = auth['tokens']
    claims = jwt_claims(tokens['access_token'])
    if number(claims.get('exp')) and claims['exp'] < time.time() + 30:
        raise LimitError('codex_expired')
    headers = {'Authorization': 'Bearer ' + tokens['access_token']}
    if tokens.get('account_id'):
        headers['ChatGPT-Account-Id'] = tokens['account_id']
    data = get_json(CODEX_USAGE_URL, headers)
    windows, extras = parse_codex_usage(data)
    id_claims = jwt_claims(tokens.get('id_token') or '')
    auth_info = id_claims.get('https://api.openai.com/auth') or {}
    plan = data.get('plan_type') or auth_info.get('chatgpt_plan_type') or ''
    plan = CODEX_PLANS.get(str(plan).lower(), str(plan).capitalize())
    email = data.get('email') or id_claims.get('email') or ''
    workspace = tokens.get('account_id') or auth_info.get('chatgpt_account_id') or ''
    account = Account(digest('codex-direct', str(profile), workspace), 'Codex', email or profile.name, plan,
                      f'Yerel · {profile}', int(time.time()), windows, identity=identity('codex', email, workspace),
                      agent='codex', plan=plan, extras=extras)
    return account


def iso_now():
    return datetime.now(timezone.utc).isoformat()
