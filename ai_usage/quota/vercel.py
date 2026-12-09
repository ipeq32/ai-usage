"""Vercel AI Gateway credit balance, read with an AI Gateway API key.

CodexBar fb5adb1a, Sources/CodexBarCore/Resources/Plugins/vercel.js:
  :4-9    GET https://ai-gateway.vercel.sh/v1/credits, bearer
  :30-38  balance and total_used are USD decimal strings; total_used must not be negative
docs/research/routers.md section 9 (Vercel docs, not source): the same answer may carry token_pass.{remaining,
resets_at}; only remaining is read (a balance has no reset field).
Never call /v1/report: every query is billed.
"""

import math
import re

from . import LimitError, Provider, Report, account, balance, bearer, request_json

DECIMAL = re.compile(r'^-?\d+(?:\.\d+)?$')


def _money(value):
    """A USD decimal string, as CodexBar requires; None for anything else."""
    if not isinstance(value, str) or not DECIMAL.match(value):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def read(secret, options):
    options = options or {}
    data = request_json(PROVIDER, 'GET', 'https://ai-gateway.vercel.sh/v1/credits', bearer((secret or '').strip()))
    if not isinstance(data, dict):
        raise LimitError('http', 'unexpected response')
    left, spent = _money(data.get('balance')), _money(data.get('total_used'))
    if left is None or spent is None or spent < 0:
        raise LimitError('http', 'unexpected response')
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    balance(row, 'Kredi bakiyesi', left, 'USD')
    if left < 0:
        row.note = f'Bakiye eksi: {left:.2f} USD'      # balance() keeps only amounts >= 0
    row.extras['spend'] = [{'label': 'Toplam harcama', 'amount': round(spent, 4), 'unit': 'USD'}]
    token_pass = data.get('token_pass')
    if isinstance(token_pass, dict):
        balance(row, 'Token Pass kalan', _money(token_pass.get('remaining')), 'USD')    # docs: a USD string
    return Report([row])


PROVIDER = Provider(
    id='vercel', name='Vercel AI Gateway', kind='key', hosts=('ai-gateway.vercel.sh',), read=read,
    key_hint='Create an AI Gateway API key in the Vercel dashboard under AI Gateway, API Keys.',
    verified=False,
    notes='Team credit balance and lifetime spend (USD) from /v1/credits only; /v1/report is billed per query '
          'and never called. The token_pass fields come from Vercel docs, not CodexBar.')
