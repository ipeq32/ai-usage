"""Mistral organization budgets (API and Vibe) for the current billing month, read with an API key.

Vendor docs, read 2026-12-11:
  https://docs.mistral.ai/llms/api/endpoint/beta/billing/llms.txt (the "Beta Billing" reference)
      GET https://api.mistral.ai/v1/billing/budget: "Return the organization's API and Vibe budgets for the current
      billing period. Requires the see_org_inference_usage permission." Example {api_budget{initial_budget,
      reset_at, usage_percentage}, vibe_budget{...}} with the numbers as strings ("300", "42.5").
      GET /v1/billing/subscription: "Return the organization's plan and whether pay-as-you-go is enabled" ->
      plan_name (FREE, INDIVIDUAL, EDU, TEAM), enterprise, payg_enabled, vibe_payg_enabled.
  https://docs.mistral.ai/openapi.yaml (paths /v1/billing/budget and /v1/billing/subscription, schemas
      BudgetDetail and GetBudgetResponse, securitySchemes.DashboardContextAuth)
      security DashboardContextAuth = apiKey in header x-api-key, "Public API key. The gateway validates the key
      and forwards authenticated user context to the dashboard." BudgetDetail: usage_percentage (number, 0-100,
      "consumed"), initial_budget (number, in the budget currency), currency (ISO 4217 or null), reset_at
      (date-time, "start of the next period"), payg_enabled; required usage_percentage, initial_budget, reset_at.
      GetBudgetResponse requires only vibe_budget.
  https://docs.mistral.ai/llms/admin/identity-access/roles-permissions/llms.txt
      the Billing (billing_manager) and Admin roles cover "usage reports".
Not used: the Admin API (/v1/admin/usage, spend-limit): Enterprise plans only, with an admin key.
The key goes in x-api-key (the spec) and also as Authorization: Bearer, which the rendered curl example sends next
to a placeholder header named after the security scheme; both go to the same pinned host.
UNVERIFIED: which of the two headers the gateway reads; which role carries see_org_inference_usage (Billing manager or Admin is assumed); that a workspace
API key passes the x-api-key gateway (the spec says "Public API key"); that the period is a calendar month.
"""

from . import MONTH, LimitError, Provider, Report, account, balance, request_json, timestamp, window
from . import _spend

BASE = 'https://api.mistral.ai/v1/billing'
BUDGETS = (('api_budget', 'API bütçesi'), ('vibe_budget', 'Vibe bütçesi'))


def _budget(raw):
    """(used %, initial amount, currency, reset) or None when the entry is absent; a broken entry raises."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise LimitError('http', 'unexpected response')
    used, initial = _spend.money(raw.get('usage_percentage')), _spend.money(raw.get('initial_budget'))
    if used is None or initial is None or used < 0 or initial < 0:
        raise LimitError('http', 'unexpected response')
    currency = raw.get('currency')
    currency = currency.strip().upper() if isinstance(currency, str) and len(currency.strip()) == 3 else ''
    return min(100.0, used), initial, currency, timestamp(raw.get('reset_at'))


def read(secret, options):
    options = options or {}
    headers = _spend.key_header('x-api-key', secret)
    headers['Authorization'] = 'Bearer ' + headers['x-api-key']      # the rendered example sends this too
    answer = request_json(PROVIDER, 'GET', f'{BASE}/budget', headers)
    if not isinstance(answer, dict):
        raise LimitError('http', 'unexpected response')
    budgets = [(label, _budget(answer.get(key))) for key, label in BUDGETS]
    if not any(found for _, found in budgets):
        raise LimitError('http', 'unexpected response')
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    for label, found in budgets:
        if not found or found[1] <= 0:
            continue                                    # no budget of this kind on the plan
        used, initial, currency, reset = found
        item = window(label, MONTH, reset, used=used)
        if item is not None:
            row.windows.append(item)
        if currency:
            balance(row, label + 'nden kalan', initial * (100 - used) / 100, currency)
    if not row.windows:
        row.note = 'Bu planda aylık bütçe yok.'

    try:
        plan = request_json(PROVIDER, 'GET', f'{BASE}/subscription', headers, timeout=5)
    except LimitError:
        plan = None                                     # the plan name is optional
    name = plan.get('plan_name') if isinstance(plan, dict) else None
    if isinstance(name, str) and name.strip():
        row.plan = name.strip().title()
    return Report([row])


PROVIDER = Provider(
    id='mistral', name='Mistral', kind='key', hosts=('api.mistral.ai',), read=read,
    key_hint='Create an API key in Mistral Studio (your profile, API keys) or at admin.mistral.ai under API, API Keys; '
             "its owner needs a role that can see the organization's usage (Billing manager or Admin).",
    verified=False,
    notes="Monthly API and Vibe budget used (%) with the amount left, from the beta billing API; the plan name. "
          'Needs a key whose owner may see organization usage.')
