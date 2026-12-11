"""xAI API team billing (prepaid balance and postpaid invoice preview), read with a Management API key.

CodexBar fb5adb1a, Sources/CodexBarCore/Resources/Plugins/xai.js:
  :4-15   https://management-api.x.ai/v1/billing/teams/{team}, bearer management key; the team id must not
          contain "/" or be "." / ".."; it is URL-encoded
  :16-37  GET .../prepaid/balance -> total.val, a string of cents with the sign inverted: balance = -val / 100 USD
  :38-53  GET .../postpaid/invoice/preview -> coreInvoice.amountAfterVat (string, integer cents); optional
Not ported: the POST .../usage analytics history (:60-107).
"""

import math
import re
from urllib.parse import quote

from . import LimitError, Provider, Report, account, balance, bearer, request_json

CENTS = re.compile(r'^-?\d+(\.\d+)?$')
WHOLE_CENTS = re.compile(r'^-?\d+$')


def read(secret, options):
    options = options or {}
    team = options.get('team_id')
    team = team.strip() if isinstance(team, str) else ''
    if not team or '/' in team or team in ('.', '..'):
        raise LimitError('unsupported', 'team_id')
    headers = bearer((secret or '').strip())
    root = f'https://management-api.x.ai/v1/billing/teams/{quote(team, safe="")}'
    prepaid = request_json(PROVIDER, 'GET', root + '/prepaid/balance', headers)
    total = prepaid.get('total') if isinstance(prepaid, dict) else None
    raw = total.get('val') if isinstance(total, dict) else None
    if not isinstance(raw, str) or not CENTS.match(raw.strip()) or not math.isfinite(float(raw.strip())):
        raise LimitError('http', 'unexpected response')
    amount = -float(raw.strip()) / 100              # xAI reports prepaid credit as a negative charge
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    balance(row, 'Ön ödemeli bakiye', amount, 'USD')
    if amount < 0:
        row.note = f'Ön ödemeli bakiye eksi: {amount:.2f} USD'   # balance() keeps only amounts >= 0

    try:
        preview = request_json(PROVIDER, 'GET', root + '/postpaid/invoice/preview', headers, timeout=5)
    except LimitError:
        preview = None                               # optional, as in CodexBar
    invoice = preview.get('coreInvoice') if isinstance(preview, dict) else None
    cents = invoice.get('amountAfterVat') if isinstance(invoice, dict) else None
    if isinstance(cents, str) and WHOLE_CENTS.match(cents) and abs(int(cents)) < 2**53:
        spent = int(cents) / 100
        balance(row, 'Bu dönemin faturası (önizleme)', spent, 'USD')
        balance(row, 'Tahmini kalan', amount - spent, 'USD')
    return Report([row])


PROVIDER = Provider(
    id='xai', name='xAI', kind='key', hosts=('management-api.x.ai',), read=read,
    options=('team_id',),
    key_hint='Create a Management API key in the xAI Console under Settings, Management Keys; inference keys do not work.',
    verified=False,
    notes='Prepaid credit balance and the current postpaid invoice preview, in USD; needs the team id. '
          'No quota windows.',
    extra={'admin': True})
