"""Shared helpers for the readers that report money spent rather than a quota window.

Used by anthropic_admin, openai_admin, together, fireworks, mistral, huggingface and perplexity_enterprise.
Every vendor here buckets by UTC day and UTC calendar month, so the boundaries are UTC too.
"""

import math
import re
import time
from datetime import datetime, timezone

from . import LimitError

DECIMAL = re.compile(r'-?[0-9]+(?:\.[0-9]+)?')


def now():
    return time.time()


def utc_bounds(at=None):
    """(now, start of this UTC month, start of today UTC, start of next UTC month) as aware datetimes."""
    current = datetime.fromtimestamp(now() if at is None else at, timezone.utc)
    today = current.replace(hour=0, minute=0, second=0, microsecond=0)
    month = today.replace(day=1)
    following = month.replace(year=month.year + 1, month=1) if month.month == 12 else month.replace(month=month.month + 1)
    return current, month, today, following


def rfc3339(moment):
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


def money(value):
    """A finite amount from a JSON number or a plain decimal string; None for anything else."""
    if isinstance(value, str):
        value = value.strip()
        if not DECIMAL.fullmatch(value):
            return None
        value = float(value)
    elif isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except OverflowError:            # a JSON integer beyond float range
        return None
    return value if math.isfinite(value) and abs(value) < 1e15 else None


def key_header(name, secret):
    """{name: key} for a key sent in its own header (x-api-key); a key with spaces or control characters
    is refused here, never echoed."""
    key = (secret or '').strip()
    if not key or any(ord(char) < 33 for char in key):
        raise LimitError('bad_credentials')
    return {name: key}


def add_spend(row, label, amount, unit='USD'):
    """Append one {'label', 'amount', 'unit'} to row.extras['spend'] (what AccountCard shows as 'Spent: ...')."""
    if amount is None or not math.isfinite(amount):
        return
    row.extras.setdefault('spend', []).append({'label': label, 'amount': round(amount, 4), 'unit': unit})
