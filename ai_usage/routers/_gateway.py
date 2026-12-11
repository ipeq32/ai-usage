"""Small helpers shared by the gateway readers added with One Hub, gpt-load, uni-api and the
hosted gateways. Private (leading underscore): ``routers()`` does not load it as a kind."""

import math
from datetime import date, datetime, time as clock, timedelta, timezone
from urllib.parse import urlsplit

from . import PERIOD_DAYS, SourceError
from ..omni import validate_url


def as_date(text):
    try:
        return date.fromisoformat(text[:10]) if isinstance(text, str) else None
    except ValueError:
        return None


def span(period, first, last, limit=365):
    """Inclusive (start, end) dates: ``first``..``last`` when valid, else the period's length;
    never more than ``limit`` days ending on ``last`` ('all' becomes the last ``limit`` days)."""
    end = as_date(last) or date.today()
    start = as_date(first)
    if start is None or start > end:
        start = end - timedelta(days=PERIOD_DAYS.get(period, 30) - 1)
    return max(start, end - timedelta(days=limit - 1)), end


def amount(value):
    """A non-negative finite number from a JSON number or a decimal string; else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    if not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) and value >= 0 else None
    except OverflowError:
        return None


def utc_bounds(start, end):
    """UTC midnight of ``start`` and UTC midnight after ``end``, as aware datetimes."""
    return (datetime.combine(start, clock.min, timezone.utc),
            datetime.combine(end + timedelta(days=1), clock.min, timezone.utc))


def local_bounds(start, end):
    """Local midnight of ``start`` to the last second of ``end``, as unix seconds."""
    return (int(datetime.combine(start, clock.min).timestamp()),
            int(datetime.combine(end, clock.max).timestamp()))


def pinned(name, address, hosts):
    """The address when it is HTTPS on one of ``hosts`` (exact match), else a SourceError.

    Hosted gateways get the key only on their own API host: a typo or a look-alike host
    must never receive it."""
    try:
        address = validate_url(address or '')
    except ValueError as error:
        raise SourceError(f'{name}: {error}') from None
    parts = urlsplit(address)
    if parts.scheme != 'https' or (parts.hostname or '').lower() not in hosts or parts.port not in (None, 443):
        raise SourceError(f'{name}: adres yalnızca {" ya da ".join("https://" + host for host in hosts)} olabilir.')
    return address


def add(target, key, value):
    value = amount(value)
    if value is not None:
        target[key] = target.get(key, 0) + value
