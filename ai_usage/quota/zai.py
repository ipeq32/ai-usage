"""Z.ai / BigModel GLM Coding Plan quota, read with an API key.

CodexBar fb5adb1a, Sources/CodexBarCore/Resources/Plugins/zai.js:
  :12,:25-34  bearer key; region -> api.z.ai or open.bigmodel.cn; GET /api/monitor/usage/quota/limit
  :49-62      envelope {success: true, code: 200, data}; the CN "no coding plan" answer
  :72-103     limits[]: type, unit, number, percentage (USED %), usage (= the limit), currentValue (used),
              remaining, nextResetTime (epoch ms); unit codes 1 day, 3 hour, 5 minute, 6 week
  :104-117    TIME_LIMIT unit 5 number 1 = the monthly MCP quota; a 5 h reset more than 5 h away is dropped
  :224-227    plan: planName / plan / plan_type / packageName / level
Not ported: the www.bigmodel.cn balance lookup (:229-267), a third host, and the model-usage charts.
"""

import time

from . import MONTH, LimitError, Provider, Report, account, bearer, request_json, timestamp, window

HOSTS = {'global': 'api.z.ai', 'china': 'open.bigmodel.cn'}
UNIT_MINUTES = {1: 1440, 3: 60, 5: 1, 6: 10080}
TYPES = ('TOKENS_LIMIT', 'TIME_LIMIT', 'CREDIT_LIMIT')
NO_CODING_PLAN = '当前用户不存在coding plan'
# Zhipu's documented auth error codes (not from CodexBar; UNVERIFIED for this endpoint).
AUTH_CODES = (401, 1000, 1001, 1002, 1003, 1004)


def _int(value):
    # JSON integers are unbounded in Python; anything past 2**53 is not a real counter or epoch
    return value if isinstance(value, int) and not isinstance(value, bool) and abs(value) < 2**53 else None


def _label(minutes):
    if minutes == 300:
        return '5 saat'
    if minutes == 10080:
        return 'Haftalık'
    if minutes == MONTH:
        return 'Aylık'
    if minutes == 1440:
        return 'Günlük'
    if not minutes:
        return 'Kota'
    if minutes % 1440 == 0:
        return f'{minutes // 1440} gün'
    if minutes % 60 == 0:
        return f'{minutes // 60} saat'
    return f'{minutes} dk'


def _scoped(item, scope):
    item.general, item.kind, item.scope = False, 'scoped', scope
    return item


def _limit(raw, now):
    """One limits[] entry as (type, minutes, used %, reset), or None when it is not usable."""
    if not isinstance(raw, dict) or raw.get('type') not in TYPES:
        return None
    unit, count, percent = _int(raw.get('unit')), _int(raw.get('number')), _int(raw.get('percentage'))
    if unit is None or count is None or percent is None:
        return None
    usage, current, remaining = _int(raw.get('usage')), _int(raw.get('currentValue')), _int(raw.get('remaining'))
    used_percent = float(percent)                     # 'percentage' is the USED share
    if usage is not None and usage > 0:
        used = None
        if remaining is not None:
            used = max(usage - remaining, current if current is not None else usage - remaining)
        elif current is not None:
            used = current
        if used is not None:
            used_percent = 100.0 * max(0, min(usage, used)) / usage
    used_percent = max(0.0, min(100.0, used_percent))
    minutes = count * UNIT_MINUTES[unit] if count > 0 and unit in UNIT_MINUTES else None
    if raw['type'] == 'TIME_LIMIT' and unit == 5 and count == 1:
        minutes = MONTH                                # the monthly MCP marker
    reset = timestamp(_int(raw.get('nextResetTime')))
    if raw['type'] != 'TIME_LIMIT' and minutes == 300 and reset and reset > now + 5 * 3600 + 60:
        reset = None                                   # a 5 h reset cannot be further away than 5 h
    return raw['type'], minutes, used_percent, reset


def read(secret, options):
    options = options or {}
    host = HOSTS.get(options.get('region') or 'global')
    if not host:
        raise LimitError('unsupported', 'region')
    root = request_json(PROVIDER, 'GET', f'https://{host}/api/monitor/usage/quota/limit',
                        bearer((secret or '').strip()))
    if not isinstance(root, dict):
        raise LimitError('http', 'unexpected response')
    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    if (host == HOSTS['china'] and root.get('success') is False and root.get('code') == 500
            and root.get('msg') == NO_CODING_PLAN):
        row.note = 'Bu hesapta Coding Plan yok.'
        return Report([row])
    if root.get('success') is not True or root.get('code') != 200:
        if _int(root.get('code')) in AUTH_CODES:
            raise LimitError('bad_credentials')
        raise LimitError('http', 'unexpected response')
    data = root.get('data')
    limits = data.get('limits') if isinstance(data, dict) else None
    if not isinstance(limits, list):
        raise LimitError('http', 'unexpected response')

    now = time.time()
    parsed = [item for item in (_limit(raw, now) for raw in limits) if item]
    tokens = sorted((item for item in parsed if item[0] != 'TIME_LIMIT'), key=lambda item: item[1] or 10**9)
    mcp = [item for item in parsed if item[0] == 'TIME_LIMIT'][-1:]
    general = set()
    for _, minutes, used, reset in tokens:
        item = window(_label(minutes), minutes, reset, used=used)
        if item is None:
            continue
        if item.general:
            if minutes in general:
                _scoped(item, 'Kota')                  # only one general window per length
            general.add(minutes)
        row.windows.append(item)
    for _, minutes, used, reset in mcp:
        item = window('MCP · ' + _label(minutes).lower(), minutes, reset, used=used, general=False)
        if item is not None:
            row.windows.append(_scoped(item, 'MCP') if minutes in (300, 10080) else item)
    if limits and not row.windows:
        raise LimitError('http', 'unexpected response')
    if not limits:
        row.note = 'Kota bilgisi bildirilmedi.'
    plan = next((value.strip() for value in (data.get(key) for key in ('planName', 'plan', 'plan_type', 'packageName', 'level'))
                 if isinstance(value, str) and value.strip()), '')
    row.plan = plan
    return Report([row])


PROVIDER = Provider(
    id='zai', name='Z.ai', kind='key', hosts=('api.z.ai', 'open.bigmodel.cn'), read=read,
    options=(('region', ('global', 'china')),),
    key_hint='Create an API key at z.ai (or open.bigmodel.cn for China) under API Keys.',
    verified=False,
    notes='GLM Coding Plan 5-hour and weekly token windows plus the monthly MCP quota. China: the prepaid '
          'balance from www.bigmodel.cn is not read.')
