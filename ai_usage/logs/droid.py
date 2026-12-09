"""Factory Droid: running totals per session in ``~/.factory/sessions/**/<id>.settings.json``.

Checked against (tokscale 292f84c4, ccusage 95141388):
- tokscale droid.rs L16-49: settings.json has model, providerLock, providerLockTimestamp,
  tokenUsage{inputTokens, outputTokens, cacheCreationTokens, cacheReadTokens, thinkingTokens} and
  effectiveFactoryRouterModel.modelId (the model the router served when `model` is a router label).
- tokscale droid.rs L257-283 and L745-792: the totals are cumulative and rewritten in place, so they are
  dated by the file's mtime; thinkingTokens is a bucket of its own beside outputTokens (also ccusage
  droid_parser.rs L95-123), so it is added to output here.
- ccusage droid_paths.rs L9-41: settings files anywhere under ~/.factory/sessions.
UNVERIFIED: the working directory (looked for as `cwd` on the first line of the sibling <id>.jsonl), and
whether inputTokens excludes cache (taken as logged, as both parsers do).
"""

import json
import os

from . import Delta, Source, comps, count, home, local_time, read_json_file

FIELDS = ('inputTokens', 'outputTokens', 'cacheReadTokens', 'cacheCreationTokens', 'thinkingTokens')
SUFFIX = '.settings.json'
FIRST_LINE = 64 * 1024


def _files():
    root = home() / '.factory' / 'sessions'
    for directory, _, names in os.walk(root):
        for name in names:
            if name.endswith(SUFFIX):
                yield os.path.join(directory, name), str(root.parent)


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else ''


def _model(settings):
    model = _text(settings.get('model'))
    router = settings.get('effectiveFactoryRouterModel')
    served = _text(router.get('modelId')) if isinstance(router, dict) else ''
    if served and (not model or model.lower() == 'auto' or 'router' in model.lower()):
        return served
    return model or served or '?'


def _project(path):
    """``cwd`` from the first line of the session transcript, if it has one (a bounded read)."""
    try:
        with open(path[:-len(SUFFIX)] + '.jsonl', 'rb') as handle:
            line = handle.readline(FIRST_LINE)
        data = json.loads(line)
    except (OSError, ValueError):
        return ''
    return _text(data.get('cwd')) if isinstance(data, dict) else ''


def _parse(path, offset, state):
    state = dict(state or {})
    settings = read_json_file(path)
    usage = settings.get('tokenUsage') if isinstance(settings, dict) else None
    if not isinstance(usage, dict):
        return [], 0, state
    now = [count(usage.get(name)) for name in FIELDS]
    before = state.get('totals')
    if not (isinstance(before, list) and len(before) == len(FIELDS) and all(isinstance(v, int) for v in before)) \
            or any(a < b for a, b in zip(now, before)):
        before = [0] * len(FIELDS)          # first read, or the totals shrank: a new session in this file
    growth = [a - b for a, b in zip(now, before)]
    state['totals'] = now
    if not any(growth):
        return [], 0, state
    if 'project' not in state:
        state['project'] = _project(path)
    day, hour = local_time(os.stat(path).st_mtime)
    tokens_in, output, cache_read, cache_write, thinking = growth
    return [Delta(day, hour, _model(settings), comps(input=tokens_in, output=output + thinking, cache_read=cache_read,
                                                     cache_write=cache_write, reasoning=thinking),
                  project=state['project'])], 0, state


DROID = Source('droid', 'Factory Droid', files=_files, parse=_parse, verified=False,
               notes='Droid keeps only running totals per session, so growth is dated by the settings file\'s '
                     'modification time and request counts are unknown.')
