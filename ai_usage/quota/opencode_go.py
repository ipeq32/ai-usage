"""OpenCode Go subscription limits (5-hour, weekly, monthly), read with an OpenCode Console API key.

Vendor docs, in the opencode repository (github.com/sst/opencode f25839ca40facfabc22193ae335c710538ac42d3), served
at https://opencode.ai/docs/console/go (read 2026-12-11):
  services/site/src/docs/content/console/go.mdx:192-198  the 5-hour limit (20% of the monthly allowance), the weekly
                                                          limit (resets Monday 00:00 UTC), the monthly allowance
  services/site/src/docs/content/console/go.mdx:336-372  GET https://opencode.ai/inference/go/v1/usage,
      "Authorization: Bearer <token>", "Use the same key you use for Go" (a personal or service-account key);
      {"usage": {"rolling": {"status": "ok", "percent": 30, "resetsAt": "2026-11-21T15:00:00.000Z"},
                 "weekly": {...}, "monthly": {...}}}; status "ok" or "rate-limited"; percent = used, a whole
      number 0-100; resetsAt ISO 8601. HTTP 401 without a valid key; HTTP 403 for keys Go does not cover
      ({"type": "error", "error": {"type": "EntitlementError", ...}}).
  services/site/src/docs/content/console/api/index.mdx:23-38  keys are "oc_sk_..." bearer tokens, created under
      Account > Personal API keys (or Settings > Service accounts)
CodexBar d4cbf1187d37fa947095c7ae920ceca71081dca0, Sources/CodexBarCore/Providers/OpenCodeGo/OpenCodeGoUsageFetcher.swift:
  :34,:183-215,:578-603 the same {usage: {rolling, weekly, monthly}} shape on the older /zen/go/v1/usage path; the
  documented /inference/go/v1/usage path is used here.
request_json reports every 403 as 'bad_credentials' and drops the body, so a 403 is shown as "no Go subscription"
(the documented meaning), never parsed.
Not covered: the pay-as-you-go Console (Zen) balance; it is shown only in the web console (billing.mdx:48-53).
"""

from . import MONTH, LimitError, Provider, Report, account, bearer, request_json, window
from ._platforms import clamp_percent, finite, iso_utc, obj, unexpected

URL = 'https://opencode.ai/inference/go/v1/usage'
METERS = (('rolling', '5 saat', 300), ('weekly', 'Haftalık', 10080), ('monthly', 'Aylık', MONTH))


def read(secret, options):
    options = options or {}
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    try:
        root = request_json(PROVIDER, 'GET', URL, bearer((secret or '').strip()))
    except LimitError as error:
        if error.code == 'bad_credentials' and error.detail == '403':
            row.note = 'Bu anahtar OpenCode Go kapsamında değil (etkin Go aboneliği yok).'
            return Report([row])
        raise
    usage = obj(obj(root).get('usage'))
    limited = []
    for key, label, minutes in METERS:
        meter = usage.get(key)
        if meter is None and key != 'rolling':
            continue
        if not isinstance(meter, dict):
            raise unexpected()
        percent = finite(meter.get('percent'))
        if percent is None:
            raise unexpected()
        item = window(label, minutes, iso_utc(meter.get('resetsAt')), used=clamp_percent(percent))
        if item is not None:
            row.windows.append(item)
        if meter.get('status') == 'rate-limited':
            limited.append(label.lower())
    if limited:
        row.note = 'Sınıra ulaşıldı: ' + ', '.join(limited) + '.'
    row.plan = 'OpenCode Go'
    return Report([row])


PROVIDER = Provider(
    id='opencode_go', name='OpenCode Go', kind='key', hosts=('opencode.ai',), read=read,
    key_hint='Create a personal API key (oc_sk_...) in the OpenCode Console under Account, Personal API keys.',
    verified=False,
    notes='OpenCode Go 5-hour, weekly and monthly limits. A key that Go does not cover (HTTP 403) is shown as '
          'having no Go subscription. The pay-as-you-go Console balance has no API and is not read.')
