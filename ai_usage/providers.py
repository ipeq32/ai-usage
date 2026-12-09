import copy
import json
import math
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request

from .limits import LimitError
from .local import SourceError, cli_env, find_cli
from .model import Account, Report, Window, digest, number, timestamp
from .omni import OPENER


APIS = {'openrouter': ('OpenRouter', 'https://openrouter.ai/api/v1/key'),
        'deepseek': ('DeepSeek', 'https://api.deepseek.com/user/balance')}


def read_json_value(stream, expected=dict, limit=4_000_000):
    raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise SourceError('Yanıt boyut sınırını aşıyor.')
    value = json.loads(raw)
    if not isinstance(value, expected):
        raise SourceError('Beklenen veri biçimi okunamadı.')
    return value


def cli_json(binary, args, expected, timeout, failure):
    with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryFile() as output:
        result = subprocess.run([binary, *args], stdout=output, stderr=subprocess.DEVNULL,
                                stdin=subprocess.DEVNULL, env=cli_env(binary), cwd=cwd, timeout=timeout,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode:
            raise SourceError(failure)
        output.seek(0)
        return read_json_value(output, expected)


_answers = {}
_answers_lock = threading.Lock()


def reuse(key, ttl, read, *args):
    """Sources behind a CLI start a whole process (Node, Bun, a Swift binary) on every call:
    keep each answer, failures included, for ``ttl`` seconds so a refresh every minute does
    not start one every minute."""
    now = time.monotonic()
    with _answers_lock:
        hit = _answers.get(key)
    if hit is None or now - hit[0] >= ttl:
        try:
            hit = (now, read(*args))
        except (SourceError, LimitError, OSError, ValueError, subprocess.SubprocessError) as error:
            hit = (now, error)          # a CLI that hangs or crashes is not retried every minute either
        with _answers_lock:
            _answers[key] = hit
    if isinstance(hit[1], Exception):
        raise hit[1]
    return copy.deepcopy(hit[1])


def opencode_accounts():
    binary = find_cli('opencode')
    if not binary:
        return Report()
    integrations = cli_json(binary, ['auth', 'list', '--format', 'json'], list, 12,
                            'Bağlantılar okunamadı. OpenCode sürümünüz auth list --format json desteklemeli.')
    rows = []
    for provider in integrations:
        for conn in provider.get('connections') or []:
            stored = conn.get('type') == 'credential'
            name = (conn.get('label') or 'Kayıtlı bağlantı') if stored else 'Ortam bağlantısı'
            key = digest('opencode', provider['id'], conn.get('type'), conn.get('id') or conn.get('name') or name)
            rows.append(Account(key, str(provider.get('name') or provider['id']), str(name), '', 'Yerel · OpenCode',
                                None, note='Bağlantı bulundu · Kota bilgisi yok'))
    return Report(rows)


def gemini_accounts():
    profile = Path(os.environ.get('GEMINI_CLI_HOME') or Path.home()) / '.gemini'
    try:
        with (profile / 'google_accounts.json').open('rb') as stream:
            data = read_json_value(stream, limit=256_000)
    except FileNotFoundError:
        return Report()
    active = data.get('active')
    previous = data.get('old')
    names = [name for name in [active, *(previous if isinstance(previous, list) else [])] if isinstance(name, str) and name]
    return Report([Account(digest('gemini', str(profile), name), 'Gemini CLI', name, '', 'Yerel · Gemini CLI', None,
                           note=('Kayıtlı hesap' if name == active else 'Önceki hesap · etkin değil') + ' · Kota bilgisi yok')
                   for name in dict.fromkeys(names)])


def read_api(provider, token, connection=None):
    title, endpoint = APIS[provider]
    connection = connection or {}
    row = Account(digest('api', provider, connection.get('id')), title, connection.get('label') or 'API hesabı', '',
                  'Doğrudan API', None)
    if not token:
        row.note = 'Anahtar bulunamadı · Bağlantılar’dan girin.'
        return Report([row])
    try:
        request = Request(endpoint, headers={'Accept': 'application/json', 'Authorization': 'Bearer ' + token})
        with OPENER.open(request, timeout=8) as response:
            data = read_json_value(response, limit=256_000)
        if provider == 'openrouter':
            info = data['data']
            cap, left = number(info.get('limit')), number(info.get('limit_remaining'))
            if cap and left is not None and left <= cap:
                period = {'daily': 'günlük', 'weekly': 'haftalık', 'monthly': 'aylık'}.get(info.get('limit_reset'))
                label = 'Anahtar bütçesi' + (f' ({period})' if period else '')
                row.windows.append(Window(label, None, 100 * left / cap, general=False))
            row.note = f'Kalan anahtar bütçesi: {left:g} USD' if left is not None else 'Anahtar bütçesi bildirilmedi.'
        else:
            balances = []
            for item in data['balance_infos']:
                balance = float(item['total_balance'])
                if math.isfinite(balance) and item['currency'] in ('USD', 'CNY'):
                    balances.append(f"{balance:.2f} {item['currency']}")
            row.note = 'Bakiye: ' + ' · '.join(balances) if balances else 'Bakiye bildirilmedi.'
        row.seen = int(time.time())
    except HTTPError as error:
        row.note = f'HTTP {error.code} · Anahtarı ve erişim izinlerini kontrol edin.'
    except (URLError, OSError, ValueError, TypeError, AttributeError, KeyError, SourceError):
        row.note = 'Sağlayıcıdan güncel veri alınamadı.'
    return Report([row])


def snapshot_report(data, origin):
    if data.get('schemaVersion') != 1 or not isinstance(data.get('providers'), list):
        raise SourceError('Dashboard v1 biçiminde bir kota özeti gerekli.')
    report = Report()
    generated, ttl = timestamp(data.get('generatedAt')), number(data.get('staleAfterSeconds'))
    valid_until = generated + ttl if generated and ttl is not None else None
    for provider in data['providers']:
        if not isinstance(provider, dict) or not provider.get('id') or provider.get('enabled') is False:
            continue
        provider_id = str(provider['id'])
        accounts = provider.get('accounts')
        if provider.get('accountsError'):
            report.notes.append(f'{provider_id}: hesap listesi eksik olabilir.')
        for entry in accounts if isinstance(accounts, list) else [provider]:
            if not isinstance(entry, dict) or not entry.get('id'):
                continue
            identity = entry.get('identity') or {}
            name = entry.get('label') or identity.get('accountEmail') or 'Yapılandırılmış bağlantı'
            row = Account(digest('dashboard-v1', origin, provider_id, entry['id'],
                                 name if entry is provider else ''), str(provider.get('name') or provider_id),
                          str(name), str(identity.get('plan') or ''), 'Dashboard v1', timestamp(entry.get('updatedAt')),
                          valid_until=valid_until)
            if entry.get('error'):
                row.note = 'Kaynak bu hesap için güncel veri sunmadı.'
            else:
                for item in entry.get('windows') or []:
                    if not isinstance(item, dict) or item.get('idle'):
                        continue
                    left, used = number(item.get('remainingPercent')), number(item.get('usedPercent'))
                    if left is None and used is not None and used <= 100:
                        left = 100 - used
                    if left is None or left > 100:
                        continue
                    kind = item.get('kind')
                    minutes = 10080 if kind == 'weekly' else (300 if kind == 'session' and provider_id in ('codex', 'claude') else None)
                    row.windows.append(Window(str(item.get('label') or kind or 'Kota'), minutes, left,
                                              timestamp(item.get('resetAt')), general=minutes is not None))
                credits = entry.get('credits') or {}
                if number(credits.get('remaining')) is not None:
                    row.note = f"Bakiye: {credits['remaining']:g} {credits.get('unit') or 'kredi'}"
            report.accounts.append(row)
    return report


def read_dashboard(filename=''):
    if filename:
        path = Path(filename).expanduser()
        if not path.is_file():
            raise SourceError('Seçili kota dosyası bulunamadı.')
        with path.open('rb') as stream:
            return snapshot_report(read_json_value(stream), str(path.resolve()))
    binary = find_cli('codexbar')
    if not binary:
        raise SourceError('CodexBar CLI bulunamadı. CLI kurun veya bir Dashboard v1 dosyası seçin.')
    data = cli_json(binary, ['dashboard', '--timeout', '20'], dict, 25,
                    'CodexBar özeti okunamadı. CLI içinde dashboard komutunu ve bağlantılarınızı kontrol edin.')
    return snapshot_report(data, 'codexbar-cli')
