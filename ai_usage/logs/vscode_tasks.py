"""Cline, Roo Code and Kilo Code: the VS Code extensions' ``ui_messages.json`` task logs.

Checked against (tokscale 292f84c4, ccusage 95141388):
- tokscale roocode.rs L31-55, L76-97, L357-379: entries with type 'say' and say 'api_req_started' carry a
  JSON string in `text` with tokensIn, tokensOut, cacheReads, cacheWrites, cost, apiProtocol; `ts` (ms) is
  the entry's identity; newer entries carry modelInfo{providerId, modelId}.
- tokscale roocode.rs L140-165, L312-345: Roo and Kilo Code write tokensIn including both cache buckets from
  1_762_041_600_000 ms (2025-11-02T00:00Z, the day after Roo v3.29.5) on, and before that only on the
  OpenAI protocol; Cline keeps the three buckets apart at every age.
- tokscale roocode.rs L220-287: older tasks name the model only in a <model> tag of the environment details
  in api_conversation_history.json; cline.rs L58-62: Cline's own modelInfo is {id, provider}.
- tokscale clients.rs L552-570, L698-705 (extension ids); ccusage cline_paths.rs L15 (editor folders).
UNVERIFIED: the working directory (not in these files) and whether tokensOut includes reasoning.
"""

import json
import os
import re
from pathlib import Path

from . import Record, Source, comps, count, home, local_time, read_json_file

EDITORS = ('Code', 'Code - OSS', 'Code - Insiders', 'VSCodium', 'Cursor', 'Windsurf')
GROSS_FROM_MS = 1_762_041_600_000
HISTORY_HEAD = 256 * 1024
MODEL_TAG = re.compile(rb'<model>\s*([^<>\s"\\]{1,200})\s*</model>')


def _config_roots():
    roots = []
    for name in ('VSCODE_APPDATA', 'XDG_CONFIG_HOME'):
        value = os.environ.get(name)
        if value and Path(value).expanduser().is_absolute():
            roots.append(Path(value).expanduser())
    roots.append(home() / '.config')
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


def _files(extension):
    def files():
        for root in _config_roots():
            for editor in EDITORS:
                storage = root / editor / 'User' / 'globalStorage' / extension
                for task in _entries(storage / 'tasks'):
                    path = os.path.join(task.path, 'ui_messages.json')
                    if os.path.isfile(path):
                        yield path, str(storage)
    return files


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else ''


def _ms(value):
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _gross(agent, ms, protocol):
    """Whether tokensIn already includes the cache buckets."""
    if agent == 'cline':
        return False
    return ms >= GROSS_FROM_MS or _text(protocol).rsplit('/', 1)[-1].lower() == 'openai'


def _history_model(task_dir):
    """The last <model> tag in the head of the task's conversation file: a bounded read, never the
    whole file, and only the tag's value is kept."""
    try:
        with open(os.path.join(task_dir, 'api_conversation_history.json'), 'rb') as handle:
            head = handle.read(HISTORY_HEAD)
    except OSError:
        return '?'
    found = MODEL_TAG.findall(head)
    return found[-1].decode('utf-8', 'replace') if found else '?'


def _parser(agent):
    def parse(path, offset, state):
        entries = read_json_file(path)
        state = dict(state or {})
        if not isinstance(entries, list):
            return [], 0, state
        task = Path(path).parent
        records = []
        for entry in entries:
            if not isinstance(entry, dict) or entry.get('type') != 'say' or entry.get('say') != 'api_req_started':
                continue
            ms = _ms(entry.get('ts'))
            if ms is None or not isinstance(entry.get('text'), str):
                continue
            try:
                info = json.loads(entry['text'])
            except ValueError:
                continue
            if not isinstance(info, dict):
                continue
            tokens_in, cache_read, cache_write = count(info.get('tokensIn')), count(info.get('cacheReads')), \
                count(info.get('cacheWrites'))
            if _gross(agent, ms, info.get('apiProtocol')):
                tokens_in = max(0, tokens_in - cache_read - cache_write)
            values = comps(input=tokens_in, output=info.get('tokensOut'), cache_read=cache_read,
                           cache_write=cache_write)
            if not any(values):
                continue                    # a request still streaming, or one that never got an answer
            try:
                day, hour = local_time(ms)
            except (ValueError, OverflowError, OSError):
                continue
            model_info = entry.get('modelInfo') if isinstance(entry.get('modelInfo'), dict) else {}
            model = _text(model_info.get('modelId')) or _text(model_info.get('id'))
            if not model:
                if 'history_model' not in state:
                    state['history_model'] = _history_model(task)
                model = state['history_model']
            provider = _text(model_info.get('providerId')) or _text(model_info.get('provider'))
            records.append(Record(f'{task.name}:{ms}', day, hour, model, values, route=provider.lower() or 'direct'))
        return records, 0, state
    return parse


CLINE = Source('cline', 'Cline', files=_files('saoudrizwan.claude-dev'), parse=_parser('cline'), verified=False,
               notes='Reads api_req_started entries of the VS Code task logs; the working directory is not '
                     'in them.')
ROO = Source('roo', 'Roo Code', files=_files('rooveterinaryinc.roo-cline'), parse=_parser('roo'), verified=False,
             notes='tokensIn includes the cache buckets from 2025-11-02 (UTC) on and is taken net of them '
                   'before, except on the OpenAI protocol.')
KILOCODE = Source('kilocode', 'Kilo Code', files=_files('kilocode.kilo-code'), parse=_parser('kilocode'),
                  verified=False,
                  notes='Same task logs as Roo Code, with the same cache rule for tokensIn.')
