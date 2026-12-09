"""Pi coding agent sessions.

Checked against pi-mono adaa8a0e (packages/…):
- coding-agent/src/config.ts:606-651 the agent folder is PI_CODING_AGENT_DIR (tilde expanded),
  else ~/.pi/agent; L689-691 sessions live in <agent>/sessions.
- coding-agent/src/core/session-manager.ts:43-50 line 1 is the header {type: "session", id,
  timestamp, cwd}; L57-67 entries {type: "message", id, parentId, timestamp, message};
  L592-596 the folder is --<cwd with / replaced by ->--.
- ai/src/types.ts:613-637 assistant messages carry ``provider``, ``model``, ``responseId`` and
  ``timestamp`` (ms, request start); L481-500 ``usage`` = {input, output, cacheRead, cacheWrite,
  cacheWrite1h (part of cacheWrite), reasoning (part of output), totalTokens, cost}.
  That ``input`` excludes the cache is inferred, not stated there: totalTokens adds the four
  buckets in the research example, and tokscale pi.rs:398-411 passes input through unchanged.
- /fork and /clone copy entries into a new file; tokscale pi.rs:1140-1174 keys a response by
  responseId, else by the entry id and its timestamp.
"""

import json

from . import Record, Source, comps, count, env_path, local_time, read_new_lines


def _agent():
    return env_path('PI_CODING_AGENT_DIR', '~/.pi/agent')


def files():
    agent = _agent()
    sessions = agent / 'sessions'
    if not sessions.is_dir():
        return []
    return [(str(path), str(agent)) for path in sessions.glob('*/*.jsonl') if path.is_file()]


def _key(data, message):
    response = message.get('responseId')
    if isinstance(response, str) and response.strip():
        return f'r:{response.strip()}'
    ident = data.get('id')
    if isinstance(ident, str) and ident:
        return f"e:{ident}:{data.get('timestamp')}"
    return None


def _record(data, state):
    if data.get('type') == 'session':
        if isinstance(data.get('cwd'), str):
            state['cwd'] = data['cwd']
        return None
    message = data.get('message')
    if data.get('type') != 'message' or not isinstance(message, dict) or message.get('role') != 'assistant':
        return None
    usage, key = message.get('usage'), _key(data, message)
    if not isinstance(usage, dict) or key is None:
        return None
    write = count(usage.get('cacheWrite'))
    write_1h = min(write, count(usage.get('cacheWrite1h')))
    output = count(usage.get('output'))
    values = comps(input=usage.get('input'), output=output, cache_read=usage.get('cacheRead'),
                   cache_write=write - write_1h, cache_write_1h=write_1h,
                   reasoning=min(output, count(usage.get('reasoning'))))
    if not any(values):
        return None          # aborted or failed before any usage was reported
    stamp = message.get('timestamp')
    if count(stamp) <= 0:
        stamp = data['timestamp']
    day, hour = local_time(stamp)
    model, provider = message.get('model'), message.get('provider')
    route = provider.strip().lower() if isinstance(provider, str) and provider.strip() else 'direct'
    return Record(key, day, hour, model if isinstance(model, str) and model else '?', values, route=route,
                  project=state.get('cwd', ''))


def _wanted(line):
    return b'"usage"' in line or b'"cwd"' in line


def parse(path, offset, state):
    state = dict(state or {}) if offset else {}
    records = []
    while True:
        lines, end = read_new_lines(path, offset, _wanted)
        for line in lines:
            try:
                record = _record(json.loads(line), state)
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if record is not None:
                records.append(record)
        if end == offset:
            return records, offset, state
        offset = end


SOURCE = Source('pi', 'Pi', files, parse, verified=True,     # checked on 2026-12-09 against 9 real session files (1476 responses)
                notes='The route is the provider Pi logged for each response, and forked or cloned '
                      'sessions count each response once.')
