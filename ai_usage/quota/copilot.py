"""GitHub Copilot: the GitHub token a Copilot editor plugin keeps on this machine, read-only.

Sources:
- Token file: ``${XDG_CONFIG_HOME:-~/.config}/github-copilot/hosts.json``, then ``apps.json``; the
  entry keyed ``github.com`` (or ``github.com:<app id>``), field ``oauth_token``. Read this way by
  CopilotChat.nvim@2b7da97d lua/CopilotChat/config/providers.lua:115-126,146-161 (not CodexBar).
- CodexBar @ fb5adb1a Sources/CodexBarCore/Providers/Copilot/CopilotUsageFetcher.swift:66-149,
  181-207,249-265: ``GET https://api.github.com/copilot_internal/user`` with ``Authorization:
  token <t>`` and the editor headers below; ``quota_reset_date`` may be date-only (UTC).
- CodexBar Sources/CodexBarCore/CopilotUsageModels.swift:15-130,300-435: ``quota_snapshots.
  {premium_interactions,chat}.{entitlement,remaining,percent_remaining,unlimited,overage_count}``;
  zero/zero snapshots are placeholders; free tier: ``monthly_quotas``/``limited_user_quotas``
  ``{chat,completions}`` (limited = remaining).
UNVERIFIED: whether current official Copilot clients still write these files (copilot.lua's
language server no longer uses apps.json) and how long their tokens live.
"""

import json
import math
import os

from . import MONTH, LimitError, Provider, Report, account, request_json, window

URL = 'https://api.github.com/copilot_internal/user'
HEADERS = {'Editor-Version': 'vscode/1.96.2', 'Editor-Plugin-Version': 'copilot-chat/0.26.7',
           'User-Agent': 'GitHubCopilotChat/0.26.7', 'X-Github-Api-Version': '2025-04-01'}
LIMIT = 1_000_000


def _config_home():
    value = os.environ.get('XDG_CONFIG_HOME', '')
    return value if os.path.isabs(value) else os.path.join(os.path.expanduser('~'), '.config')


def paths():
    base = os.path.join(_config_home(), 'github-copilot')
    return [os.path.join(base, 'hosts.json'), os.path.join(base, 'apps.json')]


def detect():
    return any(os.path.exists(path) for path in paths())


# credentials --------------------------------------------------------------------------


def _load_json(path):
    raw = data = None
    try:
        with open(path, 'rb') as handle:
            raw = handle.read(LIMIT + 1)
    except (FileNotFoundError, NotADirectoryError):
        pass
    except OSError:
        raw = b''
    if raw is None:
        raise LimitError('no_login')
    if len(raw) <= LIMIT:
        try:
            data = json.loads(raw)
        except ValueError:
            pass
    if not isinstance(data, dict):
        raise LimitError('bad_credentials')
    return data


def _login():
    """(token, GitHub user name) of the github.com entry; a GHE token never goes to api.github.com."""
    errors = []
    for path in paths():
        try:
            data = _load_json(path)
        except LimitError as error:
            errors.append(error.code)
            continue
        for key, entry in data.items():
            if not (key == 'github.com' or key.startswith('github.com:')) or not isinstance(entry, dict):
                continue
            token, user = entry.get('oauth_token'), entry.get('user')
            if isinstance(token, str) and token.strip():
                return token.strip(), user.strip() if isinstance(user, str) else ''
        errors.append('no_login')
    raise LimitError(next((code for code in errors if code != 'no_login'), 'no_login'))


# usage --------------------------------------------------------------------------------


def _dict(value):
    return value if isinstance(value, dict) else {}


def _real(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _snapshot_left(item, token_billing=False):
    """Percent left of one quota snapshot, or None for unlimited, placeholder or unusable ones."""
    item = _dict(item)
    if not item or item.get('unlimited') is True:
        return None
    entitlement, remaining = _real(item.get('entitlement')), _real(item.get('remaining'))
    percent = _real(item.get('percent_remaining'))
    if entitlement == 0 and remaining == 0:
        return None
    if percent is None and entitlement and entitlement > 0 and remaining is not None:
        percent = 100 * remaining / entitlement
    if percent is None:
        return None
    # token billing can keep a full legacy quota after overage: no usable number then
    if (token_billing and (_real(item.get('overage_count')) or 0) > 0 and percent == 100
            and _real(item.get('credits_used')) == 0):
        return None
    return max(0.0, min(100.0, percent))


def _counts_left(monthly, limited):
    monthly, limited = _real(monthly), _real(limited)
    if not monthly or monthly <= 0 or limited is None:
        return None
    return max(0.0, min(100.0, 100 * max(0.0, limited) / monthly))


def _reset(value):
    if isinstance(value, str) and len(value.strip()) == 10:
        return value.strip() + 'T00:00:00+00:00'      # a bare date is UTC midnight
    return value


def parse_usage(data):
    snapshots = _dict(data.get('quota_snapshots'))
    monthly, limited = _dict(data.get('monthly_quotas')), _dict(data.get('limited_user_quotas'))
    reset = _reset(data.get('quota_reset_date'))
    token_billing = data.get('token_based_billing') is True
    windows = []
    for key, label, count_key, count_label in (('premium_interactions', 'Premium', 'completions', 'Tamamlama'),
                                               ('chat', 'Sohbet', 'chat', 'Sohbet')):
        left = _snapshot_left(snapshots.get(key), token_billing and key == 'premium_interactions')
        if left is None:
            left, label = _counts_left(monthly.get(count_key), limited.get(count_key)), count_label
        item = window(f'Aylık · {label}', MONTH, reset, left=left, scope=label)
        if item:
            windows.append(item)
    return windows


def _plan(data):
    plan = data.get('copilot_plan')
    return plan.replace('_', ' ').strip().capitalize() if isinstance(plan, str) else ''


def _read():
    token, user = _login()
    if not all(32 < ord(char) < 127 for char in token):
        raise LimitError('bad_credentials')
    data = request_json(PROVIDER, 'GET', URL, {'Authorization': 'token ' + token, **HEADERS})
    data = _dict(data)
    row = account(PROVIDER, name=user, plan=_plan(data), key_parts=(user,) if user else ())
    row.windows = parse_usage(data)
    if data.get('access_type_sku') == 'subscription_ended':
        row.note = 'Copilot aboneliği sona ermiş.'
    return Report(accounts=[row])


def read(options=None):
    try:
        return _read()
    except LimitError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, IndexError, ArithmeticError, OSError):
        pass
    raise LimitError('http', 'unexpected response')


PROVIDER = Provider(
    id='copilot', name='GitHub Copilot', kind='local', hosts=('api.github.com',), read=read, detect=detect,
    key_hint='Reads the GitHub token a Copilot editor plugin saved in github-copilot/hosts.json or apps.json.',
    verified=False,
    notes=('Monthly premium-request and chat quotas from the internal copilot_internal/user endpoint. '
           'Only the github.com entry is used; whether current Copilot plugins still write these files '
           'is unverified.'),
)
