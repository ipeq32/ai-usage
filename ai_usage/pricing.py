"""API list prices, to turn token counts into what they would cost on the pay-as-you-go API.

Prices come from LiteLLM's public price list (all providers), refreshed at most once a
day and cached on disk; when that cannot be fetched or lacks a model, a built-in snapshot
is used. A model found in neither has no price: callers treat it as unknown, never free.

Model names seen through routers are normalised before lookup: provider prefixes
(``anthropic/``, ``openai/``, ``cc/``), date suffixes, ``[1m]`` context tags and
``-thinking`` variants. Router aliases such as an OmniRoute combo named ``codex`` cannot
be priced by name; the user maps them to a real model in the settings, or the router's
own cost figures are shown instead.

Estimates, not bills: long-context surcharges and batch/priority tiers are not applied,
and Codex logs carry no cache-write count.
"""

import json
import math
import os
import re
import tempfile
import time
import urllib.request

from . import net

PRICES_URL = 'https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json'
FETCH_EVERY = 24 * 3600
RETRY_AFTER = 3600
MAX_BYTES = 32 * 1024 * 1024

# USD per million tokens: input, output, cache read, cache write (5 min), cache write (1 h).
SNAPSHOT_DATE = '2026-12-07'
SNAPSHOT = {
    'claude-fable-5-2': (8, 40, 0.2, 10, 16),
    'claude-fable-5-1': (10, 50, 0.25, 12.5, 20),
    'claude-fable-5': (10, 50, 1, 12.5, 20),
    'claude-opus-5-5': (4, 20, 0.2, 5, 8),
    'claude-opus-5': (5, 25, 0.5, 6.25, 10),
    'claude-opus-4-8': (5, 25, 0.5, 6.25, 10),
    'claude-opus-4-7': (5, 25, 0.5, 6.25, 10),
    'claude-opus-4-6': (5, 25, 0.5, 6.25, 10),
    'claude-opus-4-5': (5, 25, 0.5, 6.25, 10),
    'claude-opus-4-1': (15, 75, 1.5, 18.75, 30),
    'claude-opus-4': (15, 75, 1.5, 18.75, 30),
    'claude-sonnet-5-5': (2, 10, 0.1, 2.5, 4),
    'claude-sonnet-5': (2, 10, 0.2, 2.5, 4),
    'claude-sonnet-4-6': (3, 15, 0.3, 3.75, 6),
    'claude-sonnet-4-5': (3, 15, 0.3, 3.75, 6),
    'claude-sonnet-4': (3, 15, 0.3, 3.75, 6),
    'claude-haiku-5-5': (0.1, 0.5, 0.01, 0.125, 0.2),
    'claude-haiku-4-5': (1, 5, 0.1, 1.25, 2),
    'gpt-6.2-astra': (8, 40, 0.4, 10, 10),
    'gpt-6.2-sol': (2, 10, 0.1, 2.5, 2.5),
    'gpt-6.1-sol': (2, 10, 0.1, 2.5, 2.5),
    'gpt-6.1-terra': (2, 12, 0.2, 2.5, 2.5),
    'gpt-6-astra': (10, 50, 1, 12.5, 12.5),
    'gpt-6-sol': (2, 10, 0.2, 2.5, 2.5),
    'gpt-6-luna': (0.1, 0.5, 0.01, 0.125, 0.125),
    'gpt-5.6-sol': (4, 20, 0.4, 5, 5),
    'gpt-5.6-terra': (2, 12, 0.2, 2.5, 2.5),
    'gpt-5.6-luna': (0.2, 1.2, 0.02, 0.25, 0.25),
    'gpt-5.5': (5, 30, 0.5, 0, 0),
    'gpt-5.4': (2.5, 15, 0.25, 0, 0),
    'gpt-5.4-mini': (0.75, 4.5, 0.075, 0, 0),
    'gpt-5.3-codex': (1.75, 14, 0.175, 0, 0),
    'gpt-5.2': (1.75, 14, 0.175, 0, 0),
    'gpt-5.1': (1.25, 10, 0.125, 0, 0),
    'gpt-5.1-codex': (1.25, 10, 0.125, 0, 0),
    'gpt-5.1-codex-max': (1.25, 10, 0.125, 0, 0),
    'gpt-5.1-codex-mini': (0.25, 2, 0.025, 0, 0),
    'gpt-5': (1.25, 10, 0.125, 0, 0),
    'gpt-5-codex': (1.25, 10, 0.125, 0, 0),
    'gpt-5-mini': (0.25, 2, 0.025, 0, 0),
    'gpt-5-nano': (0.05, 0.4, 0.005, 0, 0),
}

# Providers whose bare model ids win when several LiteLLM entries share a name.
NATIVE = ('anthropic', 'openai', 'gemini', 'deepseek', 'xai', 'mistral', 'moonshot', 'zai', 'dashscope',
          'vertex_ai-anthropic_models', 'vertex_ai-language-models', 'bedrock_converse', 'openrouter')
DATE_SUFFIX = re.compile(r'(-\d{8}|-\d{4}-\d{2}-\d{2}|@\d{8})$')
TAGS = re.compile(r'(\[[^\]]*\]|:free|:beta|:thinking|-thinking|-1m|-latest)$', re.IGNORECASE)


def _rate(value):
    """Per-token USD from the price list as USD per million, or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value) * 1e6
    return value if math.isfinite(value) and 0 <= value < 1e4 else None


def candidates(model):
    """Names to try for a model id, most specific first."""
    name = (model or '').strip().lower()
    seen = []

    def push(value):
        if value and value not in seen:
            # claude-opus-4.6 and claude-opus-4-6 are the same model; prefer the native form
            if value.rsplit('/', 1)[-1].startswith('claude-'):
                dashed = re.sub(r'(\d)\.(\d)', r'\1-\2', value)
                if dashed != value and dashed not in seen:
                    seen.append(dashed)
            seen.append(value)

    push(name)
    for _ in range(3):
        stripped = TAGS.sub('', DATE_SUFFIX.sub('', name))
        if stripped == name:
            break
        name = stripped
        push(name)
    tail = name.rsplit('/', 1)[-1]
    push(tail)
    push(TAGS.sub('', DATE_SUFFIX.sub('', tail)))
    return seen


def from_litellm(raw):
    """Usable [input, output, read, write 5m, write 1h] rates by lower-case name."""
    out, rank = {}, {}
    if not isinstance(raw, dict):
        return out
    for name, entry in raw.items():
        if not isinstance(name, str) or not isinstance(entry, dict):
            continue
        if entry.get('mode') not in (None, 'chat', 'responses', 'completion'):
            continue
        inp, outp = _rate(entry.get('input_cost_per_token')), _rate(entry.get('output_cost_per_token'))
        if inp is None or outp is None:
            continue
        read = _rate(entry.get('cache_read_input_token_cost'))
        write = _rate(entry.get('cache_creation_input_token_cost'))
        write_1h = _rate(entry.get('cache_creation_input_token_cost_above_1hr'))
        rates = [inp, outp, inp if read is None else read, 0.0 if write is None else write,
                 (0.0 if write is None else write) if write_1h is None else write_1h]
        provider = entry.get('litellm_provider') or ''
        score = (0 if '/' not in name else 1, NATIVE.index(provider) if provider in NATIVE else len(NATIVE))
        for key in {name.lower(), name.lower().rsplit('/', 1)[-1]}:
            if key not in rank or score < rank[key]:
                rank[key], out[key] = score, rates
    return out


def fetch():
    request = urllib.request.Request(PRICES_URL, headers={'User-Agent': 'ai-usage'})
    with net.opener(redirects=True).open(request, timeout=10) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('price list too large')
    return from_litellm(json.loads(data))


def _write(path, obj):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    handle, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix='.tmp-')
    try:
        with os.fdopen(handle, 'w') as output:
            json.dump(obj, output, separators=(',', ':'))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class Prices:
    """Looks up rates for model ids; ``aliases`` maps router aliases to real model ids."""

    def __init__(self, live=None, as_of=SNAPSHOT_DATE, aliases=None):
        self.live = live or {}
        self.as_of = as_of
        self.aliases = {str(k).lower(): str(v) for k, v in (aliases or {}).items() if v}
        self._memo = {}

    def lookup(self, model):
        """Return (rates tuple or None, resolved model id or None)."""
        key = (model or '').lower()
        if key in self._memo:
            return self._memo[key]
        target = self.aliases.get(key, model)
        found = (None, None)
        for name in candidates(target):
            if name in self.live:
                found = (tuple(self.live[name]), name)
                break
            if name in SNAPSHOT:
                found = (SNAPSHOT[name], name)
                break
        self._memo[key] = found
        return found

    @staticmethod
    def cost(rates, input=0, output=0, cache_read=0, cache_write=0, cache_write_1h=0):
        return (rates[0] * input + rates[1] * output + rates[2] * cache_read + rates[3] * cache_write
                + rates[4] * cache_write_1h) / 1e6


_loaded = {}   # path -> (file signature, aliases, Prices): the list is parsed once per change


def load(cache_dir, aliases=None, online=True):
    """Prices from the cached list, refreshing it once a day when ``online``. The parsed
    table is kept and reused until the file or the aliases change."""
    path = os.path.join(cache_dir, 'prices.json')
    wanted = tuple(sorted((str(k).lower(), str(v)) for k, v in (aliases or {}).items() if v))
    try:
        info = os.stat(path)
        signature = (info.st_mtime_ns, info.st_size)
    except OSError:
        signature = None
    cached = _loaded.get(path)
    if cached and signature and cached[0] == signature and cached[1] == wanted:
        now = time.time()
        due = now - cached[3] > FETCH_EVERY and now - cached[4] > RETRY_AFTER
        if not (online and due):
            return cached[2]
    prices, fetched_at, tried_at = _load(path, aliases, online)
    try:
        info = os.stat(path)
        _loaded[path] = ((info.st_mtime_ns, info.st_size), wanted, prices, fetched_at, tried_at)
    except OSError:
        pass
    return prices


def _load(path, aliases, online):
    try:
        with open(path, encoding='utf-8') as handle:
            stored = json.load(handle)
        if not isinstance(stored, dict):
            stored = {}
    except (OSError, ValueError):
        stored = {}
    now = time.time()

    def stamp(value):
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 <= value <= now
        return value if ok else 0

    fetched_at, tried_at = stamp(stored.get('fetchedAt')), stamp(stored.get('triedAt'))
    models = stored.get('models') if isinstance(stored.get('models'), dict) else {}
    if online and now - fetched_at > FETCH_EVERY and now - tried_at > RETRY_AFTER:
        try:
            fresh = fetch()
            if fresh:
                models, fetched_at = fresh, now
        except Exception:
            pass  # offline or malformed list: keep what is stored, retry later
        tried_at = now
        try:
            _write(path, {'fetchedAt': fetched_at, 'triedAt': now, 'models': models})
        except OSError:
            pass
    live = {}
    for name, rates in models.items():
        if isinstance(rates, list) and len(rates) == 5 and all(
                isinstance(r, (int, float)) and not isinstance(r, bool) and math.isfinite(r) and 0 <= r < 1e4 for r in rates):
            live[name] = rates
    as_of = time.strftime('%Y-%m-%d', time.localtime(fetched_at)) if live else SNAPSHOT_DATE
    return Prices(live, as_of, aliases), fetched_at, tried_at
