"""MiniMax Coding/Token Plan quota, read with the plan's own API key (sk-cp-...).

CodexBar fb5adb1a, Sources/CodexBarCore/Providers/MiniMax/:
  MiniMaxAPIRegion.swift:9-11,:31-38,:66-72  api.minimax.io / api.minimaxi.com; /v1/token_plan/remains first,
                                             then the legacy /v1/api/openplatform/coding_plan/remains
  MiniMaxUsageFetcher.swift:142-198,:244-257 bearer GET; fall back on rejected key, 302/404/405, network or parse
                                             errors; a rejected token-plan key stays "bad credentials"
  MiniMaxUsageFetcher.swift:605-688          {base_resp, data: {model_remains[], current_subscribe_title, ...,
                                             points_balance}}; the payload may also sit at the top level
  MiniMaxUsageFetcher.swift:788-945          base_resp.status_code 1004 / "invalid api key" = auth error;
                                             current_interval_usage_count and current_weekly_usage_count are
                                             REMAINING counts, not used; weekly lanes only for text models;
                                             start/end in ms or s; reset = end, else now + remains_time
  MiniMaxUsageFetcher.swift:1362-1381,:1408-1491  window type from start/end (4-6 h = 5 h, 23-25 h = a day),
                                             placeholder (status 3, all zero) and unlimited lanes
  MiniMaxModelRemains.swift:22-101           *_remaining_percent, or *_used_percent against *_total_percent
  MiniMaxUsageFetcher+ModelMapping.swift:4-46 service names; text models: general, minimax-m*, m2.*
Not ported: CodexBar's silent retry of the China host when the global host rejects a key (the region is
explicit here) and its web/cookie paths.
"""

import math
import time

from . import LimitError, Provider, Report, account, balance, bearer, request_json, window

HOSTS = {'global': 'api.minimax.io', 'china': 'api.minimaxi.com'}
PATHS = ('/v1/token_plan/remains', '/v1/api/openplatform/coding_plan/remains')
RETRY_HTTP = ('302', '404', '405', 'unexpected response', 'invalid JSON')


def _float(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        value = float(value.strip() if isinstance(value, str) else value)
    except (ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and abs(value) < 2**53 else None


def _int(value):
    value = _float(value)
    return int(value) if value is not None else None


def _percent(value):
    """A percentage given as a number, a numeric string or text like '42%'."""
    number = _float(value)
    if number is None and isinstance(value, str) and value.strip().endswith('%'):
        number = _float(value.strip()[:-1])
    return number


def _remaining_percent(item, prefix):
    direct = _float(item.get(f'{prefix}_remaining_percent'))
    if direct is not None:
        return direct
    used = _percent(item.get(f'{prefix}_used_percent'))
    if used is None or used < 0:
        return None
    total = _percent(item.get(f'{prefix}_total_percent'))
    total = 100.0 if total is None else total
    if total < 0:
        return None
    return max(0.0, min(100.0, 100 - used / (total or 100.0) * 100))


def _epoch(value):
    value = _int(value)
    if value is None:
        return None
    if value > 1_000_000_000_000:
        return value / 1000
    return float(value) if value > 1_000_000_000 else None


def _service(name):
    lower = name.strip().lower()
    if lower in ('general', 'video'):
        return lower
    if _is_text(name):
        return 'Text Generation'
    if 'speech' in lower:
        return 'Text to Speech'
    if 'hailuo' in lower:
        return 'Image to Video' if 'fast' in lower else 'Text to Video'
    if lower.startswith('image-'):
        return 'Image Generation'
    if 'music' in lower:
        return 'Music Generation'
    return name


def _is_text(name):
    lower = name.lower()
    return lower == 'general' or 'minimax-m' in lower or lower.startswith('m2.')


def _minutes(start, end, override):
    if override == 'weekly':
        return 10080
    if override == '5 hours':
        return 300
    if start is None or end is None:
        return None
    hours = (end - start) / 3600
    if 23 <= hours <= 25:
        return 1440
    if 4 <= hours <= 6:
        return 300
    if 1 <= hours < 23:
        return int(hours) * 60
    return None


def _lane(item, prefix, total_key, remaining_key, status_key, start_key, end_key, remains_key, weekly, now):
    """One quota lane as (minutes, used %, reset), 'unlimited', or None."""
    service = _service(item['model_name']).strip().lower()
    total, remaining = _int(item.get(total_key)), _int(item.get(remaining_key))   # remaining_key = REMAINING count
    left = _remaining_percent(item, prefix)
    web_schema = _percent(item.get(f'{prefix}_used_percent')) is not None
    status = _int(item.get(status_key))
    start, end = _epoch(item.get(start_key)), _epoch(item.get(end_key))
    override = 'weekly' if weekly else ('5 hours' if web_schema and start is None else None)
    unlimited = status == 3 and service in ('text generation', 'general') and (
        web_schema or (weekly and left is not None and left >= 100))
    placeholder = status == 3 and (total or 0) == 0 and (remaining or 0) == 0 and left is not None and left >= 100
    if placeholder and not (override and unlimited):
        return None         # a lane the plan does not include
    if unlimited:
        return 'unlimited'
    if left is not None:
        used = 100 - left
    elif total and total > 0 and remaining is not None:
        used = 100.0 * max(0, total - remaining) / total
    else:
        return None
    reset = end if end and end > now else None
    remains = _int(item.get(remains_key))
    if reset is None and remains and remains > 0:
        reset = now + (remains / 1000 if remains > 1_000_000 else remains)
    return _minutes(start, end, override), max(0.0, min(100.0, used)), reset


def _label(minutes):
    return {300: '5 saat', 10080: 'Haftalık', 1440: 'Günlük'}.get(minutes) or (f'{minutes // 60} saat' if minutes else 'Kota')


def _parse(root, options):
    if not isinstance(root, dict):
        raise LimitError('http', 'unexpected response')
    data = root.get('data') if 'data' in root else root
    if not isinstance(data, dict):
        raise LimitError('http', 'unexpected response')
    base = data.get('base_resp') if isinstance(data.get('base_resp'), dict) else root.get('base_resp')
    status = _int(base.get('status_code')) if isinstance(base, dict) else None
    if status:
        message = base.get('status_msg')
        message = message.strip().lower() if isinstance(message, str) else ''
        if status == 1004 or message == 'invalid api key' or 'cookie' in message or 'log in' in message or 'login' in message:
            raise LimitError('bad_credentials')
        raise LimitError('http', f'status {status}')
    remains = data.get('model_remains')
    items = [item for item in remains if isinstance(item, dict) and isinstance(item.get('model_name'), str)] \
        if isinstance(remains, list) else []
    if not items:
        raise LimitError('http', 'unexpected response')

    row = account(PROVIDER, options.get('label') or '', key_parts=(options.get('id'),))
    now, unlimited, general = time.time(), False, set()
    for item in items:
        name = item['model_name']
        lanes = [_lane(item, 'current_interval', 'current_interval_total_count', 'current_interval_usage_count',
                       'current_interval_status', 'start_time', 'end_time', 'remains_time', False, now)]
        if _is_text(name):
            lanes.append(_lane(item, 'current_weekly', 'current_weekly_total_count', 'current_weekly_usage_count',
                               'current_weekly_status', 'weekly_start_time', 'weekly_end_time',
                               'weekly_remains_time', True, now))
        for lane in lanes:
            if lane == 'unlimited':
                unlimited = True
                continue
            if lane is None:
                continue
            minutes, used, reset = lane
            service = _service(name)
            text = _is_text(name)
            item_window = window(_label(minutes) if text else f'{service} · {_label(minutes)}', minutes, reset, used=used)
            if item_window is None:
                continue
            if item_window.general and (not text or minutes in general):
                item_window.general, item_window.kind, item_window.scope = False, 'scoped', service
            elif item_window.general:
                general.add(minutes)
            elif not text:
                item_window.scope = service
            row.windows.append(item_window)

    titles = [data.get(key) for key in ('current_subscribe_title', 'plan_name', 'combo_title', 'current_plan_title')]
    card = data.get('current_combo_card')
    titles.append(card.get('title') if isinstance(card, dict) else None)
    plan = next((title.strip() for title in titles if isinstance(title, str) and title.strip()), '')
    if not plan and any(_is_text(item['model_name']) for item in items) and any(
            item['model_name'].strip().lower() == 'video' and _int(item.get('current_interval_status')) == 3
            and not _int(item.get('current_interval_total_count')) and not _int(item.get('current_interval_usage_count'))
            and (_remaining_percent(item, 'current_interval') or 0) >= 100 for item in items):
        plan = 'Plus'       # CodexBar's inference: text lanes plus an excluded video lane
    row.plan = plan
    points = next((value for value in (_float(data.get(key)) for key in
                   ('points_balance', 'point_balance', 'credits_balance', 'credit_balance', 'balance'))
                   if value is not None), None)
    if points is not None:
        balance(row, 'Puan bakiyesi', points, 'credits')
    if unlimited:
        row.note = 'Metin kotası sınırsız.'
    if not row.windows and not row.extras.get('balances') and not unlimited:
        raise LimitError('http', 'unexpected response')
    return Report([row])


def read(secret, options):
    options = options or {}
    host = HOSTS.get(options.get('region') or 'global')
    if not host:
        raise LimitError('unsupported', 'region')
    key = (secret or '').strip()
    if not key.startswith('sk-cp-'):
        raise LimitError('bad_credentials')     # only the Coding/Token Plan key reads the plan quota
    headers = bearer(key)
    rejected = False
    for index, path in enumerate(PATHS):
        try:
            return _parse(request_json(PROVIDER, 'GET', f'https://{host}{path}', headers), options)
        except LimitError as error:
            if index == len(PATHS) - 1:
                if rejected:
                    raise LimitError('bad_credentials') from None
                raise
            if not (error.code in ('bad_credentials', 'network') or (error.code == 'http' and error.detail in RETRY_HTTP)):
                raise
            rejected = rejected or error.code == 'bad_credentials'
    raise LimitError('http', 'unexpected response')


PROVIDER = Provider(
    id='minimax', name='MiniMax', kind='key', hosts=('api.minimax.io', 'api.minimaxi.com'), read=read,
    options=(('region', ('global', 'china')),),
    key_hint='Use the Coding/Token Plan key (starts with sk-cp-) from the MiniMax platform; pay-as-you-go keys cannot read the plan.',
    verified=False,
    notes='5-hour and weekly text windows; other models (speech, video, image) as scoped windows. '
          'The China region uses api.minimaxi.com.')
