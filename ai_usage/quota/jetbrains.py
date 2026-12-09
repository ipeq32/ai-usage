"""JetBrains AI Assistant: the quota a JetBrains IDE saved in its own config, read-only, no network.

Sources, CodexBar @ fb5adb1a, Sources/CodexBarCore/Providers/JetBrains/:
- JetBrainsIDEDetector.swift:21-41,66-94  ``~/.config/JetBrains/<IDE><ver>/options/
  AIAssistantQuotaManager2.xml`` (Android Studio under ``~/.config/Google``); the newest IDE is the
  one whose quota file changed last.
- JetBrainsStatusProbe.swift:236-331  options ``quotaInfo`` / ``nextRefill`` hold HTML-escaped JSON:
  ``quotaInfo.{type,current,maximum,until,tariffQuota{current,maximum,available},topUpQuota}``
  (decimal strings; tariffQuota is the monthly balance), ``nextRefill.next`` the monthly reset.
  JetBrainsStatusProbe.swift:44-62 ``topUpQuota``: 100000 units = 1 credit.
- JetBrainsStatusProbe.swift:169-216; JetBrainsQuotaLogReader.swift:3-253  ``~/.cache/<vendor>/<dir>/
  log/idea.log`` lines ``QuotaManager2Impl - New quota state is:`` (and the JbaiQuota and Junie
  forms) win when they are newer than the XML; only a bounded tail is read.
"""

import json
import math
import os
import re
import xml.etree.ElementTree as ElementTree
from datetime import datetime

from . import MONTH, LimitError, Provider, Report, account, balance, timestamp, window

QUOTA_FILE = 'AIAssistantQuotaManager2.xml'
VENDORS = ('JetBrains', 'Google')
LIMIT = 1_000_000
LOG_TAIL = 2 * 1024 * 1024
UNITS_PER_CREDIT = 100_000
IDE_NAMES = (('IntelliJIdea', 'IntelliJ IDEA'), ('PyCharm', 'PyCharm'), ('WebStorm', 'WebStorm'),
             ('GoLand', 'GoLand'), ('CLion', 'CLion'), ('DataGrip', 'DataGrip'), ('RubyMine', 'RubyMine'),
             ('Rider', 'Rider'), ('PhpStorm', 'PhpStorm'), ('AppCode', 'AppCode'), ('Fleet', 'Fleet'),
             ('AndroidStudio', 'Android Studio'), ('RustRover', 'RustRover'), ('Aqua', 'Aqua'),
             ('DataSpell', 'DataSpell'))


def _xdg(name, default):
    value = os.environ.get(name, '')
    return value if os.path.isabs(value) else os.path.join(os.path.expanduser('~'), default)


def quota_files():
    """(mtime, vendor, IDE folder, path) for every IDE folder that has a quota file."""
    found = []
    for vendor in VENDORS:
        base = os.path.join(_xdg('XDG_CONFIG_HOME', '.config'), vendor)
        try:
            names = os.listdir(base)
        except OSError:
            continue
        for name in names:
            path = os.path.join(base, name, 'options', QUOTA_FILE)
            try:
                found.append((os.stat(path).st_mtime, vendor, name, path))
            except OSError:
                continue
    return found


def detect():
    return bool(quota_files())


def ide_name(folder):
    for prefix, label in IDE_NAMES:
        if folder.lower().startswith(prefix.lower()):
            return f'{label} {folder[len(prefix):]}'.strip()
    return folder


# the XML ------------------------------------------------------------------------------


def _amount(value):
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _object(text):
    data = None
    if isinstance(text, str):
        try:
            data = json.loads(text)
        except ValueError:
            pass
    return data if isinstance(data, dict) else {}


def parse_xml(raw):
    """{'used', 'maximum', 'available', 'until', 'next', 'top_up'} from the quota XML, or None."""
    root = None
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError:
        pass
    if root is None:
        return None
    values = {}
    for component in root.iter('component'):
        if component.get('name') != 'AIAssistantQuotaManager2':
            continue
        for option in component.iter('option'):
            if option.get('name') in ('quotaInfo', 'nextRefill'):
                values[option.get('name')] = option.get('value')      # entities already decoded
    info = _object(values.get('quotaInfo'))
    if not info:
        return None
    tariff = info.get('tariffQuota')
    tariff = tariff if isinstance(tariff, dict) and _amount(tariff.get('current')) is not None \
        and _amount(tariff.get('maximum')) is not None else None
    quota = tariff or info
    top_up = info.get('topUpQuota') if isinstance(info.get('topUpQuota'), dict) else {}
    refill = _object(values.get('nextRefill'))
    return {'used': _amount(quota.get('current')), 'maximum': _amount(quota.get('maximum')),
            'available': _amount((tariff or {}).get('available')), 'until': info.get('until'),
            'next': refill.get('next'), 'top_up': (_amount(top_up.get('maximum')), _amount(top_up.get('available')))}


# idea.log ----------------------------------------------------------------------------

QUOTA_MARK = 'QuotaManager2Impl - New quota state is: '
REFILL_MARK = 'QuotaManager2Impl - New quota refill state is: '
JUNIE_MARK = 'AiaActivationTransmitter - Received message from junie: quota_update:'
DISABLED = 'Error(exception=com.intellij.ml.llm.core.AIAssistantForbiddenException'
_N = r'([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)'
_DETAILS = rf'QuotaDetails\(current={_N}, maximum={_N}, available={_N}\)'
_JDETAILS = rf'Details\(current={_N}, maximum={_N}, available={_N}\)'
QUOTA_LINE = re.compile(rf'^Available\(current={_N}, maximum={_N}, until=([^,)\s]+), '
                        rf'tariffQuota={_DETAILS}(?:, topUpQuota={_DETAILS})?\)$')
JBAI_LINE = re.compile(rf'^Available\(quota=JbaiQuota\(license=[^,()]*, current={_N}, maximum={_N}, '
                       rf'quotaID=JbaiQuotaId\([^()]*\), until=([^,)\s]+), '
                       rf'tariffQuota={_JDETAILS}(?:, topUpQuota={_JDETAILS})?\)\)$')
REFILL_LINE = re.compile(rf'^Known\(next=([^,)\s]+), tariff=QuotaRefillInfoTariff\(amount={_N}, duration=([^,)\s]+)\)\)$')
JBAI_REFILL = re.compile(rf'^Known\(refill=JbaiQuotaRefill\(tariff=JbaiQuotaTariff\(amount={_N}, '
                         rf'period=([^,)\s]+)\), next=([^,)\s]+), last=[^,)\s]+\)\)$')


def log_path(vendor, folder):
    return os.path.join(_xdg('XDG_CACHE_HOME', '.cache'), vendor, folder, 'log', 'idea.log')


def _tail(path):
    """The last LOG_TAIL bytes of the log, whole lines only; None if unreadable."""
    data = b''
    try:
        with open(path, 'rb') as handle:
            size = handle.seek(0, os.SEEK_END)
            start = max(0, size - LOG_TAIL)
            handle.seek(start)
            data = handle.read(LOG_TAIL)
    except OSError:
        return None
    if not data.endswith(b'\n'):
        return None
    if start:
        data = data.split(b'\n', 1)[1] if b'\n' in data else b''
    return data.decode('utf-8', 'replace')


def _record(line, mark):
    at = line.find(mark)
    if at < 0:
        return None
    try:
        stamp = datetime.strptime(line[:23], '%Y-%m-%d %H:%M:%S,%f').timestamp()
    except ValueError:
        return None
    return stamp, line[at + len(mark):].rstrip('\r')


def _quota_line(line):
    found = _record(line, QUOTA_MARK)
    if found:
        stamp, state = found
        match = QUOTA_LINE.match(state) or JBAI_LINE.match(state)
        if not match:
            return None
        groups = match.groups()
        numbers = [_amount(value) for index, value in enumerate(groups) if index != 2 and value is not None]
        if None in numbers or not numbers[3]:
            return None
        top_up = (numbers[6], numbers[7]) if len(numbers) == 8 else (None, None)
        return stamp, {'used': numbers[2], 'maximum': numbers[3], 'available': numbers[4], 'until': groups[2],
                       'top_up': top_up}
    found = _record(line, JUNIE_MARK)
    if not found:
        return None
    stamp, state = found
    update = _object(state)
    tariff = update.get('tariffQuota') if isinstance(update.get('tariffQuota'), dict) else {}

    def amount(block, key):
        return _amount(block.get(key, {}).get('amount')) if isinstance(block.get(key), dict) else None

    used, maximum, available = amount(tariff, 'current'), amount(tariff, 'maximum'), amount(tariff, 'available')
    until = _amount(update.get('until'))
    if None in (used, maximum, available, until) or not maximum:
        return None
    top = update.get('topUpQuota') if isinstance(update.get('topUpQuota'), dict) else {}
    return stamp, {'used': used, 'maximum': maximum, 'available': available, 'until': until,
                   'top_up': (amount(top, 'maximum'), amount(top, 'available'))}


def _refill_line(line):
    found = _record(line, REFILL_MARK)
    if not found:
        return None
    state = found[1]
    match = REFILL_LINE.match(state)
    if match:
        return match.group(1)
    match = JBAI_REFILL.match(state)
    return match.group(3) if match else None


def log_entry(path):
    """(timestamp, quota dict with 'next') from the newest quota line in the log tail, or None."""
    content = _tail(path)
    if not content:
        return None
    quota = refill = None
    seen_refill = False
    for line in reversed(content.splitlines()):
        if QUOTA_MARK + DISABLED in line:
            continue
        if QUOTA_MARK in line or JUNIE_MARK in line:
            parsed = _quota_line(line)
            if parsed is None:
                if quota is None:
                    return None        # the latest state is unreadable: never fall back to an older one
                break
            quota = quota or parsed
        elif not seen_refill and REFILL_MARK in line:
            seen_refill, refill = True, _refill_line(line)
        if quota and seen_refill:
            break
    if not quota:
        return None
    stamp, values = quota
    values['next'] = refill
    return stamp, values


# report ------------------------------------------------------------------------------


def _read():
    files = quota_files()
    if not files:
        raise LimitError('no_login')
    modified, vendor, folder, path = max(files)
    raw = None
    try:
        with open(path, 'rb') as handle:
            raw = handle.read(LIMIT + 1)
    except OSError:
        pass
    values, observed = (parse_xml(raw) if raw and len(raw) <= LIMIT else None), modified
    entry = log_entry(log_path(vendor, folder))
    if entry and (values is None or entry[0] > modified):
        observed, values = entry
    if values is None:
        raise LimitError('bad_credentials')
    row = account(PROVIDER, name=ide_name(folder))
    used, maximum = values.get('used'), values.get('maximum')
    if used is not None and maximum:
        reset = timestamp(values.get('next')) or timestamp(values.get('until'))
        item = window('Aylık', MONTH, reset, used=min(100.0, 100 * used / maximum))
        if item:
            item.seen = int(observed)          # when the IDE recorded it, not when we read it
            row.windows.append(item)
    top_maximum, top_available = values.get('top_up') or (None, None)
    if top_maximum and top_available is not None:
        balance(row, 'Ek kredi', min(top_available, top_maximum) / UNITS_PER_CREDIT, 'credits')
    return Report(accounts=[row])


def read(options=None):
    try:
        return _read()
    except LimitError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, IndexError, ArithmeticError, OSError):
        pass
    raise LimitError('bad_credentials', 'unexpected quota file')


PROVIDER = Provider(
    id='jetbrains', name='JetBrains AI', kind='local', hosts=(), read=read, detect=detect,
    key_hint="Reads the AI Assistant quota a JetBrains IDE saved in its options folder; no network access.",
    verified=False,
    notes=('Monthly AI credits as the newest JetBrains IDE last saved them (AIAssistantQuotaManager2.xml, '
           'or a newer idea.log line). The IDE writes the file rarely, so values can be days old.'),
)
