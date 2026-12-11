"""SiliconFlow (international) prepaid balance, read with an API key.

SiliconFlow docs, "Retrieve user info", read 2026-12-11:
  https://docs.siliconflow.com/en/api-reference/userinfo/get-user-info
  (same spec: https://docs.siliconflow.com/cn/api-reference/userinfo/get-user-info.md)
  GET https://api.siliconflow.com/v1/user/info, "Authorization: Bearer <api key>"; 200 body
  {code: 20000, message: 'OK', status: true, data: {id, name, image, email, isAdmin, balance: '0.88',
  status: 'normal', introduction, role, chargeBalance: '88.00', totalBalance: '88.88'}}: the amounts are
  decimal STRINGS. Errors 400/401/404/429/503/504. name/image/email now come back empty (not used here).
SiliconFlow China release notes, read 2026-12-11: https://docs.siliconflow.cn/docs/release-notes/overview
  2026.08.11 notice: "/user/info 接口 ... 将于 2026-08-14（周五）正式停止服务". The China host
  api.siliconflow.cn therefore has no balance API any more (its replacement is the cookie-only console, which
  this app does not use), so only the international host is offered.
CodexBar d4cbf118 (second source):
  Sources/CodexBarCore/Resources/Plugins/siliconflow.js:16-17  api.siliconflow.com balances are USD
  :54-57   body code 20092 = query refused/retired, 30014 = bad key; success = code 20000 and status true
  :60-77   amounts are numbers or strings like -?\\d+(\\.\\d+)?; totalBalance = balance, chargeBalance = purchased,
           balance = bonus; status shown only when it is not 'normal'
  docs/siliconflow.md:87-91  a negative total stays visible (an overdue account)
new-api bdad0460 controller/channel-billing.go:103-121,:260-280 and one-api 8df4a267
  controller/channel-billing.go:84-103,:244-264: the same struct and code 20000 check (against the .cn host).
UNVERIFIED: the currency (USD) is from CodexBar only, the docs name none; body codes 20092 and 30014 are from
CodexBar only.
"""

import math
import re

from . import LimitError, Provider, Report, account, balance, bearer, request_json

URL = 'https://api.siliconflow.com/v1/user/info'
AMOUNT = re.compile(r'-?\d+(\.\d+)?')
STATUS = re.compile(r'[A-Za-z0-9_-]{1,32}')


def _amount(value, required=False):
    """A documented decimal string (or a plain number); None when absent; a broken one is an error."""
    if value is None and not required:
        return None
    if isinstance(value, str) and AMOUNT.fullmatch(value.strip()):
        value = float(value.strip())
    elif isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LimitError('http', 'unexpected response')
    try:
        value = float(value)
    except OverflowError:
        raise LimitError('http', 'unexpected response') from None
    if not math.isfinite(value):
        raise LimitError('http', 'unexpected response')
    return value


def read(secret, options):
    options = options or {}
    root = request_json(PROVIDER, 'GET', URL, bearer((secret or '').strip()))
    if not isinstance(root, dict) or isinstance(root.get('code'), bool) or not isinstance(root.get('code'), int):
        raise LimitError('http', 'unexpected response')
    code = root['code']
    if code == 30014:
        raise LimitError('bad_credentials')
    if code == 20092:
        raise LimitError('unsupported', 'balance query refused')
    if code != 20000 or root.get('status') is not True or not isinstance(root.get('data'), dict):
        raise LimitError('http', 'unexpected response' if code == 20000 else f'code {code}')
    data = root['data']
    total = _amount(data.get('totalBalance'), required=True)
    charged, bonus = _amount(data.get('chargeBalance')), _amount(data.get('balance'))
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    balance(row, 'Bakiye', total, 'USD')
    if charged is not None:
        balance(row, 'Yüklenen bakiye', charged, 'USD')
    if bonus is not None:
        balance(row, 'Hediye bakiye', bonus, 'USD')
    status = data.get('status')
    notes = []
    if total < 0:
        notes.append('Bakiye eksiye düştü.')
    if isinstance(status, str) and STATUS.fullmatch(status) and status != 'normal':
        notes.append(f'Hesap durumu: {status}')
    row.note = ' '.join(notes)
    return Report([row])


PROVIDER = Provider(
    id='siliconflow', name='SiliconFlow', kind='key', hosts=('api.siliconflow.com',), read=read,
    key_hint='Create an API key at cloud.siliconflow.com under API Keys (international accounts only).',
    verified=False,
    notes='International (siliconflow.com) balance only, in USD: total, purchased and bonus parts; no quota '
          'windows. SiliconFlow retired the China (siliconflow.cn) balance API on 2026-08-14, so China '
          'accounts cannot be read.')
