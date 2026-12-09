"""Kimi CLI wire logs.

Checked against kimi-cli 9ab1286b (src/kimi_cli/…):
- share.py:7-14 the data folder is KIMI_SHARE_DIR, else ~/.kimi.
- metadata.py:17-40 kimi.json = {"work_dirs": [{path, kaos, …}]}; a work dir's sessions live
  in sessions/<md5(path)>, or sessions/<kaos>_<md5(path)> for a non-local kaos.
- session.py:51-60, 146-175 a session is sessions/<group>/<sessionId>/ with wire.jsonl and a
  subagents/ folder.
- wire/file.py:18-37 line 1 is {"type": "metadata", …}; then {"timestamp": <epoch seconds>,
  "message": {"type", "payload"}} (types.py:634-636).
- wire/types.py:176-191 ``StatusUpdate`` payload: ``token_usage`` of the step and
  ``message_id``; soul/kimisoul.py:1262-1264 message_id is the LLM response id. types.py:242-254
  ``SubagentEvent`` wraps a subagent's event ({agent_id, event: {type, payload}}).
- session_fork.py:239-260 a fork copies the wire lines verbatim into a new session.
- The token_usage fields {input_other, output, input_cache_read, input_cache_creation} come from
  tokscale kimi.rs:36-81 (kosong's TokenUsage is not among the copies); input_other already
  excludes the cache, and there is no reasoning field.
UNVERIFIED: the model, read from ``default_model`` in <share>/config.toml (resolved through its
[models.<name>] table when that names a ``model``); the subagents/<id>/wire.jsonl layout; and
whether SubagentEvent lines in the parent wire repeat a subagent's StatusUpdate (both are keyed
by message_id, so either way a step counts once).
"""

import hashlib
import json
import tomllib
from pathlib import Path

from . import Record, Source, comps, env_path, local_time, read_json_file, read_new_lines


def _share():
    return env_path('KIMI_SHARE_DIR', '~/.kimi')


def files():
    share = _share()
    sessions = share / 'sessions'
    if not sessions.is_dir():
        return []
    found = []
    for pattern in ('*/*/wire.jsonl', '*/*/subagents/*/wire.jsonl'):
        found.extend((str(path), str(share)) for path in sessions.glob(pattern) if path.is_file())
    return found


def _model(share):
    try:
        with open(share / 'config.toml', 'rb') as handle:
            config = tomllib.load(handle)
    except (OSError, ValueError):
        return '?'
    name = config.get('default_model')
    if not isinstance(name, str) or not name:
        return '?'
    models = config.get('models')
    entry = models.get(name) if isinstance(models, dict) else None
    model = entry.get('model') if isinstance(entry, dict) else None
    return model if isinstance(model, str) and model else name


def _project(share, group):
    try:
        data = read_json_file(share / 'kimi.json')
    except (OSError, ValueError):
        return ''
    work_dirs = data.get('work_dirs') if isinstance(data, dict) else None
    for entry in work_dirs if isinstance(work_dirs, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get('path'), str):
            continue
        digest = hashlib.md5(entry['path'].encode('utf-8'), usedforsecurity=False).hexdigest()
        if group in (digest, f"{entry.get('kaos') or 'local'}_{digest}"):
            return entry['path']
    return ''


def _record(data, model, project, sidechain):
    message = data.get('message')
    if isinstance(message, dict) and message.get('type') == 'SubagentEvent':
        message, sidechain = (message.get('payload') or {}).get('event'), 1
    if not isinstance(message, dict) or message.get('type') != 'StatusUpdate':
        return None
    payload = message.get('payload') or {}
    usage = payload.get('token_usage')
    if not isinstance(usage, dict):
        return None
    values = comps(input=usage.get('input_other'), output=usage.get('output'),
                   cache_read=usage.get('input_cache_read'), cache_write=usage.get('input_cache_creation'))
    if not any(values):
        return None
    stamp = data['timestamp']
    day, hour = local_time(stamp)
    ident = payload.get('message_id')
    # a fork copies lines verbatim, so the raw timestamp is the fallback that survives one
    key = f'm:{ident}' if isinstance(ident, str) and ident else f't:{stamp!r}'
    return Record(key, day, hour, model, values, project=project, sidechain=sidechain)


def _wanted(line):
    return b'token_usage' in line


def parse(path, offset, state):
    path = Path(path)
    folder, sidechain = path.parent, 0
    if folder.parent.name == 'subagents':
        folder, sidechain = folder.parent.parent, 1
    share = folder.parent.parent.parent      # <share>/sessions/<group>/<session>
    state = dict(state or {}) if offset else {}
    state['project'] = state.get('project') or _project(share, folder.parent.name)
    model = _model(share)
    records = []
    while True:
        lines, end = read_new_lines(path, offset, _wanted)
        for line in lines:
            try:
                record = _record(json.loads(line), model, state['project'], sidechain)
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if record is not None:
                records.append(record)
        if end == offset:
            return records, offset, state
        offset = end


SOURCE = Source('kimi', 'Kimi CLI', files, parse, verified=False,
                notes='Kimi logs no model per step, so each step is labelled with the default_model '
                      'of config.toml at the time it is read.')
