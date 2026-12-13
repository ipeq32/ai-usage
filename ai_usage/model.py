import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) and value >= 0 else None
    except OverflowError:          # a JSON integer beyond float range
        return None


def timestamp(value):
    try:
        if isinstance(value, str):
            value = datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
        if number(value) is None:
            return None
        if value >= 1e12:
            value /= 1000
        return int(value) if 0 < value < 253402214400 else None
    except (ValueError, OverflowError, OSError):
        return None


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:24]


def identity(provider, email, workspace):
    return digest(provider, email.strip().casefold(), workspace) if email and workspace else ''


@dataclass
class Window:
    label: str
    minutes: int | None
    remaining: float
    reset: int | None = None
    capacity: float | None = None
    unit: str = ''
    general: bool = True
    seen: int | None = None
    kind: str = ''           # 'session' | 'weekly' | 'scoped' | '' (unknown)
    scope: str = ''          # model or surface a scoped window applies to

    def __post_init__(self):
        # sources that only report a duration (OmniRoute, dashboards) still get a kind
        if not self.kind and self.general:
            self.kind = 'session' if self.minutes == 300 else 'weekly' if self.minutes == 10080 else ''

    @property
    def used(self):
        return 100 - self.remaining


def pace(window, now):
    """Compare usage with the share of the window that has elapsed.

    Returns None when the window length or reset time is unknown, else a dict with the
    elapsed percentage, ``ratio`` (used / elapsed, >1 means faster than sustainable) and
    ``exhausts`` (epoch when the quota runs out at the current rate, or None if it lasts
    until the reset).
    """
    if not window.minutes or not window.reset:
        return None
    length = window.minutes * 60
    start = window.reset - length
    elapsed = min(max(now - start, 0), length)
    if elapsed < 60:
        return None
    elapsed_pct = 100 * elapsed / length
    used = max(0.0, min(100.0, window.used))
    exhausts = None
    if used > 0:
        rate = used / elapsed  # percent per second
        eta = now + (100 - used) / rate
        if eta < window.reset:
            exhausts = int(eta)
    return {'elapsed': round(elapsed_pct, 1), 'ratio': round(used / elapsed_pct, 2) if elapsed_pct else None,
            'exhausts': exhausts}


@dataclass
class Account:
    key: str
    provider: str
    name: str
    workspace: str
    source: str
    seen: int | None
    windows: list[Window] = field(default_factory=list)
    identity: str = ''
    note: str = ''
    valid_until: float | None = None
    agent: str = ''          # 'claude' | 'codex' | '' for other providers
    plan: str = ''
    extras: dict = field(default_factory=dict)
    error: str = ''          # machine-readable error code, '' when the last fetch worked
    stale: bool = False      # windows come from the last good fetch, not this one
    max_age: int = 1800      # seconds a measurement counts as current (routers sync less often)
    next_check: int | None = None   # a paced source: when it will be asked again
    origin: str = ''         # 'local' | 'router' | 'api'; derived from the source when empty
    sources: list = field(default_factory=list)   # a card made of several copies of one login (service.combine)

    @property
    def title(self):
        return ' · '.join(filter(None, (self.provider, self.name, self.workspace)))


@dataclass
class Report:
    accounts: list[Account] = field(default_factory=list)
    days: list = field(default_factory=list)
    labels: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def extend(self, other):
        self.accounts.extend(other.accounts)
        self.days.extend(other.days)
        self.labels.update(other.labels)
        self.notes.extend(other.notes)


def fresh(account, window, now):
    observed = window.seen if window.seen is not None else account.seen
    return (account.seen is not None and observed is not None and -60 <= now - observed <= account.max_age
            and (account.valid_until is None or now <= account.valid_until)
            and (window.reset is None or window.reset > now))


def summary(accounts, minutes, now, excluded=()):
    choices = {}
    for account in sorted(accounts, key=lambda item: item.seen or 0):
        if account.key in excluded:
            continue
        matches = [item for item in account.windows if item.general and item.minutes == minutes
                   and fresh(account, item, now)]
        if len(matches) == 1:
            group = account.identity or account.key
            observed = matches[0].seen or account.seen
            if group not in choices or observed >= choices[group][0]:
                choices[group] = observed, matches[0]
    values = [item for _, item in choices.values()]
    if not values:
        return None, 'Güncel kota yok', 0
    weighted = (len({item.unit for item in values}) == 1
                and all(item.capacity and item.unit for item in values))
    if weighted:
        value = sum(item.remaining * item.capacity for item in values) / sum(item.capacity for item in values)
    else:
        value = sum(item.remaining for item in values) / len(values)
    return math.floor(value + 0.5), 'Kapasite ağırlıklı' if weighted else 'Hesap ortalaması', len(values)


def day_row(key, metric, day, value):
    try:
        day = date.fromisoformat(day).isoformat()
    except (ValueError, TypeError):
        return []
    return [(key, metric, day, value)] if number(value) is not None else []
