"""The data side of the app: refreshes, notifications and the state document the views and
the Plasma widget read. Qt Core only, so the background service never loads a GUI library;
the few GUI actions (a folder picker, opening the data folder) import their module on use."""

import json
import os
import re
import sys
import threading
import time
from datetime import date
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, QTimer, QUrl, Property, Signal, Slot

from . import __version__, autostart, claude_setup, i18n, update, usage_count, usage_view
from .local import SourceError
from .model import Report, fresh, pace
from .omni import combo_aliases, traffic, whoami
from .model import digest
from .service import (account_json, agents_detected, catalog, combine, hidden, icon_value, local_detected, profiles,
                      save_secrets, save_settings, tightest)
from .storage import read_json, shown_dir, write_json

ALIAS_INTERVAL = 1800   # seconds between OmniRoute call-log reads for combo aliases
DETECT_EVERY = 600     # seconds between checks of which tools and agents are installed
UPDATE_EVERY = 6 * 3600   # seconds between checks for a new version (the first one a minute after start)


def background(work):
    """Run ``work`` on a daemon thread at low CPU and I/O priority, so a refresh (log scans,
    network reads) yields to whatever the user is doing. Only that thread is lowered: the main
    thread keeps answering the widget, and windows started from it keep normal priority."""
    def run():
        if sys.platform.startswith('linux'):     # elsewhere the id would name a whole process
            try:
                os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)   # Linux: per thread
            except OSError:
                pass
        work()
    threading.Thread(target=run, daemon=True).start()


def desktop_notify(title, message, critical=False):
    """Freedesktop notification over D-Bus. Needed on Linux because a hidden QSystemTrayIcon
    (replaced by our own StatusNotifierItem) cannot show messages. Returns False if unavailable."""
    if not sys.platform.startswith('linux'):
        return False
    try:
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        hints = {'urgency': GLib.Variant('y', 2 if critical else 1),
                 'desktop-entry': GLib.Variant('s', autostart.APP_ID)}
        icon = str(Path(__file__).with_name('icon.svg'))
        bus.call_sync('org.freedesktop.Notifications', '/org/freedesktop/Notifications',
                      'org.freedesktop.Notifications', 'Notify',
                      GLib.Variant('(susssasa{sv}i)', ('AI Usage', 0, icon, title, message, [], hints, 10000)),
                      None, Gio.DBusCallFlags.NONE, 2000, None)
        return True
    except ImportError:
        pass
    except Exception:
        return False
    # without PyGObject: the same call through gdbus (part of GLib, present on every desktop)
    import subprocess
    try:
        icon = str(Path(__file__).with_name('icon.svg'))
        hints = "{'urgency': <byte %d>, 'desktop-entry': <'%s'>}" % (2 if critical else 1, autostart.APP_ID)
        return subprocess.run(['gdbus', 'call', '--session', '--dest', 'org.freedesktop.Notifications',
                               '--object-path', '/org/freedesktop/Notifications',
                               '--method', 'org.freedesktop.Notifications.Notify',
                               'AI Usage', '0', icon, title, message, '[]', hints, '10000'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False



class Backend(QObject):
    stateJsonChanged = Signal()
    showTab = Signal(str)
    _limits_done = Signal(str, object, object)
    _tokens_done = Signal(object)
    _omni_done = Signal(object)
    _progress = Signal(int, int)
    _omni_test_done = Signal(object)
    _detect_done = Signal(object)
    _router_test_done = Signal(str, object)
    _update_done = Signal(object)
    _usage_done = Signal(str)

    def __init__(self, service, demo=False):
        super().__init__()
        self.service = service
        self.demo = demo
        self.cfg = service.cfg
        self.accounts, self.notes = [], []
        self.tokens, self.omni = None, {}
        self.status = {'busy': False, 'scanning': False, 'updated': None, 'error': '', 'demo': demo}
        self.omni_test = {}
        self.router_tests = {}           # kind -> {'busy'} | {'ok', 'message'} for the settings' Test button
        self.router_traffic, self.router_errors = {}, {}
        self.catalog = None              # what the settings can offer (filled in the background)
        self.detected = {'local': {}, 'agents': {}}
        self._detected_at = -DETECT_EVERY
        self.dark = True
        self.font = ''
        self._state = self._core = '{}'
        self._dirty = False
        self._strings = {}           # language -> interface strings as JSON
        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(40)
        self._flush_timer.timeout.connect(self._flush)
        self._busy_tokens = False
        self._pending_tokens = None
        self._busy_omni = False
        self._pending_omni = False
        self._aliases_at = 0.0
        self.parts = {}            # 'local' / 'omni' -> last Report
        self._pending_parts = set()
        self.notified = read_json(service.root / 'notified.json', {}) if not demo else {}
        self.rev = 0                 # bumped on every publish; the Plasma widget polls by it
        self.icon = {'value': None, 'lines': []}
        self.plasmoid = False        # a Plasma widget is the front end (no tray icon of our own)
        try:
            self.motion = max(0.0, float(os.environ.get('AI_USAGE_MOTION', '1')))
        except ValueError:
            self.motion = 1.0
        self.on_icon = None
        self.on_notify = None
        self.on_open_window = None
        self.on_close_panel = None
        self.on_reopen_panel = None
        self.on_pick_profile = None      # service mode: the folder picker lives in the window client
        self.on_open_dir = None
        self.on_open_url = None          # service mode: no GUI library to open a link with
        self.service_mode = False        # the Plasma widget's background service
        # new versions: see update.py. Off with sample data (demo, smoke).
        self.update_state = {'status': 'idle', 'current': __version__, 'kind': '', 'page': update.PAGE}
        if autostart.package_family():
            self.update_state['kind'] = 'store'   # the Store updates it: nothing is checked here
        self._update_info = None
        self._update_failed = None       # a source update that could not be installed (report_update)
        self._update_done.connect(self._apply_update)
        self.update_timer = QTimer(self)
        self.update_timer.timeout.connect(lambda: self.check_update(manual=False))
        # a check the user asked for that couldn't reach the network: one quiet look a minute later
        self.update_retry = QTimer(self)
        self.update_retry.setSingleShot(True)
        self.update_retry.setInterval(60_000)
        self.update_retry.timeout.connect(lambda: self.check_update(manual=False))
        self.update_first = QTimer(self)
        self.update_first.setSingleShot(True)
        self.update_first.timeout.connect(self.start_updates)
        if not demo:
            # tests serve a newer version locally and need not wait a minute
            self.update_first.start(3000 if os.environ.get('AI_USAGE_UPDATE_FEED') else 60_000)
            QTimer.singleShot(2000, self.report_update)   # before the first check
        # the anonymous usage count (usage_count.py): the first look five minutes after start,
        # then every hour; the switch and the day are read each time
        self._usage_busy = False
        self._usage_done.connect(self._apply_usage)
        self.usage_timer = QTimer(self)
        self.usage_timer.timeout.connect(self.count_usage)
        if usage_count.allowed(demo):
            self.usage_timer.start(usage_count.EVERY * 1000)
            QTimer.singleShot(3000 if os.environ.get('AI_USAGE_PING_URL') else usage_count.FIRST * 1000, self.count_usage)
        self._limits_done.connect(self._apply_limits)
        self._tokens_done.connect(self._apply_tokens)
        self._omni_done.connect(self._apply_omni)
        self._progress.connect(self._apply_progress)
        self._omni_test_done.connect(self._apply_omni_test)
        self._detect_done.connect(self._apply_detect)
        self._router_test_done.connect(self._apply_router_test)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(max(30, int(self.cfg.get('refresh') or 60)) * 1000)
        self.publish()
        self._flush()

    # state ---------------------------------------------------------------------------

    @Property(str, notify=stateJsonChanged)
    def stateJson(self):
        return self._state

    def lang(self):
        return i18n.language(self.cfg.get('language', 'auto'))

    def t(self, key, *args):
        text = i18n.strings(self.lang()).get(key, key)
        return re.sub(r'%(\d)(?!\d)', lambda m: str(args[int(m.group(1)) - 1]) if 0 < int(m.group(1)) <= len(args) else m.group(0), text)

    def settings_json(self):
        cfg = {key: value for key, value in self.cfg.items()}
        cfg['hasOmniToken'] = bool(self.service.secrets.get('omni_token'))
        cfg['autostartSupported'] = autostart.supported() and not self.demo
        # the Microsoft Store build: Windows Settings turns its StartupTask on and off
        cfg['autostartStore'] = bool(autostart.package_family()) and not self.demo
        try:
            cfg['autostart'] = autostart.enabled()
        except OSError:
            cfg['autostart'] = False
        cfg['version'] = __version__
        cfg['update'] = self.update_state
        cfg['plasmoid'] = self.plasmoid
        cfg['dataDir'] = str(self.service.root)
        cfg['claudeSetup'] = self.claude_setup_info()
        tokens = self.service.secrets.get('router_tokens') or {}
        cfg['routers'] = [{**router, 'hasToken': bool(tokens.get(router.get('id')))} for router in self.cfg.get('routers') or []]
        keys = self.service.secrets.get('api_tokens') or {}
        cfg['api_accounts'] = [{**item, 'hasKey': bool(keys.get(item.get('id')))} for item in self.cfg.get('api_accounts') or []]
        cfg['catalog'] = self.catalog or {'routers': [], 'keys': [], 'local': [], 'agents': []}
        cfg['detected'] = self.detected
        cfg['routerTests'] = self.router_tests
        cfg['profiles'] = {}
        for agent in ('claude', 'codex'):
            default = profiles({}, agent)[0]
            cfg['profiles'][agent] = [{'path': str(path), 'default': path == default, 'exists': path.is_dir()}
                                      for path in profiles(self.cfg, agent)]
        return cfg

    def theme_dark(self):
        """Dark or light as chosen in the settings; 'system' follows what the front end saw."""
        theme = self.cfg.get('theme', 'system')
        return True if theme == 'dark' else False if theme == 'light' else self.dark

    def publish(self):
        """Mark the state changed. Changes that arrive together (a refresh finishes several
        parts within milliseconds) become one document and one revision."""
        self._dirty = True
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    def _flush(self):
        if not self._dirty:
            return
        self._dirty = False
        lang = self.lang()
        state = {'status': self.status, 'accounts': self.accounts, 'notes': self.notes, 'tokens': self.tokens,
                 'omni': {**self.omni, 'configured': bool(self.cfg.get('omni')) and bool(self.cfg.get('omni_traffic')),
                          'test': self.omni_test},
                 'routers': self.routers_json(),
                 'settings': self.settings_json(), 'lang': lang, 'locale': i18n.qt_locale(lang),
                 'dark': self.theme_dark(), 'font': self.font, 'icon': self.icon, 'motion': self.motion}
        self.rev += 1
        state['rev'] = self.rev
        # the bus serves the document without the interface strings (they change only with the
        # language and are fetched once); the views in this process get them inline
        self._core = json.dumps(state, ensure_ascii=False, default=str)
        self._state = '{"strings": ' + self.strings_text(lang) + ', ' + self._core[1:]
        self.stateJsonChanged.emit()

    def strings_text(self, lang=None):
        lang = lang if lang in i18n.LANGUAGES else self.lang()
        if lang not in self._strings:
            self._strings[lang] = json.dumps(i18n.strings(lang), ensure_ascii=False)
        return self._strings[lang]

    def state_text(self, strings=True):
        self._flush()
        return self._state if strings else self._core

    # refresh -------------------------------------------------------------------------

    @Slot()
    def refresh(self):
        """Read limits (local logins and OmniRoute in parallel, so a slow router never
        holds back the others), then token logs and OmniRoute traffic."""
        if self._pending_parts:
            return
        parts = ['local'] + (['omni'] if self.cfg.get('omni') or self.cfg.get('routers') else [])
        if 'omni' not in parts:
            self.parts.pop('omni', None)
        self._pending_parts = set(parts)
        self.status['busy'] = True
        self.status['error'] = ''
        self.publish()
        for part in parts:
            def work(part=part):
                try:
                    self._limits_done.emit(part, self.service.limits(parts=(part,)), None)
                except Exception as error:  # never let one failure stop the timer loop
                    self._limits_done.emit(part, None, f'{type(error).__name__}: {error}')
            background(work)
        self.refresh_tokens(scan=True)
        self.refresh_omni()
        self.detect()

    def detect(self):
        """What is installed here (existence checks only), for the settings' lists: at the
        first refresh and then every ten minutes, not with every refresh."""
        if self.demo or time.monotonic() - self._detected_at < DETECT_EVERY:
            return
        self._detected_at = time.monotonic()

        def work():
            result = {}
            try:
                if self.catalog is None:
                    result['catalog'] = catalog()
                result['local'], result['agents'] = local_detected(), agents_detected()
            except Exception:
                pass
            self._detect_done.emit(result)
        background(work)

    def _apply_detect(self, result):
        if 'catalog' in result:
            self.catalog = result['catalog']
        changed = False
        for name in ('local', 'agents'):
            if name in result and result[name] != self.detected.get(name):
                self.detected[name] = result[name]
                changed = True
        if changed or 'catalog' in result:
            self.publish()

    def routers_json(self):
        """Routers whose traffic can be shown, OmniRoute first, and what each returned."""
        out = []
        if self.cfg.get('omni') and self.cfg.get('omni_traffic'):
            out.append({'id': 'omni', 'kind': 'omniroute', 'name': 'OmniRoute'})
        names = {item['kind']: item['name'] for item in (self.catalog or {}).get('routers', [])}
        for router in self.cfg.get('routers') or []:
            if router.get('traffic', True):
                out.append({'id': router['id'], 'kind': router['kind'], 'name': names.get(router['kind'], router['kind'])})
        return {'list': out, 'traffic': self.router_traffic, 'errors': self.router_errors}

    def _apply_limits(self, part, report, error):
        self._pending_parts.discard(part)
        self.status['busy'] = bool(self._pending_parts)
        if not self._pending_parts:
            self.status['updated'] = int(time.time())
        if error:
            self.status['error'] = error
        if report is not None:
            self.parts[part] = report
            merged = Report()
            for name in ('local', 'omni'):
                if name in self.parts:
                    merged.accounts.extend(self.parts[name].accounts)
                    merged.notes.extend(self.parts[name].notes)
            # one login read here and through a router is one card (notifications below still see both parts)
            merged.accounts = combine(merged.accounts)
            order = {'claude': 0, 'codex': 1}
            merged.accounts.sort(key=lambda item: (order.get(item.agent, 2), item.source.startswith('OmniRoute'),
                                                item.provider.lower(), item.source, item.name))
            now = int(time.time())
            excluded = set(self.cfg.get('excluded') or [])
            self.report = merged
            self.accounts = [account_json(account, now, excluded) for account in merged.accounts]
            self.notes = merged.notes
            self.update_icon()
            self.check_notifications(report, now, excluded)   # only the part that just arrived
        self.publish()

    def update_icon(self):
        report = getattr(self, 'report', None)
        if report is None:
            return
        now = int(time.time())
        excluded = hidden(report.accounts, self.cfg.get('excluded'))
        value = icon_value(report.accounts, now, self.cfg.get('icon', 'min'), self.cfg.get('minutes', 300), excluded,
                           self.cfg.get('icon_window', 'both'))
        lines = []
        for account in report.accounts:
            parts = [f'{self.t("win.session" if window.minutes == 300 else "win.weekly")} %{window.remaining:.0f}'
                     for window in account.windows if window.general and fresh(account, window, now)]
            if parts:
                lines.append(f'{account.provider} {account.plan}: ' + ' · '.join(parts))
        lines = lines[:12] or [self.t('tray.none')]
        # the window the Limits tab shows on top: the same choice as the icon's 'min' mode
        chosen = tightest(report.accounts, now, excluded, self.cfg.get('icon_window', 'both'))
        top = None
        if chosen:
            top = {'key': chosen['account'].key, 'window': chosen['account'].windows.index(chosen['window']),
                   'skipped': chosen['skipped'], 'opens': chosen['opens'], 'allUsed': chosen['all_used']}
            if chosen['skipped'] and self.cfg.get('icon', 'min') == 'min':      # 'average' counts them
                lines.append(self.t('tray.skipped', chosen['skipped']))
        self.icon = {'value': value, 'lines': lines, 'tightest': top}
        if self.on_icon is not None:
            self.on_icon(value, '\n'.join(self.icon['lines']))

    def refresh_tokens(self, scan=False, reprice=False):
        """Local logs only: scan new lines, then rebuild the report for the current filter."""
        if self._busy_tokens:
            pending = self._pending_tokens or {'scan': False, 'reprice': False}
            self._pending_tokens = {'scan': pending['scan'] or scan, 'reprice': pending['reprice'] or reprice}
            return
        self._busy_tokens = True
        period, agent, route = self.cfg.get('period', '30d'), self.cfg.get('agent', 'all'), self.cfg.get('route', 'all')

        def work():
            result = {}
            try:
                if scan:
                    self._progress.emit(0, -1)
                    self.service.scan(progress=lambda done, total: self._progress.emit(done, total))
                if scan or reprice or self.service.prices is None:
                    self.service.load_prices(online=scan and not self.demo)
                result['tokens'] = self.service.token_report(period, agent, route)
            except Exception as error:
                result['error'] = f'{type(error).__name__}: {error}'
            self._tokens_done.emit(result)
        background(work)

    def _apply_progress(self, done, total):
        self.status['scanning'] = total != 0 and done < total if total > 0 else total < 0
        self.status['scanDone'], self.status['scanTotal'] = done, max(total, 0)
        if total > 50 or total < 0 or done == total:
            if total <= 0 or done == total or done % 25 == 0:
                self.publish()

    def _apply_tokens(self, result):
        self._busy_tokens = False
        self.status['scanning'] = False
        if result.get('tokens') is not None:
            self.tokens = result['tokens']
        if result.get('error'):
            self.status['error'] = result['error']
        self.publish()
        if self._pending_tokens:
            pending, self._pending_tokens = self._pending_tokens, None
            self.refresh_tokens(**pending)

    def refresh_omni(self):
        """OmniRoute's traffic view and combo aliases, and the other routers' traffic, in their
        own thread."""
        if not self.cfg.get('omni') and not self.cfg.get('routers'):
            if self.omni or self.router_traffic:
                self.omni, self.router_traffic, self.router_errors = {}, {}, {}
                self.publish()
            return
        if self._busy_omni:
            self._pending_omni = True
            return
        self._busy_omni = True
        address, token = self.cfg.get('omni', ''), self.service.secrets.get('omni_token', '')
        period, with_traffic = self.cfg.get('period', '30d'), bool(self.cfg.get('omni_traffic')) and bool(address)
        aliases_due = bool(address) and time.time() - self._aliases_at > ALIAS_INTERVAL
        routers = [dict(item) for item in self.cfg.get('routers') or [] if item.get('traffic', True)]
        router_tokens = dict(self.service.secrets.get('router_tokens') or {})

        def work():
            result = {'routers': {}, 'router_errors': {}}
            try:
                collect(result)
            finally:                   # whatever happens, the busy flag is cleared and the next refresh runs
                self._omni_done.emit(result)

        def collect(result):
            if routers:
                from .routers import refused, remember_refusal, routers as kinds
                found = kinds()
                first, last, _ = usage_view.period_range(period, date.today(), self.service.tokens.first_day())
                for router in routers:
                    kind = found.get(router.get('kind'))
                    if kind is None or kind.traffic is None:
                        continue
                    key = router_tokens.get(router['id'], '')     # not 'token': that is OmniRoute's, below
                    if refused(router['id'], key):           # never resend a refused key on its own
                        result['router_errors'][router['id']] = self.t('router.refused', kind.name)
                        continue
                    try:
                        result['routers'][router['id']] = kind.traffic(router['url'], key, period,
                                                                       first.isoformat(), last.isoformat())
                    except SourceError as error:
                        remember_refusal(router['id'], key, error)
                        result['router_errors'][router['id']] = str(error)
                    except Exception as error:
                        result['router_errors'][router['id']] = f'{kind.name}: {type(error).__name__}'
            if aliases_due:
                try:
                    result['aliases'] = dict(self.service.auto_aliases) if self.demo else combo_aliases(address, token)
                except Exception:      # any failure: retried later, never a dead worker
                    result['aliases_failed'] = True
            if with_traffic:
                try:
                    first, last, _ = usage_view.period_range(period, date.today(), self.service.tokens.first_day())
                    source = self.service.omni_traffic if self.demo else (lambda *args: traffic(address, token, *args))
                    result['traffic'] = source(period, first.isoformat(), last.isoformat())
                except SourceError as error:
                    result['error'] = str(error)
                except Exception as error:
                    result['error'] = f'{type(error).__name__}: {error}'
        background(work)

    def _apply_omni(self, result):
        self._busy_omni = False
        if result.get('aliases_failed'):
            self._aliases_at = time.time() - ALIAS_INTERVAL + 300   # try again in 5 minutes
        if 'aliases' in result:
            self._aliases_at = time.time()
            if result['aliases'] != self.service.auto_aliases:
                self.service.auto_aliases = result['aliases']
                if not self.demo:
                    try:
                        write_json(self.service.root / 'aliases-auto.json', result['aliases'])
                    except OSError:
                        pass
                self.refresh_tokens(reprice=True)
        # one missed read (OmniRoute busy for a moment, or the computer just woke up) keeps the last
        # traffic and says nothing; the error shows once the next read fails too
        if 'error' in result and 'traffic' not in result:
            self._omni_misses = getattr(self, '_omni_misses', 0) + 1
            kept = {'traffic': self.omni['traffic']} if 'traffic' in (self.omni or {}) else {}
            self.omni = {**kept, 'error': result['error']} if self._omni_misses >= 2 or not kept else kept
        else:
            self._omni_misses = 0
            self.omni = {key: value for key, value in result.items() if key in ('traffic', 'error')}
        self.router_traffic, self.router_errors = result.get('routers', {}), result.get('router_errors', {})
        self.publish()
        if self._pending_omni:
            self._pending_omni = False
            self.refresh_omni()

    # notifications -------------------------------------------------------------------

    def check_notifications(self, report, now, excluded):
        if not self.cfg.get('notify') or self.on_notify is None:
            return
        levels = sorted(int(level) for level in self.cfg.get('notify_levels') or [80, 95])
        changed = False
        # one login can appear twice (direct CLI and through OmniRoute): alert once per identity, and
        # not at all when its card is left out of the icon through any of its copies
        every = [item for part in self.parts.values() for item in part.accounts]
        off = {item.identity for item in every if item.identity and item.key in excluded}
        others = [item for part in self.parts.values() if part is not report for item in part.accounts]
        seen = {item.identity for item in others if item.identity and not item.stale and item.key not in excluded}
        for account in report.accounts:
            if (account.key in excluded or account.stale or (account.identity and account.identity in seen)
                    or (account.identity and account.identity in off)):
                continue
            if account.identity:
                seen.add(account.identity)
            for window in account.windows:
                if not window.general or not fresh(account, window, now) or not window.reset:
                    continue
                kind = self.t('win.session') if window.minutes == 300 else self.t('win.weekly')
                base = f'{account.key}:{window.minutes}:{window.reset // 600}'
                crossed = [level for level in levels if window.used >= level]
                if crossed and self.notified.get(base, 0) < crossed[-1]:
                    self.notified[base] = crossed[-1]
                    changed = True
                    self.on_notify(self.t('notify.title'), self.t('notify.level', account.provider, kind,
                                   f'%{window.used:.0f}', self._span(window.reset - now)), window.used >= 95)
                info = pace(window, now)
                key = base + ':pace'
                if info and info['exhausts'] and window.used >= 50 and not self.notified.get(key):
                    self.notified[key] = 1
                    changed = True
                    when = time.strftime('%H:%M', time.localtime(info['exhausts']))
                    self.on_notify(self.t('notify.title'), self.t('notify.exhausts', account.provider, kind, when), False)
        if changed and not self.demo:
            cutoff = (now - 8 * 86400) // 600
            self.notified = {k: v for k, v in self.notified.items() if int(k.split(':')[2]) >= cutoff}
            try:
                write_json(self.service.root / 'notified.json', self.notified)
            except OSError:
                pass

    def _span(self, seconds):
        seconds = max(0, int(seconds))
        days, hours, minutes = seconds // 86400, seconds % 86400 // 3600, seconds % 3600 // 60
        if days:
            return self.t('span.dh', days, hours)
        if hours:
            return self.t('span.hm', hours, minutes)
        return self.t('span.m', max(1, minutes))

    # slots used by QML ---------------------------------------------------------------

    def save(self):
        if not self.demo:
            save_settings(self.service.root, self.cfg)

    @Slot(str, 'QVariant')
    def setOption(self, key, value):
        if key not in self.cfg or key in ('omni', 'aliases', 'excluded', 'codex_profiles', 'claude_profiles', 'routers',
                                          'api_accounts', 'local_quota', 'agents_off'):
            return
        self.cfg[key] = value
        self.save()
        if key == 'refresh':
            self.timer.start(max(30, int(value or 60)) * 1000)
        if key in ('claude', 'codex', 'local', 'omni_traffic'):
            QTimer.singleShot(0, self.refresh)
        elif key == 'tokens':
            self.refresh_tokens(scan=True)
        elif key in ('icon', 'icon_window'):
            self.update_icon()
        elif key == 'update_check' and not self.demo:
            self.update_timer.stop()
            if value:
                self.update_timer.start(UPDATE_EVERY * 1000)
                self.check_update(manual=False)
        if key != 'tab':
            self.publish()

    @Slot(str, str, str)
    def setTokenFilter(self, period, agent, route):
        self.cfg.update(period=period, agent=agent, route=route)
        self.save()
        self.publish()
        self.refresh_tokens()
        self.refresh_omni()

    @Slot(str, bool)
    def setIncluded(self, key, on):
        # a card made of several copies of one login turns them all on or off
        keys = next((account.get('keys') or [key] for account in self.accounts if account['key'] == key), [key])
        excluded = [item for item in self.cfg.get('excluded') or [] if item not in keys]
        if not on:
            excluded.extend(keys)
        self.cfg['excluded'] = excluded
        self.save()
        for account in self.accounts:
            if account['key'] == key:
                account['included'] = on
        self.update_icon()
        self.publish()

    @Slot(str, str)
    def setAlias(self, model, target):
        aliases = dict(self.cfg.get('aliases') or {})
        if target.strip():
            aliases[model.lower()] = target.strip()
        else:
            aliases.pop(model.lower(), None)
        self.cfg['aliases'] = aliases
        self.save()
        self.publish()
        self.refresh_tokens(reprice=True)

    @Slot(str, str)
    def setOmni(self, url, token):
        url = url.strip().rstrip('/')
        if url:
            from .omni import validate_url
            try:
                url = validate_url(url)
            except ValueError as error:
                self.omni_test = {'ok': False, 'message': str(error)}
                self.publish()
                return
        self.cfg['omni'] = url
        if token.strip():
            self.service.secrets['omni_token'] = token.strip()
        if not url:
            self.service.secrets.pop('omni_token', None)
        if not self.demo:
            save_secrets(self.service.root, {k: v for k, v in self.service.secrets.items()
                                             if not (k == 'omni_token' and os.environ.get('AI_USAGE_OMNI_TOKEN'))})
        self.omni_test = {}
        self._aliases_at = 0.0
        self.save()
        self.publish()
        self.refresh()

    @Slot(str, str)
    def testOmni(self, url, token):
        token = token.strip() or self.service.secrets.get('omni_token', '')
        self.omni_test = {'busy': True}
        self.publish()

        def work():
            try:
                info = whoami(url.strip() or self.cfg.get('omni', ''), token)
                scope = self.t('test.scope', info['scope']) if info.get('scope') else ''
                self._omni_test_done.emit({'ok': True, 'message': self.t('test.ok', info['connections'], scope)})
            except (SourceError, ValueError) as error:
                self._omni_test_done.emit({'ok': False, 'message': str(error)})
            except Exception as error:     # the Test button never stays busy
                self._omni_test_done.emit({'ok': False, 'message': f'OmniRoute: {type(error).__name__}'})
        background(work)

    def _apply_omni_test(self, result):
        self.omni_test = result
        self.publish()

    @Slot(str)
    def addProfile(self, agent):
        if self.on_pick_profile:
            self.on_pick_profile(agent)
            return
        if self.on_close_panel:
            self.on_close_panel()
        start = str(profiles({}, agent)[0].parent)
        from PySide6.QtWidgets import QFileDialog
        path = QFileDialog.getExistingDirectory(None, self.t('set.pickProfile', 'Claude Code' if agent == 'claude' else 'Codex'), start)
        if path:
            items = list(self.cfg.get(f'{agent}_profiles') or [])
            if path not in items:
                items.append(path)
            self.cfg[f'{agent}_profiles'] = items
            self.save()
            self.refresh()
        self.publish()
        if self.on_reopen_panel:
            self.on_reopen_panel()

    @Slot(str, str)
    def addProfilePath(self, agent, path):
        """A folder picked in the window client (the service itself has no dialogs)."""
        if agent not in ('claude', 'codex'):
            return
        try:
            folder = Path(path).expanduser().resolve()
        except (OSError, RuntimeError):
            return
        if not folder.is_dir():
            return
        items = list(self.cfg.get(f'{agent}_profiles') or [])
        if str(folder) not in items:
            items.append(str(folder))
            self.cfg[f'{agent}_profiles'] = items
            self.save()
            self.refresh()
        self.publish()

    @Slot(str, str)
    def removeProfile(self, agent, path):
        self.cfg[f'{agent}_profiles'] = [item for item in self.cfg.get(f'{agent}_profiles') or []
                                         if str(Path(item).expanduser().resolve()) != path and item != path]
        self.save()
        self.publish()
        self.refresh()

    # routers, API keys, local logins, agent logs ------------------------------------------

    def _save_secrets(self):
        if not self.demo:
            save_secrets(self.service.root, {k: v for k, v in self.service.secrets.items()
                                             if not (k == 'omni_token' and os.environ.get('AI_USAGE_OMNI_TOKEN'))})

    def _router_kind(self, kind):
        from .routers import routers
        return routers().get(kind)

    @Slot(str, str, str)
    def addRouter(self, kind, url, token):
        """Add (or update: same kind and address) a router of another kind than OmniRoute."""
        from .omni import validate_url
        found = self._router_kind(kind)
        try:
            url = validate_url(url)
        except ValueError as error:
            self.router_tests[kind] = {'ok': False, 'message': str(error)}
            self.publish()
            return
        if found is None:
            self.router_tests[kind] = {'ok': False, 'message': self.t('router.unknown')}
            self.publish()
            return
        routers = [dict(item) for item in self.cfg.get('routers') or []]
        same = next((item for item in routers if item.get('kind') == kind and item.get('url') == url), None)
        if same is None:
            same = {'id': digest('router', kind, url, time.time())[:12], 'kind': kind, 'url': url,
                    'traffic': found.traffic is not None}
            routers.append(same)
        if token.strip():
            self.service.secrets.setdefault('router_tokens', {})[same['id']] = token.strip()
            self._save_secrets()
        self.cfg['routers'] = routers
        self.router_tests.pop(kind, None)
        self.save()
        self.publish()
        self.refresh()

    @Slot(str)
    def removeRouter(self, rid):
        from .routers import forget_refusal
        forget_refusal(rid)
        self.cfg['routers'] = [item for item in self.cfg.get('routers') or [] if item.get('id') != rid]
        if (self.service.secrets.get('router_tokens') or {}).pop(rid, None) is not None:
            self._save_secrets()
        self.router_traffic.pop(rid, None)
        self.router_errors.pop(rid, None)
        self.save()
        self.publish()
        self.refresh()

    @Slot(str, str, str)
    def testRouter(self, kind, url, token):
        """Check an address and key once. Never retried: some routers ban an address after a
        few wrong keys."""
        found = self._router_kind(kind)
        if found is None:
            return
        saved = next((item for item in self.cfg.get('routers') or [] if item.get('kind') == kind
                      and item.get('url') == url.strip().rstrip('/')), None)
        token = token.strip() or (self.service.secrets.get('router_tokens') or {}).get(saved['id'] if saved else '', '')
        self.router_tests[kind] = {'busy': True}
        self.publish()

        rid = saved['id'] if saved else ''

        def work():
            from .routers import forget_refusal, remember_refusal
            try:
                self._router_test_done.emit(kind, {'ok': True, 'message': str(found.whoami(url.strip(), token))})
                if rid:
                    forget_refusal(rid)         # the user tried it once by hand and it works again
            except SourceError as error:
                if rid:
                    remember_refusal(rid, token, error)
                self._router_test_done.emit(kind, {'ok': False, 'message': str(error)})
            except Exception as error:
                self._router_test_done.emit(kind, {'ok': False, 'message': f'{found.name}: {type(error).__name__}'})
        background(work)

    def _apply_router_test(self, kind, result):
        self.router_tests[kind] = result
        self.publish()

    @Slot(str, str, str, str)
    def addApiKey(self, provider, label, key, options):
        """Connect an API key of an ``ai_usage.quota`` service. ``options`` is a JSON object
        (a region, a team id) as the service's reader lists them."""
        from .quota import providers
        found = providers().get(provider)
        key = key.strip()
        if found is None or found.kind != 'key' or not key:
            return
        try:
            extra = json.loads(options or '{}')
        except ValueError:
            extra = {}
        allowed = {option[0] if isinstance(option, tuple) else option for option in found.options}
        extra = {name: str(value) for name, value in (extra if isinstance(extra, dict) else {}).items()
                 if name in allowed and isinstance(value, (str, int, float)) and str(value).strip()}
        accounts = [dict(item) for item in self.cfg.get('api_accounts') or []]
        cid = digest('api', provider, time.time())[:12]
        accounts.append({'id': cid, 'provider': provider, 'label': label.strip()[:40], 'options': extra})
        self.service.secrets.setdefault('api_tokens', {})[cid] = key
        self._save_secrets()
        self.cfg['api_accounts'] = accounts
        self.save()
        self.publish()
        self.refresh()

    @Slot(str)
    def removeApiKey(self, cid):
        self.cfg['api_accounts'] = [item for item in self.cfg.get('api_accounts') or [] if item.get('id') != cid]
        if (self.service.secrets.get('api_tokens') or {}).pop(cid, None) is not None:
            self._save_secrets()
        self.save()
        self.publish()
        self.refresh()

    @Slot(str, bool)
    def setLocalQuota(self, pid, on):
        """Turn one local-login reader on or off (each reads another program's stored login)."""
        chosen = [item for item in self.cfg.get('local_quota') or [] if item != pid]
        if on:
            chosen.append(pid)
        self.cfg['local_quota'] = chosen
        self.save()
        self.publish()
        self.refresh()

    @Slot(str, bool)
    def setAgentLogs(self, agent, on):
        off = [item for item in self.cfg.get('agents_off') or [] if item != agent]
        if not on:
            off.append(agent)
        self.cfg['agents_off'] = off
        self.save()
        self.publish()
        self.refresh_tokens(scan=on)       # hide or show its history right away

    @Slot(bool)
    def setAutostart(self, on):
        try:
            autostart.enable() if on else autostart.disable()
        except OSError as error:
            self.status['error'] = str(error)
        self.publish()

    @Slot()
    def rescan(self):
        self._detected_at = -DETECT_EVERY      # "Scan logs" also looks for newly installed tools
        self.refresh_tokens(scan=True)
        self.detect()

    def claude_setup_info(self):
        # a few file checks, at most every few seconds (the document is rebuilt often)
        now = time.monotonic()
        if now - getattr(self, '_claude_seen', (-99, None))[0] > 5:
            self._claude_seen = (now, claude_setup.find())
        found = self._claude_seen[1]
        claude = [account for account in self.accounts if account.get('agent') == 'claude']
        return {'installed': bool(found), 'command': claude_setup.shown_command(found),
                'failed': getattr(self, '_claude_setup_failed', False),
                # Claude is on but no Claude account shows at all (no Claude Code on this computer,
                # or never signed in), or one shows without a sign-in
                'missing': bool(self.cfg.get('claude')) and not claude,
                'signedOut': any(account.get('error') == 'claude_no_login' for account in claude)}

    @Slot()
    def setupClaude(self):
        """Opens a terminal that installs Claude Code if it is missing and starts its sign-in."""
        if self.demo:
            return
        self._claude_setup_failed = not claude_setup.open_terminal()
        self._claude_seen = (-99, None)
        self.publish()

    @Slot()
    def openDataDir(self):
        root = shown_dir(self.service.root, autostart.package_family())
        if self.on_open_dir:
            self.on_open_dir(str(root))
        else:
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(root)))

    @Slot()
    def openStartupSettings(self):
        """Windows Settings > Apps > Startup, where the Store build's start at sign-in is set."""
        self.open_url('ms-settings:startupapps')

    @Slot(str)
    def openWindow(self, tab):
        if self.on_open_window:
            self.on_open_window(tab)

    @Slot()
    def closePanel(self):
        if self.on_close_panel:
            self.on_close_panel()

    @Slot()
    def quit(self):
        QCoreApplication.instance().quit()

    # new versions --------------------------------------------------------------------

    def open_url(self, url):
        if self.on_open_url:
            self.on_open_url(url)
        else:
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl(url))

    def set_update(self, **changes):
        self.update_state = {**self.update_state, **changes}
        line = ' '.join(f'{k}={v}' for k, v in changes.items() if k != 'percent' or v == 100)
        if line:
            update.log(line)
        self.publish()

    def report_update(self):
        """A source update ran while the app was closed (update.install_source): say how it went."""
        result = update.take_result()
        if not result:
            return
        update.log('result ' + ' '.join(result) + f' (running {__version__})')
        if result[0] == 'failed':
            self._update_failed = result[1]
            self.set_update(status='error', error='rolledback', detail=f'install.sh: {result[2] if len(result) > 2 else "?"}')
            text = self.t('notify.updateFailed', result[1])
        elif result[1] == __version__:
            text = self.t('notify.updatedWidget' if self.service_mode or self.plasmoid else 'notify.updated', result[1])
        else:
            return
        if self.on_notify:
            self.on_notify(self.t('notify.title'), text, False)

    def start_updates(self):
        self.update_state['kind'] = update.kind(service=self.service_mode or self.plasmoid)
        if self.update_state['kind'] == 'store':
            self.publish()
        elif self.cfg.get('update_check', True):
            self.check_update(manual=False)
            self.update_timer.start(UPDATE_EVERY * 1000)
        else:
            self.publish()

    def check_update(self, manual):
        if (self.demo or self.update_state['status'] in ('checking', 'downloading', 'installing')
                or self.update_state.get('kind') == 'store'):
            return
        if not self.update_state.get('kind'):
            self.update_state['kind'] = update.kind(service=self.service_mode or self.plasmoid)
        before = self.update_state['status']
        self.set_update(status='checking', error='', detail='')

        def work():
            try:
                self._update_done.emit({'checked': update.check()})
            except update.UpdateError as error:
                self._update_done.emit({'error': error, 'manual': manual, 'before': before, 'check': True})
            except Exception as error:   # never let a check take the app down
                self._update_done.emit({'error': update.UpdateError('failed', error), 'manual': manual, 'before': before,
                                        'check': True})
        background(work)

    def count_usage(self):
        if self._usage_busy or not usage_count.allowed(self.demo) or self.cfg.get('usage_count') is False:
            return
        day = usage_count.today()
        if self.cfg.get('usage_day') == day:
            return
        if not self.cfg.get('usage_id'):
            self.cfg['usage_id'] = usage_count.new_id()
            self.save()
        self._usage_busy = True
        install_id = self.cfg['usage_id']
        background(lambda: self._usage_done.emit(day if usage_count.send(install_id) else ''))

    def _apply_usage(self, day):
        self._usage_busy = False
        if day:
            self.cfg['usage_day'] = day
            self.save()

    @Slot()
    def checkUpdate(self):
        self.check_update(manual=True)

    @Slot()
    def installUpdate(self):
        kind, info = self.update_state.get('kind'), self._update_info
        item = update.entry(info, kind) if info else None
        if self.demo or kind == 'store' or self.update_state['status'] in ('checking', 'downloading', 'installing'):
            return
        if not item or not update.newer(info['version']):
            self.open_url(update.PAGE)     # an .rpm, a source install, the service: the release page
            return
        self.set_update(status='downloading', percent=0, error='', detail='')
        last = [-1]

        def progress(done, size):
            percent = int(done * 100 / size) if size else 0
            if percent != last[0]:
                last[0] = percent
                self._update_done.emit({'percent': percent})

        def work():
            folder = None
            try:
                folder = update.folder_for(kind)
                file = update.download(item, folder, progress)
                self._update_done.emit({'stage': 'installing'})
                update.install(kind, file, item)
                self._update_done.emit({'installed': True})
            except Exception as error:
                if kind in ('mac', 'windows', 'source') and folder is not None:
                    import shutil
                    shutil.rmtree(folder, ignore_errors=True)
                self._update_done.emit({'error': error if isinstance(error, update.UpdateError)
                                        else update.UpdateError('failed', error), 'manual': True})
        threading.Thread(target=work, daemon=True).start()

    def _apply_update(self, result):
        if 'percent' in result:
            if self.update_state['status'] == 'downloading':
                self.set_update(percent=result['percent'])
        elif 'stage' in result:
            self.set_update(status='installing')
        elif 'installed' in result:
            # a helper starts the new version once this process has ended
            QTimer.singleShot(200, QCoreApplication.instance().quit)
        elif 'error' in result:
            error = result['error']
            offline = result.get('check') and error.code == 'net'
            if result.get('manual'):
                # 'offline': the check couldn't reach GitHub; says so without the system's error text
                self.set_update(status='error', error='offline' if offline else error.code, detail=error.detail)
                if offline:
                    self.update_retry.start()
            else:   # a check in the background that failed (offline): no alarm, as it was
                self.set_update(status=result.get('before') if result.get('before') not in (None, 'checking') else 'idle')
        elif 'checked' in result:
            info = result['checked']
            self._update_info = info
            version = info['version']
            if not update.newer(version):
                self.set_update(status='none', version=version, newer=False, checkedAt=int(time.time()))
                return
            item = update.entry(info, self.update_state['kind'])
            self.set_update(status='available', version=version, newer=True, checkedAt=int(time.time()),
                            installable=bool(item))
            if self.cfg.get('update_announced') != version:
                self.cfg['update_announced'] = version
                self.save()
                if self.on_notify:
                    self.on_notify(self.t('notify.title'), self.t('notify.update', version), False)
            if os.environ.get('AI_USAGE_UPDATE_FEED') and os.environ.get('AI_USAGE_UPDATE_AUTO') == '1' \
                    and version != self._update_failed:
                self.installUpdate()      # tests only: the button, pressed for them (not again after a failure)
