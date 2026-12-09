"""Amp (legacy local threads): ``~/.local/share/amp/threads/T-*.json``, one JSON object per thread.

Checked against (tokscale 292f84c4, ccusage 95141388):
- tokscale amp.rs L13-75 and ccusage amp_parser.rs L18-97: messages[]{role, messageId, usage{model,
  inputTokens, outputTokens, cacheReadInputTokens, cacheCreationInputTokens, timestamp}}, thread id and
  created (ms), and usageLedger.events[]{timestamp, model, tokens{input,output}, toMessageId}.
- ccusage amp_parser.rs L206 and tokscale amp.rs L215-240: ledger events and message usage describe the
  same calls, so only message usage is counted; a ledger event only lends its timestamp to its message.
- tokscale cli_amp.rs L1-7: current Amp keeps threads server-side, with no local thread files.
- ccusage amp_paths.rs L9-16: ~/.local/share/amp.
UNVERIFIED: whether inputTokens excludes cache (taken as logged, as both parsers do); messageId is only
unique per thread, so keys carry the thread id.
"""

import os
from pathlib import Path

from . import Record, Source, comps, home, local_time, read_json_file


def _data_home():
    value = os.environ.get('XDG_DATA_HOME')
    path = Path(value).expanduser() if value else None
    return path if path is not None and path.is_absolute() else home() / '.local' / 'share'


def _files():
    root = _data_home() / 'amp' / 'threads'
    try:
        with os.scandir(root) as found:
            entries = list(found)
    except OSError:
        return
    for entry in entries:
        if entry.name.startswith('T-') and entry.name.endswith('.json') and entry.is_file():
            yield entry.path, str(root.parent)


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else ''


def _parse(path, offset, state):
    thread = read_json_file(path)
    if not isinstance(thread, dict) or not isinstance(thread.get('messages'), list):
        return [], 0, state
    thread_id = _text(thread.get('id')) or Path(path).stem
    ledger = thread.get('usageLedger') if isinstance(thread.get('usageLedger'), dict) else {}
    ledger_times = {}
    for event in ledger.get('events') if isinstance(ledger.get('events'), list) else []:
        if isinstance(event, dict) and event.get('toMessageId') is not None and event.get('timestamp'):
            ledger_times.setdefault(str(event['toMessageId']), event['timestamp'])
    fallbacks = [thread.get('created')]
    records = []
    for index, message in enumerate(thread['messages']):
        if not isinstance(message, dict) or message.get('role') != 'assistant' or not isinstance(message.get('usage'), dict):
            continue
        usage = message['usage']
        values = comps(input=usage.get('inputTokens'), output=usage.get('outputTokens'),
                       cache_read=usage.get('cacheReadInputTokens'), cache_write=usage.get('cacheCreationInputTokens'))
        if not any(values):
            continue
        ident = message.get('messageId')
        ident = str(ident) if isinstance(ident, (int, str)) and not isinstance(ident, bool) and str(ident) else None
        moment = None
        for stamp in (usage.get('timestamp'), message.get('timestamp'), ledger_times.get(ident), *fallbacks):
            try:
                moment = local_time(stamp)
                break
            except (ValueError, TypeError, OverflowError, OSError):
                continue
        if moment is None:
            fallbacks.append(os.stat(path).st_mtime)
            moment = local_time(fallbacks[-1])
        key = f'{thread_id}:{ident}' if ident is not None else f'{thread_id}:#{index}'
        model = _text(usage.get('model')) or _text(message.get('model')) or '?'
        records.append(Record(key, moment[0], moment[1], model, values))
    return records, 0, state


AMP = Source('amp', 'Amp', files=_files, parse=_parse, verified=False,
             notes='Current Amp keeps threads server-side, so only legacy local thread files are read.')
