"""DevPass (LLM Gateway coding plan) credits, read with an LLM Gateway API key.

CodexBar d4cbf1187d37fa947095c7ae920ceca71081dca0:
  Sources/CodexBarCore/Resources/Plugins/devpass.js
    :32-33,:37   GET https://api.llmgateway.io/v1/key, "Authorization: Bearer <key>"
    :38-40       401: key rejected or inactive; 403: needs a regular gateway API key
    :58-66       data.devPlan in none / lite / pro / max; money fields are decimal strings (USD)
    :67-79       data.usage (all-time key usage) and data.limit (key spending limit, or null); devPlan "none" =
                 pay as you go
    :80-95       devPlanCreditsUsed / devPlanCreditsLimit / devPlanCreditsRemaining (the plan cycle, no reset
                 given) and devPlanPremiumCreditsUsed / devPlanPremiumWeeklyLimit with devPlanPremiumWeekResetsAt
                 (ISO 8601 or null): a weekly premium-model limit
  Sources/CodexBarCore/Providers/DevPass/DevPassProviderDescriptor.swift:10,:17-21  "Regular LLM Gateway API key",
    dashboard devpass.llmgateway.io/dashboard
  Tests/CodexBarTests/DevPassPluginTests.swift:9-14  "Public /v1/key example" fixture
Server source (checked by the lead): theopenco/llmgateway @ 4d5a6ee apps/gateway/src/app.ts:411 mounts
  GET /v1/key; apps/gateway/src/key/key.ts:23-60 schema and :168-183 answer carry every field read here
  (label, usage, limit, devPlan, devPlanCredits{Used,Limit,Remaining}, devPlanPremium{WeeklyLimit,CreditsUsed,
  WeekResetsAt}). Not read yet: the daily pacing window devPlanDaily{Limit,CreditsUsed} / devPlanDayResetsAt.
UNVERIFIED: the cycle length of the plan credits is not given, so that window has none.
"""

from . import Provider, Report, account, balance, bearer, fraction_window, request_json
from ._platforms import finite, iso_utc, obj, unexpected

URL = 'https://api.llmgateway.io/v1/key'
PLANS = {'none': '', 'lite': 'DevPass Lite', 'pro': 'DevPass Pro', 'max': 'DevPass Max'}


def _money(data, key, optional=False):
    value = data.get(key)
    if value is None and optional:
        return None
    amount = finite(value, strings=True) if isinstance(value, str) else None
    if amount is None or amount < 0:
        raise unexpected()
    return amount


def read(secret, options):
    options = options or {}
    data = obj(obj(request_json(PROVIDER, 'GET', URL, bearer((secret or '').strip()))).get('data'))
    plan = data.get('devPlan')
    if plan not in PLANS:
        raise unexpected()
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    row.plan = PLANS[plan] or 'Kullandıkça öde'
    key_used, key_cap = _money(data, 'usage'), _money(data, 'limit', optional=True)
    if plan != 'none':
        used, cap = _money(data, 'devPlanCreditsUsed'), _money(data, 'devPlanCreditsLimit')
        left = _money(data, 'devPlanCreditsRemaining')
        weekly_used, weekly_cap = _money(data, 'devPlanPremiumCreditsUsed'), _money(data, 'devPlanPremiumWeeklyLimit')
        reset = data.get('devPlanPremiumWeekResetsAt')
        if reset is not None and iso_utc(reset) is None:
            raise unexpected()
        cycle = fraction_window('Plan kredisi (dönem)', None, used, cap) if cap > 0 else None
        if cycle is not None:
            row.windows.append(cycle)
        premium = fraction_window('Premium modeller', 10080, weekly_used, weekly_cap, iso_utc(reset)) \
            if weekly_cap > 0 else None
        if premium is not None:
            premium.general, premium.kind, premium.scope = False, 'scoped', 'Premium modeller'
            row.windows.append(premium)
        balance(row, 'Plan kredisi kalan', left, 'USD')
    if key_cap is not None and key_cap > 0:
        balance(row, 'Anahtar limitinden kalan', max(0.0, key_cap - key_used), 'USD')
    row.extras['spend'] = [{'label': 'Anahtar (tüm zamanlar)', 'amount': round(key_used, 4), 'unit': 'USD'}]
    return Report([row])


PROVIDER = Provider(
    id='devpass', name='DevPass', kind='key', hosts=('api.llmgateway.io',), read=read,
    key_hint='Create a regular LLM Gateway API key in the DevPass dashboard (devpass.llmgateway.io).',
    verified=False,
    notes='DevPass plan credits for the current cycle, the weekly premium-model limit and the key\'s all-time spend, '
          'in USD. Source: CodexBar only.')
