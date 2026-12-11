"""Kode (shareAI-lab/Kode-cli): Claude Code style session logs in ``~/.kode/projects``.

Checked against Kode-cli 2b8a532c (packages/…):
- config/src/dataRoots.ts:29-40, 54-59, 65-72 the root is $KODE_CONFIG_DIR (else $ANYKODE_CONFIG_DIR; '~/'
  expanded, then made absolute), else ~/.kode. protocol/src/utils/kodeAgentSessionLog.ts:85-87 sessions
  are written there only; the ~/.claude roots (L81-83, dataRoots.ts:74-81) are read by Kode, never written.
- kodeAgentSessionLog.ts:121-134 sessions are <root>/projects/<cwd with non-alphanumerics as '-'>/<sessionId>.jsonl;
  L136-147 sub-agents write <project>/<sessionId>/subagents/agent-<agentId>.jsonl.
- kodeAgentSessionLog.ts:276-355 one line per persisted message: {parentUuid, isSidechain, cwd, sessionId,
  agentId, uuid, timestamp (ISO), type, message}, assistant lines also requestId and isApiErrorMessage;
  protocol/src/sessionJsonl.ts:1-29 the same envelope.
- Assistant ``message`` is Anthropic-shaped {id, model, usage}: core/src/ai/llm/anthropic/native.ts:355-365 and
  streaming.ts:135-136, 188-190 keep the Anthropic response's usage (input_tokens without the cache,
  cache_read_input_tokens, cache_creation_input_tokens). OpenAI-compatible replies (openai/conversion.ts:36-61,
  114-130, unifiedResponse.ts:32-57) pass through openai/usage.ts:5-52 in queryOpenAI.ts:262-264, 373-374:
  input_tokens is the prompt count, cache included, and the cache buckets are whatever the server sent
  under Anthropic's names (0 from OpenAI itself); that usage also carries ``prompt_tokens`` (usage.ts:30-31),
  which Anthropic's never does, so for those replies the cache buckets are taken off the input here.
  message.id is the response id or a nanoid made once per message.
- engine/orchestrator.ts:29-61 every message the pipeline yields is appended; utils/autoCompactCore.ts:344-353
  and apps/cli/src/commands/builtin/compact.ts:156-178 also append the compacted messages and the summary
  reply, whose input is set to 0 first (compact.ts:156-161, autoCompactCore.ts:308-313): a compaction's
  prompt is not counted.
UNVERIFIED: the provider of each reply (not in the log; the route is 'direct'); whether a forked session copies
earlier assistant lines (if it does, the message id keeps them counted once); whether resuming a Claude Code
session copies its earlier replies into ~/.kode (they would then count under both agents).
"""

import json
import os
from pathlib import Path

from . import Record, Source, comps, count, home, local_time, read_new_lines


def _root():
    for name in ('KODE_CONFIG_DIR', 'ANYKODE_CONFIG_DIR'):
        value = os.environ.get(name)
        if value is not None:
            value = value.strip()
            if not value:
                break                       # an empty KODE_CONFIG_DIR falls back to the default
            path = Path(value).expanduser() if value == '~' or value.startswith('~/') else Path(value)
            return path if path.is_absolute() else None   # relative to Kode's own working directory: unknown
    return home() / '.kode'


def files():
    root = _root()
    projects = root / 'projects' if root is not None else None
    if projects is None or not projects.is_dir():
        return []
    found = []
    for pattern in ('*/*.jsonl', '*/*/subagents/agent-*.jsonl'):
        found.extend((str(path), str(root)) for path in projects.glob(pattern) if path.is_file())
    return found


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else ''


def _record(data, sidechain):
    if not isinstance(data, dict) or data.get('type') != 'assistant' or data.get('isApiErrorMessage'):
        return None
    message = data.get('message')
    if not isinstance(message, dict) or not isinstance(message.get('usage'), dict):
        return None
    ident = _text(message.get('id')) or _text(data.get('uuid'))
    if not ident:
        return None
    usage = message['usage']
    tokens_in, cache_read, cache_write = (count(usage.get('input_tokens')), count(usage.get('cache_read_input_tokens')),
                                          count(usage.get('cache_creation_input_tokens')))
    if 'prompt_tokens' in usage or 'promptTokens' in usage:
        tokens_in = max(0, tokens_in - cache_read - cache_write)    # an OpenAI-style prompt count includes them
    values = comps(input=tokens_in, output=usage.get('output_tokens'), cache_read=cache_read,
                   cache_write=cache_write)
    if not any(values):
        return None
    day, hour = local_time(data['timestamp'])
    request = _text(data.get('requestId'))
    return Record(f'{ident}:{request}' if request else ident, day, hour, _text(message.get('model')) or '?',
                  values, project=_text(data.get('cwd')),
                  sidechain=1 if sidechain or data.get('isSidechain') is True else 0)


def _wanted(line):
    return b'"usage"' in line


def parse(path, offset, state):
    sidechain = Path(path).parent.name == 'subagents'
    records = []
    while True:
        lines, end = read_new_lines(path, offset, _wanted)
        for line in lines:
            try:
                record = _record(json.loads(line), sidechain)
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError):
                continue
            if record is not None:
                records.append(record)
        if end == offset:
            return records, offset, {}
        offset = end


SOURCE = Source('kode', 'Kode', files=files, parse=parse, verified=False,
                notes='Reads Kode\'s Claude Code style session logs (never ~/.claude); the provider is not logged, '
                      'so every reply counts as direct, and compaction prompts are logged as 0 input.')
