"""Mux (coder/mux, now named Xum): running totals per workspace in ``<home>/sessions/<id>/session-usage.json``.

The product is named Xum (common/constants/product.ts:1-4); the agent id stays 'mux'.

Checked against mux 5921f50a (src/…):
- common/constants/paths.ts:197-234 getXumHome: $XUM_ROOT, else $MUX_ROOT (compat/xumEnv.ts:13-33), else
  ~/.xum, a marked legacy folder, ~/.mux or ~/.cmux (compat/legacyMux.ts:20-21); L236-245 the sessions
  folder is <home>/sessions. node/compat/xumTransition.ts:286, 332, 375 the move to ~/.xum renames the
  folder and may leave a symlink, never a copy, so the folders are read through their real paths, once.
- node/services/sessionUsageService.ts:381, 454-456 the ledger is sessions/<workspaceId>/session-usage.json;
  L94-128 SessionUsageFile {byModel, lastRequest, rolledUpFrom, forkedAt, version}; L726-783 recordUsage adds
  every completed stream's usage to byModel (it never overwrites); headless calls (L851-870) add theirs
  unless their caller already did.
- common/orpc/schemas/chatStats.ts:23-36 each byModel value is {input, cached, cacheCreate,
  cacheCreate1hTokens, output, reasoning}, buckets {tokens, cost_usd}; common/utils/tokens/usageHelpers.ts:
  153-164, 192-220 input excludes cache reads and writes, output excludes reasoning (added back here),
  cacheCreate1hTokens is the one-hour share of cacheCreate. common/utils/ai/models.ts:38-50 keys are
  'provider:model'.
- sessionUsageService.ts:1101-1199 rollUpUsageIntoParent: when a child workspace (a sub-agent task) is
  deleted, its byModel is added to the parent's and rolledUpFrom[child] keeps its totals {inputTokens,
  outputTokens, reasoningTokens, cachedTokens, cacheCreateTokens, model}; chatStats.ts:107-120. Legacy
  entries are `true`, without totals. workspaceService.ts:8254-8261 ``model`` is the task's model string.
- chatStats.ts:138-147, 166-173 a fork starts a ledger of its own (forkedAt): copied rows are not in it.
- sessionUsageService.ts:130-166 running streams write session-usage.in-flight/ files that the ledger takes
  in when they settle; they are not read.
Rule: a workspace's own usage is byModel less every rolled-up child's recorded totals (the child's own model
first), so each child is counted from its own ledger only and never twice; growth of the own totals is a
Delta dated by the ledger's modification time.
UNVERIFIED: the per-model split of a child's totals (the entry's model is the task's raw model string, the
byModel keys are canonical; on a mismatch the subtraction starts at the alphabetically first model); the
legacy-folder marker (paths.ts:212-215) and '-dev' homes are not followed; a sub-agent whose
own ledger was never read before its deletion, and a child's last growth before it, are not counted; a legacy
`true` entry cannot be taken off; the working directory and the parent/child relation are not in the ledger.
"""

import os
from pathlib import Path

from . import Delta, Source, comps, count, home, local_time, read_json_file

BUCKETS = ('input', 'cached', 'cacheCreate', 'output', 'reasoning')
CHILD = {'input': 'inputTokens', 'cached': 'cachedTokens', 'cacheCreate': 'cacheCreateTokens',
         'output': 'outputTokens', 'reasoning': 'reasoningTokens'}


def _homes():
    homes = []
    for name in ('XUM_ROOT', 'MUX_ROOT'):
        value = os.environ.get(name)
        if value is not None:
            path = Path(value).expanduser()
            if path.is_absolute():
                homes.append(path)
            break                                 # XUM_ROOT wins over MUX_ROOT even when relative
    homes += [home() / '.xum', home() / '.mux', home() / '.cmux']
    return homes


def files():
    seen = set()
    for root in _homes():
        real = os.path.realpath(root)
        sessions = Path(real) / 'sessions'
        if real in seen or not sessions.is_dir():
            continue
        seen.add(real)
        for path in sorted(sessions.glob('*/session-usage.json')):
            if path.is_file():
                yield str(path), real


def _tokens(usage, bucket):
    value = usage.get(bucket)
    return count(value.get('tokens')) if isinstance(value, dict) else 0


def _own(data):
    """{model: [input, cached, cacheCreate, cacheCreate1h, output, reasoning]} of this workspace alone."""
    by_model = data.get('byModel')
    totals = {}
    for model, usage in (by_model.items() if isinstance(by_model, dict) else ()):
        if isinstance(model, str) and model and isinstance(usage, dict):
            values = [_tokens(usage, bucket) for bucket in BUCKETS]
            write_1h = min(values[2], count(usage.get('cacheCreate1hTokens')))
            totals[model] = values[:3] + [write_1h] + values[3:]
    rolled = data.get('rolledUpFrom')
    children = [entry for _, entry in sorted(rolled.items())] if isinstance(rolled, dict) else []
    children.sort(key=lambda entry: count(entry.get('rolledUpAtMs')) if isinstance(entry, dict) else 0)
    for entry in children:
        if not isinstance(entry, dict):
            continue                              # legacy `true`: no totals to take off
        model = entry.get('model') if isinstance(entry.get('model'), str) else ''
        order = ([model] if model in totals else []) + sorted(name for name in totals if name != model)
        for index, bucket in enumerate(BUCKETS):
            column = index if index < 3 else index + 1
            left = count(entry.get(CHILD[bucket]))
            for name in order:
                if not left:
                    break
                taken = min(left, totals[name][column])
                totals[name][column] -= taken
                left -= taken
        for values in totals.values():
            values[3] = min(values[3], values[2])
    return totals


def _valid(values):
    return isinstance(values, list) and len(values) == 6 and all(
        isinstance(value, int) and not isinstance(value, bool) for value in values)


def parse(path, offset, state):
    data = read_json_file(path)
    if not isinstance(data, dict):
        return [], 0, dict(state or {})
    known = (state or {}).get('models')
    known = {name: values for name, values in known.items() if _valid(values)} if isinstance(known, dict) else {}
    now = _own(data)
    growth = {}
    for model, values in now.items():
        before = known.get(model, [0] * 6)
        step = [max(0, value - old) for value, old in zip(values, before)]
        if any(step):
            growth[model] = step
    # a model that shrank (a ledger rebuilt from history) keeps its lower total as the new baseline
    new_state = {'models': {**known, **now}}
    if not growth:
        return [], 0, new_state
    day, hour = local_time(os.stat(path).st_mtime)
    records = []
    for model, (tokens_in, cached, write, write_1h, output, reasoning) in sorted(growth.items()):
        provider, _, name = model.partition(':')
        if not name:
            provider, name = '', model
        records.append(Delta(day, hour, name, comps(input=tokens_in, output=output + reasoning, cache_read=cached,
                                                     cache_write=max(0, write - write_1h), cache_write_1h=write_1h,
                                                     reasoning=reasoning),
                             route=provider.strip().lower() or 'direct'))
    return records, 0, new_state


SOURCE = Source('mux', 'Xum (Mux)', files=files, parse=parse, verified=False,
                notes='Mux keeps running totals per workspace, so growth is dated by the ledger\'s modification '
                      'time and request counts are unknown; sub-agent usage rolled into a parent is counted from '
                      'the sub-agent\'s own ledger only.')
