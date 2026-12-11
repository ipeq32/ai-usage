"""Small parsing helpers shared by the inference-platform and coding-subscription readers
(synthetic, poe, venice, deepinfra, chutes, kilocode, opencode_go, clinepass, devpass, ...).

Private (leading underscore): ``providers()`` skips this module. Nothing here sends a request.
"""

import math
import re
from datetime import datetime, timezone

from . import LimitError

UNEXPECTED = 'unexpected response'
_DECIMAL = re.compile(r'^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$')


def unexpected():
    """The one error a malformed answer raises; its detail never quotes the response."""
    return LimitError('http', UNEXPECTED)


def obj(value):
    """``value`` when it is a JSON object, else a malformed-response error."""
    if not isinstance(value, dict):
        raise unexpected()
    return value


def finite(value, strings=False):
    """A finite float from a JSON number (or, with ``strings``, a plain decimal string); None otherwise.
    Booleans, NaN, infinities and integers beyond float range are rejected."""
    if isinstance(value, str) and strings:
        text = value.strip()
        if not _DECIMAL.match(text):
            return None
        try:
            value = float(text)
        except (ValueError, OverflowError):
            return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    return value if math.isfinite(value) else None


def money_text(value):
    """A dollar amount written as text ("$35.30", "1,234.5"); None when it is not one."""
    if not isinstance(value, str):
        return finite(value)
    return finite(value.strip().replace('$', '').replace(',', ''), strings=True)


def iso_utc(value):
    """Epoch seconds from an ISO 8601 string; a string without an offset is read as UTC.
    None for anything else or an implausible date."""
    if not isinstance(value, str) or not value.strip() or len(value) > 64:
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    try:
        seconds = moment.timestamp()
    except (OverflowError, OSError, ValueError):
        return None
    return int(seconds) if 0 < seconds < 253402214400 else None


def clamp_percent(value):
    return max(0.0, min(100.0, value))


def key_header(name, token):
    """A plain ``name: token`` auth header, refused like ``bearer()`` refuses a bad token."""
    if not token or any(ord(char) < 33 for char in token):
        raise LimitError('bad_credentials')
    return {name: token}
