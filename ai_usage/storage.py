import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

from .model import fresh


def data_dir():
    if sys.platform == 'win32':
        base = os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData/Local'
    elif sys.platform == 'darwin':
        base = Path.home() / 'Library/Application Support'
    else:
        base = os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share'
    return Path(os.environ.get('AI_USAGE_HOME') or Path(base) / 'ai-usage')


def shown_dir(root, package=None):
    """The folder File Explorer should open for root. A program in an MSIX package (`package`, its
    family name) writes what it puts in AppData\\Local into the package's LocalCache instead; only
    the program itself sees it at the AppData path."""
    local = os.environ.get('LOCALAPPDATA')
    if not (package and local):
        return Path(root)
    try:
        inside = Path(root).relative_to(local)
    except ValueError:
        return Path(root)
    private = Path(local) / 'Packages' / package / 'LocalCache' / 'Local' / inside
    return private if private.is_dir() else Path(root)


def broken(path):
    return path.with_name(path.name + '.broken')


def read_json(path, default, keep=False):
    """The file's content, or default when it is missing or damaged: a power cut can leave a file empty,
    and that must not keep the app from starting. With keep (what the user entered, not a cache) a
    damaged file is set aside as <name>.broken, so that the next save does not overwrite it."""
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return default
    except ValueError:      # not JSON, or not even text
        if keep:
            try:
                os.replace(path, broken(path))
            except OSError:
                pass
        return default


def write_json(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as output:
        tmp = Path(output.name)
        try:
            json.dump(value, output, ensure_ascii=False, indent=2)
            output.flush()
            os.fsync(output.fileno())      # else a power cut can leave the new name on an empty file
            output.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def settings(root):
    return {'local': False, 'omni': '', 'codex_profiles': [], 'claude_profiles': [],
            'codexbar': False, 'snapshot': '', 'api_accounts': [],
            'minutes': 300, 'excluded': [], **read_json(root / 'settings.json', {}, keep=True)}


def sources_enabled(cfg):
    return any(cfg.get(key) for key in ('local', 'omni', 'codexbar', 'snapshot', 'api_accounts'))


class Store:
    def __init__(self, root):
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = root / 'history.sqlite3'
        with closing(self.connect()) as conn, conn:
            conn.executescript('''
                CREATE TABLE IF NOT EXISTS daily (account TEXT, metric TEXT, day TEXT, value REAL NOT NULL,
                    PRIMARY KEY(account,metric,day));
                CREATE TABLE IF NOT EXISTS labels (account TEXT PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS samples (account TEXT, minutes INTEGER, day TEXT, seen INTEGER, value REAL,
                    PRIMARY KEY(account,minutes,day));
                CREATE TABLE IF NOT EXISTS session_counters (account TEXT, session TEXT, metric TEXT, value REAL NOT NULL,
                    PRIMARY KEY(account,session,metric));
            ''')

    def connect(self):
        return sqlite3.connect(self.path, timeout=4)

    def save_days(self, rows):
        with closing(self.connect()) as conn, conn:
            conn.executemany('INSERT OR REPLACE INTO daily VALUES (?,?,?,?)', rows)

    def record(self, report, now):
        with closing(self.connect()) as conn, conn:
            labels = {**{item.key: item.title for item in report.accounts}, **report.labels}
            conn.executemany('INSERT OR REPLACE INTO labels VALUES (?,?)', labels.items())
            conn.executemany('INSERT OR REPLACE INTO daily VALUES (?,?,?,?)', report.days)
            for account in report.accounts:
                for item in account.windows:
                    if item.general and item.minutes in (300, 10080) and fresh(account, item, now):
                        seen = item.seen or account.seen
                        day = datetime.fromtimestamp(seen).date().isoformat()
                        conn.execute('''INSERT INTO samples VALUES (?,?,?,?,?) ON CONFLICT(account,minutes,day)
                                     DO UPDATE SET seen=excluded.seen,value=excluded.value WHERE seen<excluded.seen''',
                                     (account.key, item.minutes, day, seen, item.remaining))

    def session_totals(self, key, session, metrics, day):
        with closing(self.connect()) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            for metric, value in metrics.items():
                previous = conn.execute('SELECT value FROM session_counters WHERE account=? AND session=? AND metric=?',
                                        (key, session, metric)).fetchone()
                if not previous or value > previous[0]:
                    conn.execute('INSERT OR REPLACE INTO session_counters VALUES (?,?,?,?)', (key, session, metric, value))
                    if previous:
                        conn.execute('''INSERT INTO daily VALUES (?,?,?,?) ON CONFLICT(account,metric,day)
                                     DO UPDATE SET value=value+excluded.value''', (key, metric, day, value - previous[0]))

    def labels(self):
        with closing(self.connect()) as conn:
            return conn.execute('SELECT account,name FROM labels ORDER BY name,account').fetchall()

    def points(self, key, metric, start, end):
        with closing(self.connect()) as conn:
            if metric.startswith('quota:'):
                table, column, value = 'samples', 'minutes', int(metric.split(':')[1])
            else:
                table, column, value = 'daily', 'metric', metric
            return conn.execute(f'SELECT day,value FROM {table} WHERE account=? AND {column}=? AND day BETWEEN ? AND ? ORDER BY day',
                                (key, value, start, end)).fetchall()
