"""ClinePass (Cline subscription) 5-hour, weekly and monthly limits, read with a Cline API key.

CodexBar d4cbf1187d37fa947095c7ae920ceca71081dca0:
  Sources/CodexBarCore/Resources/Plugins/clinepass.js
    :26-27,:36   GET https://api.cline.bot/api/v1/users/me/plan/usage-limits, "Authorization: Bearer <key>"
    :69-82       {success: true, data: {limits: [...]}}; success must be true and limits an array
    :85-99       limits[].type five_hour / weekly / monthly (other types are skipped)
    :100-125     percentUsed (number, the USED share 0-100, clamped) and resetsAt (ISO 8601 string or null)
  Sources/CodexBarCore/Providers/ClinePass/ClinePassProviderDescriptor.swift:16,:23-27  a pasted "ClinePass API key";
    the subscription page is app.cline.bot/dashboard/subscription
  Tests/CodexBarTests/ClinePassPluginTests.swift:47-50,:83-87  fixtures with the three types, "experimental_pool"
    ignored, resetsAt null
UNVERIFIED: not in Cline's public docs or in the cline/cline client (271201e0, which reads /api/v1/users/me and
/users/{id}/balance with the account login, not with an API key); CodexBar is the only source. "monthly" is taken
as a 30-day window as in CodexBar (:88). A reply with "success": false is shown as "unexpected response"
(CodexBar :69-74 treats it as a parse failure too), not as a rejected key.
"""

from . import MONTH, Provider, Report, account, bearer, request_json, window
from ._platforms import clamp_percent, finite, iso_utc, obj, unexpected

URL = 'https://api.cline.bot/api/v1/users/me/plan/usage-limits'
TYPES = {'five_hour': ('5 saat', 300), 'weekly': ('Haftalık', 10080), 'monthly': ('Aylık', MONTH)}


def read(secret, options):
    options = options or {}
    root = obj(request_json(PROVIDER, 'GET', URL, bearer((secret or '').strip())))
    if root.get('success') is not True:
        raise unexpected()
    limits = obj(root.get('data')).get('limits')
    if not isinstance(limits, list):
        raise unexpected()
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    seen = set()
    for raw in limits:
        if not isinstance(raw, dict) or not isinstance(raw.get('type'), str):
            raise unexpected()
        if raw['type'] not in TYPES or raw['type'] in seen:
            continue
        used = finite(raw.get('percentUsed'))
        reset = raw.get('resetsAt')
        if used is None or (reset is not None and not isinstance(reset, str)):
            raise unexpected()
        label, minutes = TYPES[raw['type']]
        item = window(label, minutes, iso_utc(reset), used=clamp_percent(used))
        if item is not None:
            seen.add(raw['type'])
            row.windows.append(item)
    if not row.windows:
        row.note = 'Kota bildirilmedi.'
    row.plan = 'ClinePass'
    return Report([row])


PROVIDER = Provider(
    id='clinepass', name='ClinePass', kind='key', hosts=('api.cline.bot',), read=read,
    key_hint='Paste a Cline API key from the account that has the ClinePass subscription (cline.bot).',
    verified=False,
    notes='ClinePass 5-hour, weekly and monthly usage limits. Source: CodexBar only; not in Cline\'s public docs.')
