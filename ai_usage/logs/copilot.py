"""GitHub Copilot CLI session events (events.jsonl only; session-store.db is not read).

Copilot CLI is closed source, so every field here comes from two third-party parsers and is
UNVERIFIED against the CLI itself:
- tokscale copilot_session_state.rs:98-147 ``session.start`` data.sessionId and
  data.context.cwd (else gitRoot); ``session.model_change`` data.newModel ('auto' is no model);
  ``session.usage_record`` per request. L212-261 data.usage.{model, inputTokens, outputTokens,
  cacheReadTokens, cacheWriteTokens, reasoningTokens}; inputTokens includes both cache buckets.
  L397-411 a workspace.yaml next to events.jsonl has a ``cwd:`` line.
- ccusage copilot_session_state.rs:82-127 data.usage.apiCallId and
  accounting.{sourceSessionId, sequence}; L360 (sourceSessionId, sequence) names one call across
  session files; L385-388 only sequence > 0 counts; L475-481 uncached input = inputTokens -
  cacheRead - cacheWrite; L246 shutdown and checkpoint ``modelMetrics`` total calls the usage
  records already hold, so they are never added here.
- ccusage copilot_paths.rs:12, 36-41, 68-74 COPILOT_HOME (else ~/.copilot) /session-state/<id>/
  events.jsonl.
Neither parser says whether outputTokens includes reasoningTokens. It is taken as a part of
output, as with the APIs behind Copilot, unless it is larger than output and so cannot be.
"""

import json
from pathlib import Path

from . import Record, Source, comps, count, env_path, local_time, read_new_lines


def _home():
    return env_path('COPILOT_HOME', '~/.copilot')


def files():
    home = _home()
    folder = home / 'session-state'
    if not folder.is_dir():
        return []
    return [(str(path), str(home)) for path in folder.glob('*/events.jsonl') if path.is_file()]


def _text(value):
    return value.strip() if isinstance(value, str) else ''


def _workspace_cwd(path):
    try:
        lines = (path.parent / 'workspace.yaml').read_text(encoding='utf-8').splitlines()
    except (OSError, ValueError):
        return ''
    for line in lines:
        line = line.strip()
        if line.startswith('cwd:'):
            return line[4:].strip().strip('"\'')
    return ''


def _key(data, usage, state, path):
    call = _text(usage.get('apiCallId'))
    if call:
        return f'c:{call}'
    accounting = usage.get('accounting')
    if isinstance(accounting, dict):
        source, sequence = _text(accounting.get('sourceSessionId')), count(accounting.get('sequence'))
        if source and sequence > 0:
            return f's:{source}:{sequence}'
    event = _text(data.get('id'))
    return f"e:{state.get('session') or path.parent.name}:{event}" if event else None


def _record(data, state, path):
    kind, body = data.get('type'), data.get('data')
    if not isinstance(body, dict):
        return None
    if kind == 'session.start':
        if _text(body.get('sessionId')):
            state['session'] = _text(body['sessionId'])
        context = body.get('context')
        if isinstance(context, dict):
            cwd = _text(context.get('cwd')) or _text(context.get('gitRoot'))
            if cwd:
                state['cwd'] = cwd
        return None
    if kind == 'session.model_change':
        model = _text(body.get('newModel'))
        if model and model != 'auto':
            state['model'] = model
        return None
    usage = body.get('usage')
    if kind != 'session.usage_record' or not isinstance(usage, dict):
        return None
    key = _key(data, usage, state, path)
    if key is None:
        return None
    cache_read, cache_write = count(usage.get('cacheReadTokens')), count(usage.get('cacheWriteTokens'))
    output, reasoning = count(usage.get('outputTokens')), count(usage.get('reasoningTokens'))
    if reasoning > output:
        output += reasoning
    values = comps(input=max(0, count(usage.get('inputTokens')) - cache_read - cache_write), output=output,
                   cache_read=cache_read, cache_write=cache_write, reasoning=reasoning)
    if not any(values):
        return None
    day, hour = local_time(data['timestamp'])
    if not state.get('cwd'):
        cwd = _workspace_cwd(path)
        if cwd:
            state['cwd'] = cwd
    return Record(key, day, hour, _text(usage.get('model')) or state.get('model') or '?', values,
                  project=state.get('cwd', ''))


def _wanted(line):
    return b'session.usage_record' in line or b'session.start' in line or b'session.model_change' in line


def parse(path, offset, state):
    path = Path(path)
    state = dict(state or {}) if offset else {}
    records = []
    while True:
        lines, end = read_new_lines(path, offset, _wanted)
        for line in lines:
            try:
                record = _record(json.loads(line), state, path)
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if record is not None:
                records.append(record)
        if end == offset:
            return records, offset, state
        offset = end


SOURCE = Source('copilot', 'Copilot CLI', files, parse, verified=False,
                notes='Only per-request usage records are read (sessions that logged nothing but shutdown '
                      'totals are not counted), and reasoningTokens is assumed to be part of outputTokens.')
