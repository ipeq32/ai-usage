"""Gemini CLI chat recordings.

Checked against gemini-cli 47337ee1 (packages/core/src/services/…):
- chatRecordingTypes.ts:19-26 ``tokens`` = {input, output, cached, thoughts, tool, total};
  L72-82 messages of type 'gemini' carry ``tokens`` and ``model``; L92-104 the session record
  {sessionId, projectHash, messages, kind}; L123-154 the ``$rewindTo``/``$patch``/``$set`` lines.
- chatRecordingService.ts:1174-1181 the tokens are Gemini's usageMetadata: input =
  promptTokenCount, which includes cachedContentTokenCount; output = candidatesTokenCount,
  without thoughtsTokenCount. L1068-1072 every change appends the whole message again with
  the same id. L469-522 a ``$set`` line may carry a full ``messages`` list.
- chatRecordingService.ts:748-764 resuming a legacy ``X.json`` writes ``X.jsonl`` with the same
  sessionId and copies every message; the ``.json`` stays. L797-840 files are
  tmp/<project>/chats/session-<time>-<id8>.jsonl; subagents chats/<parentId>/<id>.jsonl.
- paths.ts:22-28 GEMINI_CLI_HOME replaces the home folder (it is not the .gemini folder);
  storage.ts:54-60, 195-197, 230-234 runtime dir <home>/.gemini, chats under tmp/<shortId>;
  L289-299 the registry is <home>/.gemini/projects.json; L263-265, 312-317 older folders are
  named sha256(project root).
- ``tool`` (toolUsePromptTokenCount) is not part of promptTokenCount; it is counted as input,
  as tokscale gemini.rs:274-283 does.
UNVERIFIED: the projects.json shape {"projects": {"/abs/path": "shortId"}} and the
``.project_root`` file (projectRegistry.ts is not among the copies).
"""

import hashlib
import json
import os
from pathlib import Path

from . import Record, Source, comps, count, env_path, local_time, read_json_file, read_new_lines


def _root():
    return env_path('GEMINI_CLI_HOME', '~') / '.gemini'


def files():
    root = _root()
    tmp = root / 'tmp'
    if not tmp.is_dir():
        return []
    found = []
    for pattern in ('*/chats/*.jsonl', '*/chats/*.json', '*/chats/*/*.jsonl'):
        found.extend((str(path), str(root)) for path in tmp.glob(pattern) if path.is_file())
    return found


def _project(path):
    """The working directory of tmp/<id>/chats/[<parent>/]<file>, '' when unknown."""
    chats = path.parent if path.parent.name == 'chats' else path.parent.parent
    folder = chats.parent
    try:
        registry = read_json_file(folder.parent.parent / 'projects.json').get('projects')
    except (OSError, ValueError, AttributeError):
        registry = None
    if isinstance(registry, dict):
        for root, short in registry.items():
            if isinstance(root, str) and (short == folder.name
                                          or hashlib.sha256(root.encode('utf-8')).hexdigest() == folder.name):
                return root
    try:
        root = (folder / '.project_root').read_text(encoding='utf-8').strip()
    except (OSError, ValueError):
        return ''
    return root if os.path.isabs(root) else ''


def _record(message, session, project, sidechain):
    if not isinstance(message, dict) or message.get('type') != 'gemini':
        return None
    tokens, ident = message.get('tokens'), message.get('id')
    if not isinstance(tokens, dict) or not isinstance(ident, str) or not ident:
        return None
    cached = count(tokens.get('cached'))
    thoughts = count(tokens.get('thoughts'))
    values = comps(input=max(0, count(tokens.get('input')) - cached) + count(tokens.get('tool')),
                   output=count(tokens.get('output')) + thoughts, cache_read=cached, reasoning=thoughts)
    if not any(values):
        return None
    day, hour = local_time(message['timestamp'])
    model = message.get('model')
    return Record(f'{session}:{ident}', day, hour, model if isinstance(model, str) and model else '?', values,
                  project=project, sidechain=sidechain)


def _session(data, state):
    if isinstance(data.get('sessionId'), str) and data['sessionId']:
        state['session'] = data['sessionId']
    if isinstance(data.get('kind'), str):
        state['kind'] = data['kind']
    messages = data.get('messages')
    return messages if isinstance(messages, list) else []


def _messages(data, state):
    """The full message records one JSONL line carries."""
    if '$rewindTo' in data or '$patch' in data:
        return []          # a rewind or an edit removes nothing that was already spent
    if isinstance(data.get('id'), str):
        return [data]
    if isinstance(data.get('$set'), dict):
        return _session(data['$set'], state)
    if isinstance(data.get('sessionId'), str):
        return _session(data, state)
    return []


def _collect(messages, state, path, project, records):
    session = state.get('session') or path.stem
    sidechain = 1 if path.parent.name != 'chats' or state.get('kind') == 'subagent' else 0
    for message in messages:
        try:
            record = _record(message, session, project, sidechain)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if record is not None:
            records.append(record)


def _wanted(line):
    return b'"tokens"' in line or b'"sessionId"' in line


def parse(path, offset, state):
    path = Path(path)
    records = []
    if path.suffix == '.json':             # legacy: one session record, rewritten whole
        try:
            data = read_json_file(path)
        except ValueError:
            return [], 0, {}
        if isinstance(data, dict):
            state = {}
            messages = _session(data, state)
            _collect(messages, state, path, _project(path), records)
        return records, 0, {}
    # Gemini may rewrite a session file through a temp file and rename (a rewind, a resume):
    # a new inode means a new file, read from the start; message keys keep the counts right
    inode = os.stat(path).st_ino
    if offset and state and state.get('inode') not in (None, inode):
        offset = 0
    state = dict(state or {}) if offset else {}
    state['inode'] = inode
    state['project'] = state.get('project') or _project(path)
    while True:
        lines, end = read_new_lines(path, offset, _wanted)
        for line in lines:
            try:
                data = json.loads(line)
                messages = _messages(data, state)
            except (ValueError, TypeError, AttributeError):
                continue
            _collect(messages, state, path, state['project'], records)
        if end == offset:
            return records, offset, state
        offset = end


SOURCE = Source('gemini', 'Gemini CLI', files, parse, verified=False,
                notes='Thought tokens count as output and tool-use prompt tokens as input; the '
                      'project folder comes from projects.json, whose format is not yet verified.')
