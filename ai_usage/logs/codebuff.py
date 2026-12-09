"""Codebuff and Freebuff: ``chat-messages.json`` per chat, rewritten whole on every save.

Checked against (CodebuffAI/freebuff 479f28df, tokscale 292f84c4, ccusage 95141388):
- freebuff cli/src/utils/config-dir.ts L17-36: ~/.config/manicode, with a -<env> suffix on dev and staging
  stacks, or an absolute $FREEBUFF_CONFIG_DIR; project-files.ts L54-62 and L93-95: projects/<basename of
  the project root>/chats/<chatId>/; run-state-storage.ts L329-395: chat-messages.json is the message list.
- tokscale codebuff.rs L1-14, L210-232 (assistant when variant or role is ai, agent or assistant;
  timestamp, createdAt or metadata.timestamp), L278-413 (metadata.usage, then metadata.codebuff.usage, with
  inputTokens, outputTokens, cacheReadInputTokens, cacheCreationInputTokens or their snake_case forms;
  metadata.model), L54-137 (key: the message id), L164-169 (chat ids are ISO times with '-' for ':').
- ccusage codebuff_paths.rs L11: the manicode, manicode-dev and manicode-staging roots.
UNVERIFIED: whether inputTokens excludes cache (taken as logged, as tokscale does); only the project's
folder name is known, not its path.
"""

import os
from pathlib import Path

from . import Record, Source, comps, count, home, local_time, read_json_file

FIELDS = (('inputTokens', 'input_tokens', 'promptTokens', 'prompt_tokens'),
          ('outputTokens', 'output_tokens', 'completionTokens', 'completion_tokens'),
          ('cacheReadInputTokens', 'cache_read_input_tokens'),
          ('cacheCreationInputTokens', 'cache_creation_input_tokens', 'cacheCreationTokens', 'cache_creation_tokens'))


def _roots():
    roots = []
    configured = os.environ.get('FREEBUFF_CONFIG_DIR')
    if configured and os.path.isabs(configured):
        roots.append(Path(configured))
    roots += [home() / '.config' / f'manicode{suffix}' for suffix in ('', '-dev', '-staging')]
    unique = {}
    for root in roots:
        unique.setdefault(os.path.realpath(root), root)
    return list(unique.values())


def _entries(folder):
    try:
        with os.scandir(folder) as found:
            return list(found)
    except OSError:
        return []


def _files():
    for root in _roots():
        for project in _entries(root / 'projects'):
            for chat in _entries(os.path.join(project.path, 'chats')):
                path = os.path.join(chat.path, 'chat-messages.json')
                if os.path.isfile(path):
                    yield path, str(root)


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else ''


def _usage(metadata):
    """Token counts from metadata.usage, missing ones filled from metadata.codebuff.usage."""
    nested = metadata.get('codebuff') if isinstance(metadata.get('codebuff'), dict) else {}
    found, model = [0] * len(FIELDS), ''
    for usage in (metadata.get('usage'), nested.get('usage')):
        if not isinstance(usage, dict):
            continue
        for index, names in enumerate(FIELDS):
            if not found[index]:
                found[index] = next((count(usage[name]) for name in names if count(usage.get(name))), 0)
        model = model or _text(usage.get('model'))
    return found, model


def _chat_time(chat_id):
    date, _, clock = chat_id.partition('T')
    return f'{date}T{clock.replace("-", ":", 2)}' if clock else None


def _parse(path, offset, state):
    messages = read_json_file(path)
    if isinstance(messages, dict):
        messages = messages.get('messages')
    if not isinstance(messages, list):
        return [], 0, state
    chat = Path(path).parent
    project = chat.parent.parent.name
    fallbacks = [_chat_time(chat.name)]
    records = []
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        if (_text(message.get('variant')) or _text(message.get('role'))) not in ('ai', 'agent', 'assistant'):
            continue
        metadata = message.get('metadata') if isinstance(message.get('metadata'), dict) else {}
        (tokens_in, output, cache_read, cache_write), usage_model = _usage(metadata)
        values = comps(input=tokens_in, output=output, cache_read=cache_read, cache_write=cache_write)
        if not any(values):
            continue
        moment = None
        for stamp in (message.get('timestamp'), message.get('createdAt'), metadata.get('timestamp'), *fallbacks):
            try:
                moment = local_time(stamp)
                break
            except (ValueError, TypeError, OverflowError, OSError):
                continue
        if moment is None:
            fallbacks.append(os.stat(path).st_mtime)
            moment = local_time(fallbacks[-1])
        key = _text(message.get('id')) or f'{project}/{chat.name}:{index}'
        records.append(Record(key, moment[0], moment[1], _text(metadata.get('model')) or usage_model or '?', values,
                              project=project))
    return records, 0, state


CODEBUFF = Source('codebuff', 'Codebuff', files=_files, parse=_parse, verified=False,
                  notes='Only the project folder name is logged, and input is taken as excluding cache, which '
                        'is unverified.')
