"""Qwen Code chat recordings.

Checked against qwen-code 833e2a4b (packages/core/src/…):
- services/chatRecordingService.ts:483-499 every line is a record with ``uuid``, ``sessionId``,
  ``timestamp`` and ``type``; L595-596 ``cwd``; L616-619 ``usageMetadata`` and ``model``;
  L625-629, L3790-3795, L3816-3821 ``executionContext.authType`` on user records; L683-684
  ``isSidechain`` marks subagent records; L698-714 /branch copies every record verbatim with
  the same ``uuid``.
- chatRecordingService.ts:4284-4315 assistant records carry the usage; L2702-2731 ``cwd`` is the
  project root; L851-856 ``session_model`` records name ``authType`` too; L1550, L1578 files are
  <projects dir>/chats/<sessionId>.jsonl.
- config/storage.ts:172-203 the base folder is QWEN_RUNTIME_DIR, else QWEN_HOME, else ~/.qwen;
  L619-622 projects/<sanitized cwd>.
- usageMetadata is Gemini-shaped for every provider: promptTokenCount includes
  cachedContentTokenCount, and thoughtsTokenCount sits inside candidatesTokenCount only when
  totalTokenCount = prompt + candidates (tokscale qwen.rs:40-90). Finished sessions move to
  chats/archive/ unchanged (ccusage qwen_paths.rs:54).
Route: assistant records name no provider. ``authType`` names the API protocol: 'qwen-oauth'
and 'openai' (any OpenAI-compatible endpoint, Alibaba's DashScope included) count as 'direct',
any other value is used lowercased. The authType values themselves are UNVERIFIED (the AuthType
enum is not among the copies).
UNVERIFIED as well: where ``isSidechain`` records are written (the copy has only the field) and
chats/archive/ (only ccusage names it).
"""

import json
import os
from pathlib import Path

from . import Record, Source, comps, count, env_path, local_time, read_new_lines


def _roots():
    roots = []
    runtime = os.environ.get('QWEN_RUNTIME_DIR')
    for root in ([Path(runtime).expanduser()] if runtime else []) + [env_path('QWEN_HOME', '~/.qwen')]:
        if root.is_absolute() and root not in roots:
            roots.append(root)
    return roots


def files():
    found = []
    for root in _roots():
        projects = root / 'projects'
        if not projects.is_dir():
            continue
        for pattern in ('*/chats/*.jsonl', '*/chats/archive/*.jsonl'):
            found.extend((str(path), str(root)) for path in projects.glob(pattern) if path.is_file())
    return found


def _route(auth):
    return 'direct' if not auth or auth == 'openai' or auth.startswith('qwen') else auth


def _usage(usage):
    prompt = count(usage.get('promptTokenCount'))
    candidates = count(usage.get('candidatesTokenCount'))
    cached = count(usage.get('cachedContentTokenCount'))
    thoughts = count(usage.get('thoughtsTokenCount'))
    total = usage.get('totalTokenCount')
    inside = False
    if thoughts and total is not None:
        total = count(total)
        inside = candidates > 0 if total == 0 else total == prompt + candidates
    output, reasoning = (candidates, min(thoughts, candidates)) if inside else (candidates + thoughts, thoughts)
    # a cached count above the prompt cannot be part of it: keep both as logged
    return comps(input=prompt - cached if cached <= prompt else prompt, output=output, cache_read=cached,
                 reasoning=reasoning)


def _record(data, state):
    context = data.get('executionContext')
    auth = context.get('authType') if isinstance(context, dict) else None
    if data.get('subtype') == 'session_model' and isinstance(data.get('systemPayload'), dict):
        auth = data['systemPayload'].get('authType') or auth
    if isinstance(auth, str) and auth.strip():
        state['auth'] = auth.strip().lower()
    usage, ident = data.get('usageMetadata'), data.get('uuid')
    if data.get('type') != 'assistant' or not isinstance(usage, dict) or not isinstance(ident, str) or not ident:
        return None
    values = _usage(usage)
    if not any(values):
        return None
    day, hour = local_time(data['timestamp'])
    model, cwd = data.get('model'), data.get('cwd')
    return Record(ident, day, hour, model if isinstance(model, str) and model else '?', values,
                  route=_route(state.get('auth')), project=cwd if isinstance(cwd, str) else '',
                  sidechain=1 if data.get('isSidechain') is True else 0)


def _wanted(line):
    return b'"usageMetadata"' in line or b'"authType"' in line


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


SOURCE = Source('qwen', 'Qwen Code', files, parse, verified=False,
                notes="The route is 'direct' for Qwen OAuth and OpenAI-compatible endpoints, since the "
                      'logs name the API protocol, not the provider behind it.')
