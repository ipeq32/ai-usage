"""DeepInfra account balance and this month's spend, read with an API key.

Vendor docs (read 2026-12-11):
  https://docs.deepinfra.com/api-reference/billing/get-checklist
    GET https://api.deepinfra.com/payment/checklist, bearer; "When called with an API key, the key needs the
    billing:read scope". Checklist: stripe_balance (number, required) "Negative value indicates funds
    ready-to-spend. Positive value indicates money owed"; recent (number, required) "usage since most recent
    invoice"; limit (number or null, required); suspended (bool); suspend_reason (enum or null: balance,
    payment-method, overdue-invoices, limit-reached, admin, bad-cc, missing-address); scoped_credits[]
    {name, granted_cents, remaining_cents, expires_ts, expired, ...} in cents.
  https://docs.deepinfra.com/api-reference/billing/usage
    GET https://api.deepinfra.com/payment/usage?from=..., "from" in "YYYY.MM, current(-N), unix_timestamp"
    format; months[] {period "YYYY.MM", total_cost (integer) "total cost for all items in cents", ...}.
CodexBar d4cbf1187d37fa947095c7ae920ceca71081dca0, Sources/CodexBarCore/Resources/Plugins/deepinfra.js:
  :37-38      the two GETs (it adds ?compute_owed=true to the checklist; not documented, not sent here)
  :47-48      net balance = stripe_balance + max(0, recent): positive is owed, negative is available
  :58-59      checklist amounts are USD; this month's spend = the last months[] total_cost / 100
  :76-79      limit > 0 is a spending cap compared with recent
UNVERIFIED: the docs give no unit for stripe_balance, recent and limit (USD per CodexBar), and do not say how long
the "recent" period is (since the last invoice); the cap is shown without a window length.
"""

from . import LimitError, Provider, Report, account, balance, bearer, fraction_window, request_json
from ._platforms import finite, obj, unexpected

BASE = 'https://api.deepinfra.com/payment'
SUSPEND_REASONS = {
    'balance': 'bakiye', 'payment-method': 'ödeme yöntemi', 'overdue-invoices': 'gecikmiş fatura',
    'limit-reached': 'limit doldu', 'admin': 'yönetici', 'bad-cc': 'kart sorunu', 'missing-address': 'adres eksik',
}


def _month_spend(usage):
    months = usage.get('months') if isinstance(usage, dict) else None
    if not isinstance(months, list) or not months or not isinstance(months[-1], dict):
        return None
    cents = months[-1].get('total_cost')
    cents = finite(cents)
    return cents / 100 if cents is not None and cents >= 0 else None


def read(secret, options):
    options = options or {}
    headers = bearer((secret or '').strip())
    checklist = obj(request_json(PROVIDER, 'GET', f'{BASE}/checklist', headers))
    stripe, recent = finite(checklist.get('stripe_balance')), finite(checklist.get('recent'))
    if stripe is None or recent is None:
        raise unexpected()
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    net = stripe + max(0.0, recent)
    if net <= 0:
        balance(row, 'Kullanılabilir bakiye', -net, 'USD')
    else:
        balance(row, 'Ödenecek tutar', net, 'USD')
    cap = finite(checklist.get('limit'))
    if cap and cap > 0:
        item = fraction_window('Harcama limiti (fatura dönemi)', None, max(0.0, recent), cap)
        if item is not None:
            item.kind, item.scope = '', 'Hesap'
            row.windows.append(item)
    credits = checklist.get('scoped_credits')
    if isinstance(credits, list):
        left = [finite(item.get('remaining_cents')) for item in credits
                if isinstance(item, dict) and item.get('expired') is not True]
        left = [cents for cents in left if cents is not None and cents > 0]
        if left:
            balance(row, 'Promosyon kredisi', sum(left) / 100, 'USD')
    if checklist.get('suspended') is True:
        reason = SUSPEND_REASONS.get(checklist.get('suspend_reason'))
        row.note = 'Hesap askıya alındı' + (f' ({reason}).' if reason else '.')

    try:
        usage = request_json(PROVIDER, 'GET', f'{BASE}/usage?from=current', headers)
    except LimitError:           # optional: the balance above stands on its own
        usage = None
    spent = _month_spend(usage)
    if spent is not None:
        row.extras['spend'] = [{'label': 'Bu ay', 'amount': round(spent, 4), 'unit': 'USD'}]
    return Report([row])


PROVIDER = Provider(
    id='deepinfra', name='DeepInfra', kind='key', hosts=('api.deepinfra.com',), read=read,
    key_hint='Create an API key at deepinfra.com/dash under API keys; it needs the billing:read scope.',
    verified=False,
    notes='Prepaid balance (or the amount owed), promotional credits, the account spending limit and this '
          "month's spend, in USD. Needs a key with billing:read.")
