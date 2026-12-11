"""StepFun (阶跃星辰) account balance, read with an API key.

StepFun docs, "Retrieve account info", read 2026-12-11:
  china:  https://platform.stepfun.com/docs/zh/api-reference/accounts/get  ->  GET https://api.stepfun.com/v1/accounts
  global: https://platform.stepfun.ai/docs/en/api-reference/accounts/get   ->  GET https://api.stepfun.ai/v1/accounts
  "Authorization: Bearer YOUR_STEP_API_KEY", no parameters. Response {object: 'account', type: 'prepaid' |
  'postpaid', balance: float (当前账户可用余额, current available balance), total_cash_balance: float
  (当前账户总充值金额, total deposited), total_voucher_balance: float (当前账户总赠送金额, total gifted)}.
  The example (balance 0.00 with total_voucher_balance 26.00) shows the two totals are lifetime sums, not
  spendable parts, so only ``balance`` is shown as a balance.
Currency, read 2026-12-11: https://platform.stepfun.com/docs/zh/pricing/details "单价以人民币计价" (CNY);
  https://platform.stepfun.ai/docs/en/pricing/details "Charges are billed in US dollars (USD)".
UNVERIFIED: that the balance is in the site's pricing currency (the account page names none); error bodies
(none are documented; 401/403 are treated as a rejected key by request_json).
Not read: the Step Plan 5-hour/weekly quota, which needs a platform login cookie (Oasis-Token), not an API key
(CodexBar d4cbf118 docs/stepfun.md:11-46).
"""

import math

from . import LimitError, Provider, Report, account, balance, bearer, request_json

HOSTS = {'global': 'api.stepfun.ai', 'china': 'api.stepfun.com'}
CURRENCY = {'api.stepfun.com': 'CNY', 'api.stepfun.ai': 'USD'}
TYPES = {'prepaid': 'Ön ödemeli', 'postpaid': 'Sonradan ödemeli'}


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except OverflowError:           # a JSON integer too large for a float
        return None
    return value if math.isfinite(value) else None


def read(secret, options):
    options = options or {}
    host = HOSTS.get(options.get('region') or 'global')
    if not host:
        raise LimitError('unsupported', 'region')
    data = request_json(PROVIDER, 'GET', f'https://{host}/v1/accounts', bearer((secret or '').strip()))
    if not isinstance(data, dict) or data.get('object') not in (None, 'account'):
        raise LimitError('http', 'unexpected response')
    amount = _finite(data.get('balance'))
    if amount is None:
        raise LimitError('http', 'unexpected response')
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    kind = data.get('type')
    row.plan = TYPES.get(kind, '') if isinstance(kind, str) else ''
    balance(row, 'Bakiye', amount, CURRENCY[host])
    if amount < 0:
        row.note = 'Bakiye eksiye düştü.'
    return Report([row])


PROVIDER = Provider(
    id='stepfun', name='StepFun', kind='key', hosts=('api.stepfun.com', 'api.stepfun.ai'), read=read,
    options=(('region', ('global', 'china')),),
    key_hint='Create an API key at platform.stepfun.ai (or platform.stepfun.com for China) under API keys.',
    verified=False,
    notes='Available balance only (USD on the global site, CNY on the China one); prepaid or postpaid is shown '
          'as the plan. The Step Plan 5-hour/weekly quota needs a web login and is not read.')
