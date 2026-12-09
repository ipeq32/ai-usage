"""Kimi Code quota, read with a Kimi Code API key.

CodexBar fb5adb1a, Sources/CodexBarCore/Providers/Kimi/:
  KimiRegion.swift:7-17                 api.kimi.com (CodexBar's "china", the default) or api.kimi.ai (international)
  KimiSettingsReader.swift:20-26        an API key uses region.apiBaseURL; no identity headers on this path
  KimiUsageFetcher.swift:49-56,:214-224 GET /coding/v1/usages, bearer
  KimiModels.swift:7-99                 usages.{limit_5h, limit_7d, limit_month_total}.{used_ratio (0-1, USED),
                                        reset_time ISO}; legacy usage.{limit, used, remaining, resetTime} (weekly)
                                        and limits[0].{window.{duration, timeUnit}, detail}; plan user.membership.level
  KimiModels.swift:141-228              counters come as strings or numbers; reset key variants
  KimiUsageSnapshot.swift:14-109        prefer the ratio pool unless the counters for the same window (resets
                                        within 2 s) show more usage; used is authoritative, remaining a fallback
"""

import math

from . import MONTH, LimitError, Provider, Report, account, bearer, request_json, timestamp, window

HOSTS = {'kimi.com': 'api.kimi.com', 'kimi.ai': 'api.kimi.ai'}
LEVELS = {'LEVEL_FREE': 'Adagio', 'LEVEL_TRIAL': 'Andante', 'LEVEL_BASIC': 'Moderato',
          'LEVEL_INTERMEDIATE': 'Allegretto', 'LEVEL_ADVANCED': 'Allegro'}
TIME_UNITS = {'TIME_UNIT_MINUTE': 1, 'TIME_UNIT_HOUR': 60, 'TIME_UNIT_DAY': 1440}


def _int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        value = int(value)
    elif isinstance(value, str):
        try:
            value = int(value.strip())
        except ValueError:
            return None
    # JSON integers are unbounded in Python; anything past 2**53 is not a real counter
    return value if isinstance(value, int) and abs(value) < 2**53 else None


def _real(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    return value if math.isfinite(value) else None


def _ratio(pool):
    """(used %, reset) from a ratio pool; used_ratio is the USED share, 0-1."""
    if not isinstance(pool, dict):
        return None
    ratio = _real(pool.get('used_ratio'))
    if ratio is None or ratio < 0:
        return None
    return min(1.0, ratio) * 100, timestamp(pool.get('reset_time'))


def _counts(detail):
    """(used %, reset) from {limit, used, remaining}; used wins, remaining is the fallback."""
    if not isinstance(detail, dict):
        return None
    limit = _int(detail.get('limit'))
    if not limit or limit <= 0:
        return None
    reset = next((timestamp(detail[key]) for key in ('resetTime', 'resetAt', 'reset_time', 'reset_at')
                  if detail.get(key) is not None), None)
    used = _int(detail.get('used'))
    if used is not None and used >= 0:
        return min(100.0, 100.0 * used / limit), reset
    remaining = _int(detail.get('remaining'))
    if remaining is not None and 0 <= remaining <= limit:
        return 100.0 * (limit - remaining) / limit, reset
    return None             # CodexBar shows 0 % without a length here; no window is more honest


def _pick(ratio, counts, same_window=True):
    """The ratio reading, unless the counters for the same window are more exhausted."""
    if (ratio and counts and same_window and counts[0] > ratio[0] and ratio[1] and counts[1]
            and abs(counts[1] - ratio[1]) <= 2):
        return counts
    return ratio or counts


def _plan(data):
    user = data.get('user')
    membership = user.get('membership') if isinstance(user, dict) else None
    level = membership.get('level') if isinstance(membership, dict) else None
    if not isinstance(level, str) or not level.strip() or level.strip() == 'LEVEL_UNSPECIFIED':
        return ''
    level = level.strip()
    version = data.get('version')
    if version is not None and version != 'GOODS_VERSION_V1':
        return level        # an unknown catalogue: keep the raw level
    return LEVELS.get(level, level)


def read(secret, options):
    options = options or {}
    host = HOSTS.get(options.get('region') or 'kimi.com')
    if not host:
        raise LimitError('unsupported', 'region')
    data = request_json(PROVIDER, 'GET', f'https://{host}/coding/v1/usages', bearer((secret or '').strip()))
    if not isinstance(data, dict):
        raise LimitError('http', 'unexpected response')
    pools = data.get('usages') if isinstance(data.get('usages'), dict) else {}
    limits = data.get('limits') if isinstance(data.get('limits'), list) else []
    rate = limits[0] if limits and isinstance(limits[0], dict) else {}
    rate_window = rate.get('window') if isinstance(rate.get('window'), dict) else {}
    duration, unit = _int(rate_window.get('duration')), TIME_UNITS.get(rate_window.get('timeUnit'))
    rate_minutes = duration * unit if duration and duration > 0 and unit else 300

    row = account(PROVIDER, options.get('label') or '', plan=_plan(data), key_parts=(options.get('id'),))
    weekly = _pick(_ratio(pools.get('limit_7d')), _counts(data.get('usage')))
    session_ratio, session_counts = _ratio(pools.get('limit_5h')), _counts(rate.get('detail'))
    session = _pick(session_ratio, session_counts, rate_minutes == 300)
    session_minutes = 300 if session is session_ratio else rate_minutes
    monthly = _ratio(pools.get('limit_month_total'))
    for label, minutes, reading in (('5 saat' if session_minutes == 300 else f'{session_minutes} dk', session_minutes, session),
                                    ('Haftalık', 10080, weekly), ('Aylık', MONTH, monthly)):
        if reading is None:
            continue
        item = window(label, minutes, reading[1], used=reading[0])
        if item is None:
            continue
        if item.general and any(other.general and other.minutes == minutes for other in row.windows):
            item.general, item.kind, item.scope = False, 'scoped', 'Kimi Code'
        row.windows.append(item)
    if not row.windows:
        raise LimitError('http', 'unexpected response')
    return Report([row])


PROVIDER = Provider(
    id='kimi', name='Kimi Code', kind='key', hosts=('api.kimi.com', 'api.kimi.ai'), read=read,
    options=(('region', ('kimi.com', 'kimi.ai')),),
    key_hint='Create a Kimi Code API key in the Kimi Code console (kimi.com, or kimi.ai internationally).',
    verified=False,
    notes='5-hour, weekly and monthly (total usage) windows. The kimi.ai host for international keys comes '
          'from CodexBar and is unverified.')
