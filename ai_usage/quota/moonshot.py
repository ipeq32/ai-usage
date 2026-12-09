"""Moonshot (Kimi Open Platform) account balance, read with an API key.

CodexBar fb5adb1a, Sources/CodexBarCore/Resources/Plugins/moonshot.js:
  :4-5,:12-20  api.moonshot.ai or api.moonshot.cn, bearer, GET /v1/users/me/balance
  :42-57       {code: int, scode: str, status: bool, data: {available_balance, cash_balance, voucher_balance}}
               (finite numbers); code 0 and status true mean success
  :58-59       USD on .ai, CNY on .cn; a negative cash_balance is a deficit
"""

import math

from . import LimitError, Provider, Report, account, balance, bearer, request_json

HOSTS = {'.ai': 'api.moonshot.ai', '.cn': 'api.moonshot.cn'}
CURRENCY = {'api.moonshot.ai': 'USD', 'api.moonshot.cn': 'CNY'}


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:           # a JSON integer too large for a float
        return False


def read(secret, options):
    options = options or {}
    host = HOSTS.get(options.get('region') or '.ai')
    if not host:
        raise LimitError('unsupported', 'region')
    root = request_json(PROVIDER, 'GET', f'https://{host}/v1/users/me/balance', bearer((secret or '').strip()))
    if not isinstance(root, dict):
        raise LimitError('http', 'unexpected response')
    data = root.get('data')
    code = root.get('code')
    if not isinstance(code, int) or isinstance(code, bool) or not isinstance(root.get('status'), bool) \
            or not isinstance(data, dict):
        raise LimitError('http', 'unexpected response')
    if code != 0 or not root['status']:
        raise LimitError('http', f'code {code}')
    amounts = {key: data.get(key) for key in ('available_balance', 'cash_balance', 'voucher_balance')}
    if not all(_finite(value) for value in amounts.values()):
        raise LimitError('http', 'unexpected response')
    currency = CURRENCY[host]
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    balance(row, 'Kullanılabilir bakiye', amounts['available_balance'], currency)
    balance(row, 'Nakit', amounts['cash_balance'], currency)
    balance(row, 'Kupon', amounts['voucher_balance'], currency)
    if amounts['cash_balance'] < 0:
        # balance() keeps only amounts >= 0, so a deficit is reported here
        row.note = f"Nakit bakiye eksiye düştü: {amounts['cash_balance']:.2f} {currency}"
    return Report([row])


PROVIDER = Provider(
    id='moonshot', name='Moonshot', kind='key', hosts=('api.moonshot.ai', 'api.moonshot.cn'), read=read,
    options=(('region', ('.ai', '.cn')),),
    key_hint='Create an API key on the Moonshot platform (platform.moonshot.ai, or platform.moonshot.cn in China).',
    verified=False,
    notes='Balance only (USD on .ai, CNY on .cn); no quota windows. A cash deficit is shown as a negative amount with a note.')
