"""Gemini CLI: the Google OAuth login gemini-cli keeps on this machine, read-only.

Sources:
- google-gemini/gemini-cli @ 47337ee1 packages/core: utils/paths.ts:22-28 (``$GEMINI_CLI_HOME`` replaces
  the home), config/storage.ts:55-60,255-257 (``<home>/.gemini/oauth_creds.json``),
  code_assist/oauth2.ts:143-151,828-891 (the CLI rewrites that file when it refreshes; this reader
  never refreshes), code_assist/server.ts:73-74,267-298,367-374 and types.ts:82-88,250-265
  (``v1internal:loadCodeAssist`` / ``retrieveUserQuota``, ``buckets[].{modelId,remainingFraction,
  resetTime}``). An encrypted store (``GEMINI_FORCE_ENCRYPTED_FILE_STORAGE``) is not read.
- CodexBar @ fb5adb1a Sources/CodexBarCore/Providers/Gemini/GeminiStatusProbe.swift: 189-194
  endpoints; 223-251 skip ``security.auth.selectedType`` ``gemini-api-key``/``vertex-ai``; 886-947
  ``access_token``, ``expiry_date`` (ms), ``id_token`` claims ``email``/``hd``; 454-470 loadCodeAssist
  body; 339-356 quota body ``{"project": id}``; 956-998 lowest fraction per model (CodexBar assumes a
  24 h window); 1233-1263,1271-1378 plan and the ``UNSUPPORTED_CLIENT`` consumer shutdown;
  GeminiConsumerTierMigration.swift:3-8. CodexBar's refresh and project discovery are not copied.
UNVERIFIED: the access token lifetime (about 1 h) and the quota window length.
"""

import json
import math
import os
import time

from ..limits import jwt_claims
from . import LimitError, Provider, Report, account, request_json, window

BASE = 'https://cloudcode-pa.googleapis.com/v1internal'
LOAD_BODY = {'metadata': {'ideType': 'GEMINI_CLI', 'pluginType': 'GEMINI'}}
SKIPPED_AUTH = ('gemini-api-key', 'api-key', 'vertex-ai')
TIERS = {'standard-tier': 'Paid', 'legacy-tier': 'Legacy'}
LIMIT = 1_000_000
DAY = 1440


def gemini_dir():
    home = os.environ.get('GEMINI_CLI_HOME', '') or os.path.expanduser('~')
    return os.path.join(home, '.gemini')


def credentials_path():
    return os.path.join(gemini_dir(), 'oauth_creds.json')


def detect():
    return os.path.exists(credentials_path())


# credentials --------------------------------------------------------------------------


def _load_json(path, missing='no_login'):
    raw = data = None
    try:
        with open(path, 'rb') as handle:
            raw = handle.read(LIMIT + 1)
    except (FileNotFoundError, NotADirectoryError):
        pass
    except OSError:
        raw = b''
    if raw is None:
        raise LimitError(missing)
    if len(raw) <= LIMIT:
        try:
            data = json.loads(raw)
        except ValueError:
            pass
    if not isinstance(data, dict):
        raise LimitError('bad_credentials')
    return data


def selected_auth():
    """The auth type picked in settings.json, '' when unknown (settings may hold comments)."""
    try:
        settings = _load_json(os.path.join(gemini_dir(), 'settings.json'))
    except LimitError:
        return ''
    auth = settings.get('security') if isinstance(settings.get('security'), dict) else {}
    auth = auth.get('auth') if isinstance(auth.get('auth'), dict) else {}
    value = auth.get('selectedType')
    return value if isinstance(value, str) else ''


def _login():
    """(access token, e-mail, hosted domain)."""
    if selected_auth() in SKIPPED_AUTH:
        raise LimitError('unsupported', 'api key login')
    stored = _load_json(credentials_path())
    token = stored.get('access_token')
    if not isinstance(token, str) or not token.strip():
        raise LimitError('no_login')
    expiry = stored.get('expiry_date')
    if not isinstance(expiry, bool) and isinstance(expiry, (int, float)) and math.isfinite(expiry) \
            and expiry / 1000 <= time.time() + 60:
        raise LimitError('expired')
    claims = jwt_claims(stored.get('id_token')) if isinstance(stored.get('id_token'), str) else {}
    claims = claims if isinstance(claims, dict) else {}
    email, domain = claims.get('email'), claims.get('hd')
    return (token.strip(), email.strip() if isinstance(email, str) else '',
            domain.strip() if isinstance(domain, str) else '')


# usage --------------------------------------------------------------------------------


def _dict(value):
    return value if isinstance(value, dict) else {}


def _unsupported_client(status, domain):
    """Google's June 2026 consumer shutdown: 200, no currentTier, UNSUPPORTED_CLIENT listed."""
    if _dict(status.get('paidTier')).get('name') or domain:
        return False
    for tier in status.get('ineligibleTiers') or []:
        for text in (_dict(tier).get('reasonCode'), _dict(tier).get('reasonMessage')):
            if isinstance(text, str) and ('unsupported_client' in text.lower() or 'ineligibletiererror' in text.lower()):
                return True
    return False


def project_id(status):
    project = status.get('cloudaicompanionProject')
    if isinstance(project, dict):
        project = project.get('id') or project.get('projectId')
    return project.strip() if isinstance(project, str) and project.strip() else None


def plan_name(status, domain):
    paid = _dict(status.get('paidTier')).get('name')
    if isinstance(paid, str) and paid.strip():
        return paid.strip()
    tier = _dict(status.get('currentTier')).get('id')
    if tier == 'free-tier':
        return 'Workspace' if domain else 'Free'
    return TIERS.get(tier, '')


def parse_quota(data):
    """The lowest remaining fraction per model, as a daily window each."""
    lowest = {}
    for bucket in data.get('buckets') or []:
        bucket = _dict(bucket)
        model, fraction = bucket.get('modelId'), bucket.get('remainingFraction')
        if (not isinstance(model, str) or not model or isinstance(fraction, bool)
                or not isinstance(fraction, (int, float)) or not math.isfinite(fraction)):
            continue
        if model not in lowest or fraction < lowest[model][0]:
            lowest[model] = (fraction, bucket.get('resetTime'))
    windows = []
    for model, (fraction, reset) in sorted(lowest.items()):
        item = window(f'Günlük · {model}', DAY, reset, left=100 * max(0.0, min(1.0, fraction)), scope=model)
        if item:
            windows.append(item)
    return windows


def _read():
    token, email, domain = _login()
    if not all(32 < ord(char) < 127 for char in token):
        raise LimitError('bad_credentials')
    headers = {'Authorization': 'Bearer ' + token}
    try:
        status = _dict(request_json(PROVIDER, 'POST', BASE + ':loadCodeAssist', headers, body=LOAD_BODY))
    except LimitError as error:
        if error.code != 'http':
            raise
        status = {}                     # optional in CodexBar: the quota call still works without it
    if not _dict(status.get('currentTier')).get('id') and _unsupported_client(status, domain):
        raise LimitError('unsupported', 'consumer account')
    project = project_id(status)
    data = request_json(PROVIDER, 'POST', BASE + ':retrieveUserQuota', headers,
                        body={'project': project} if project else {})
    if not isinstance(data, dict):
        raise LimitError('http', 'unexpected response')
    row = account(PROVIDER, name=email, plan=plan_name(status, domain), key_parts=(email,) if email else ())
    row.windows = parse_quota(data)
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
    id='gemini_cli', name='Gemini CLI', kind='local', hosts=('cloudcode-pa.googleapis.com',), read=read,
    detect=detect,
    key_hint="Reads the Google login gemini-cli saved in ~/.gemini/oauth_creds.json.",
    verified=False,
    notes=('Google ended Gemini CLI OAuth for individual (personal, AI Pro and Ultra) accounts in June 2026, '
           'so this mainly serves Workspace and Code Assist Standard/Enterprise accounts. Per-model daily '
           'quotas; the access token lasts about an hour and is never refreshed, so values appear only '
           'while gemini-cli has renewed it recently. API-key and Vertex AI setups are skipped.'),
)
