"""AIHubMix account balance and spend, read with an AIHubMix Manage Key (not the sk- model key).

Vendor docs (read 2026-12-11):
  https://docs.aihubmix.com/cn/api/CliEndpoints/get-self
    GET https://aihubmix.com/api/user/self (servers: https://aihubmix.com, https://api.inferera.com),
    "Authorization: Bearer <token>"; "接口使用 AIHubMix Manage Key 进行身份认证" (authenticated with the Manage Key).
    {"data": {"username", "display_name", "role", "status", "email", "quota": 29071257, "used_quota": 286403484,
     "request_count", "group", "aff_code", "notify", "quota_remind_threshold", "notify_email", "ext"},
     "message": "", "success": true}; quota is the balance and used_quota the spend, both "实际金额（美元）为：
     quota / 500000" (USD = value / 500000).
  https://docs.aihubmix.com/cn/api/aihubmix-cli
    the Manage Key (fd***) is generated at console.aihubmix.com/setting ("生成系统访问令牌") and manages the account
    (balance, keys); the sk-*** API key calls models; the two cannot be swapped.
The Manage Key can also create and delete API keys; this reader only sends the one GET above.
Only the balance and the spend are read; e-mail and other profile fields are ignored.
UNVERIFIED: whether a rejected Manage Key comes back as HTTP 401 (shown as a rejected key) or as HTTP 200 with
"success": false (shown as "unexpected response").
"""

from . import Provider, Report, account, balance, bearer, request_json
from ._platforms import finite, obj, unexpected

URL = 'https://aihubmix.com/api/user/self'
PER_USD = 500000


def read(secret, options):
    options = options or {}
    root = obj(request_json(PROVIDER, 'GET', URL, bearer((secret or '').strip())))
    if root.get('success') is not True:
        raise unexpected()
    data = obj(root.get('data'))
    quota, used = finite(data.get('quota')), finite(data.get('used_quota'))
    if quota is None:
        raise unexpected()
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    balance(row, 'Bakiye', quota / PER_USD, 'USD')
    if used is not None and used >= 0:
        row.extras['spend'] = [{'label': 'Toplam', 'amount': round(used / PER_USD, 4), 'unit': 'USD'}]
    return Report([row])


PROVIDER = Provider(
    id='aihubmix', name='AIHubMix', kind='key', hosts=('aihubmix.com',), read=read,
    key_hint='Generate a Manage Key (fd...) at console.aihubmix.com/setting; the sk- model key does not work here.',
    verified=False,
    notes='Account balance and total spend in USD. Needs the Manage Key, which can also manage API keys; only a '
          'read is sent with it.',
    extra={'admin': True})
