"""ai-usage: tray app, plus a command line for scripts, status bars and diagnostics."""

import argparse
import os
import sys
import tempfile
from pathlib import Path


def human(value):
    for limit, suffix in ((1e12, 'T'), (1e9, 'B'), (1e6, 'M'), (1e3, 'K')):
        if abs(value) >= limit:
            return f'{value / limit:.1f}{suffix}'
    return str(int(value))


def print_status(snapshot):
    if not snapshot['accounts']:
        print('Hesap bulunamadı. Claude Code için: claude · Codex için: codex login · OmniRoute: uygulamanın Ayarlar sekmesi')
    for account in snapshot['accounts']:
        head = ' · '.join(filter(None, [account['provider'], account['plan'], account['name']]))
        state = ' [eski]' if account['stale'] else ''
        print(f'{head}{state}')
        if account['error']:
            print(f'  ! {account["error"]} {account["note"]}'.rstrip())
        for window in account['windows']:
            pace = window.get('pace') or {}
            extra = ' · bu hızla sıfırlanmadan biter' if pace.get('exhausts') else ''
            print(f'  {window["label"]:<20} {"%" + format(window["used"], ".1f"):>6} kullanıldı{extra}')
    for note in snapshot['notes']:
        print(f'not: {note}')
    tokens = snapshot['tokens']
    totals = tokens['totals']
    print(f'\nTokenlar ({tokens["first"]} → {tokens["last"]}): {human(totals["tokens"])}'
          f' · API karşılığı ≈ ${totals["cost"]:,.2f}'
          + (f' · fiyatsız {human(totals["unpriced"])}' if totals['unpriced'] else ''))
    for model in tokens['models'][:8]:
        cost = '–' if model['cost'] is None else f'${model["cost"]:,.2f}'
        route = '' if model['route'] == 'direct' else f' @{model["route"]}'
        print(f'  {model["name"] + route:<28} {human(model["tokens"]):>8} {cost:>12}')


def doctor(root):
    from . import limits, scanner
    from .service import load_settings, profiles
    cfg = load_settings(root)
    print(f'Veri klasörü: {root}')
    for agent in ('claude', 'codex'):
        for profile in profiles(cfg, agent):
            print(f'\n[{agent}] {profile} ({"var" if profile.is_dir() else "yok"})')
            if not profile.is_dir():
                print('  giriş yapılmamış: ' + ('claude komutuyla giriş yapın' if agent == 'claude' else 'codex login'))
                continue
            try:
                account = limits.fetch_claude(profile) if agent == 'claude' else limits.fetch_codex(profile)
                print(f'  limitler: tamam ({account.plan}, {len(account.windows)} pencere)')
            except limits.LimitError as error:
                print(f'  limitler: {error.code} {error.detail}'.rstrip())
            roots = scanner.log_roots([str(profile)] if agent == 'claude' else [],
                                      [str(profile)] if agent == 'codex' else [])
            print(f'  kayıt dosyası: {len(scanner.list_logs(roots))}')
    if cfg.get('omni'):
        from .omni import whoami
        from .service import load_secrets
        try:
            info = whoami(cfg['omni'], load_secrets(root).get('omni_token', ''))
            print(f'\n[omniroute] {cfg["omni"]}: tamam, {info["connections"]} bağlantı, yetki {info.get("scope")}')
        except Exception as error:
            print(f'\n[omniroute] {cfg["omni"]}: {error}')
    doctor_sources(root, cfg)


def doctor_sources(root, cfg):
    """The pluggable sources: other agents' logs, routers, API keys and other tools' logins.
    Only what the user turned on is asked over the network; secrets are never printed."""
    from . import logs, quota, routers
    from .local import SourceError
    from .service import load_secrets
    secrets = load_secrets(root)
    off = set(cfg.get('agents_off') or [])
    print('\n[diğer ajanların token kayıtları]' + ('' if cfg.get('tokens') else ' (token taraması kapalı)'))
    for agent, source in sorted(logs.sources().items()):
        try:
            files = len(list(source.files()))
        except OSError as error:
            files = f'okunamadı ({error.strerror})'
        mark = '' if source.verified else ' · burada denenmedi'
        print(f'  {source.name}: {files} dosya{" · kapalı" if agent in off else ""}{mark}')
    kinds = routers.routers()
    for router in cfg.get('routers') or []:
        kind = kinds.get(router.get('kind'))
        if kind is None:
            print(f'\n[{router.get("kind")}] bilinmeyen tür')
            continue
        token = (secrets.get('router_tokens') or {}).get(router.get('id'), '')
        try:
            print(f'\n[{kind.name}] {router["url"]}: tamam, {kind.whoami(router["url"], token)}')
        except SourceError as error:
            print(f'\n[{kind.name}] {router["url"]}: {error}')
        except Exception as error:
            print(f'\n[{kind.name}] {router["url"]}: {type(error).__name__}')
    readers = quota.providers()
    for connection in cfg.get('api_accounts') or []:
        provider = readers.get(connection.get('provider'))
        if provider is None or provider.kind != 'key':
            continue
        secret = (secrets.get('api_tokens') or {}).get(connection.get('id'), '')
        label = connection.get('label') or connection.get('id')
        print(f'\n[{provider.name} · {label}] ' + doctor_read(provider, lambda: provider.read(
            secret, {**(connection.get('options') or {}), 'id': connection.get('id')})))
    chosen = set(cfg.get('local_quota') or [])
    print('\n[diğer araçların oturumları]')
    for pid, provider in sorted(readers.items()):
        if provider.kind != 'local':
            continue
        try:
            here = bool(provider.detect and provider.detect())
        except Exception:
            here = False
        line = f'  {provider.name}: {"bulundu" if here else "yok"}'
        if pid in chosen:
            line += ' · açık · ' + doctor_read(provider, lambda: provider.read({'id': pid}))
        else:
            line += ' · kapalı'
        print(line)


def doctor_read(provider, read):
    from .limits import LimitError
    try:
        report = read()
    except LimitError as error:
        return f'{error.code} {error.detail}'.rstrip()
    except Exception as error:
        return type(error).__name__
    windows = sum(len(account.windows) for account in report.accounts)
    balances = sum(len((account.extras or {}).get('balances') or []) for account in report.accounts)
    return f'tamam ({len(report.accounts)} hesap, {windows} pencere, {balances} bakiye)'


def utf8_output():
    """Windows writes redirected output (a pipe, a file) in its ANSI code page, e.g. cp1252, which
    has no ı, ş or ğ: printing the first Turkish word would end the program. Write UTF-8 there."""
    for stream in (sys.stdout, sys.stderr):
        encoding = (getattr(stream, 'encoding', '') or '').lower().replace('-', '').replace('_', '')
        if stream is not None and hasattr(stream, 'reconfigure') and encoding != 'utf8':
            try:
                stream.reconfigure(encoding='utf-8', errors='replace')
            except (OSError, ValueError):
                pass


def main(argv=None):
    utf8_output()
    parser = argparse.ArgumentParser(prog='ai-usage', description='AI abonelik limitleri ve token kullanımı')
    from . import __version__
    parser.add_argument('--version', action='version', version=f'ai-usage {__version__}')
    parser.add_argument('--demo', action='store_true', help='örnek veriyle aç (gerçek hesap ve kayıt okunmaz)')
    parser.add_argument('--tray', action='store_true', help='yalnızca tepside başlat')
    parser.add_argument('--service', action='store_true', help='arka plan servisi (Plasma bileşeni D-Bus ile başlatır)')
    parser.add_argument('--client', action='store_true', help=argparse.SUPPRESS)   # window of a running service
    parser.add_argument('--tab', default='limits', choices=['limits', 'tokens', 'settings'], help=argparse.SUPPRESS)
    parser.add_argument('--pick', default='', choices=['', 'claude', 'codex'], help=argparse.SUPPRESS)
    # packaging check: opens the window on sample data, writes a JSON report to FILE and exits
    parser.add_argument('--smoke', metavar='FILE', help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest='command')
    status = sub.add_parser('status', help='limitleri ve token özetini yazdır')
    status.add_argument('--json', action='store_true', help='makine okunur JSON')
    status.add_argument('--period', default='30d', choices=['today', '7d', '30d', 'month', '90d', '365d', 'all'])
    sub.add_parser('doctor', help='kaynakları tek tek kontrol et')
    install = sub.add_parser('install', help='uygulama menüsü ve oturum açılışı girişlerini oluştur')
    install.add_argument('--no-autostart', action='store_true')
    install.add_argument('--plasma', action='store_true', help='Plasma bileşeni için D-Bus servis dosyasını yaz')
    sub.add_parser('uninstall', help='menü ve otomatik başlatma girişlerini kaldır')
    args = parser.parse_args(argv)

    from .storage import data_dir
    root = data_dir()

    if args.command == 'status':
        from .service import Service, dump
        snapshot = Service(root).snapshot(period=args.period)
        print(dump(snapshot) if args.json else '', end='\n' if args.json else '')
        if not args.json:
            print_status(snapshot)
        return 0
    if args.command == 'doctor':
        doctor(root)
        return 0
    if args.command in ('install', 'uninstall'):
        from . import autostart
        if args.command == 'install':
            path = autostart.install_menu()
            if path:
                print(f'Menü girişi: {path}')
            if args.plasma:
                # the widget's first call starts the service over D-Bus; the login item only
                # serves other desktops on this machine
                print(f'D-Bus servisi: {autostart.install_dbus_service()}')
            else:
                autostart.remove_dbus_service()
            if not args.no_autostart:
                autostart.enable(skip_plasma=args.plasma)
                print('Plasma dışındaki masaüstlerinde oturum açılışında tepside başlayacak.' if args.plasma
                      else 'Oturum açılışında tepside başlayacak.')
        else:
            autostart.remove_menu()
            autostart.disable()
            autostart.remove_dbus_service()
            print('Menü ve otomatik başlatma girişleri kaldırıldı. Veriler korunuyor: ' + str(root))
        return 0

    from . import autostart
    if (sys.platform.startswith('linux') and os.environ.get('WAYLAND_DISPLAY') and os.environ.get('DISPLAY')
            and 'QT_QPA_PLATFORM' not in os.environ and (args.demo or not autostart.plasmoid_active())):
        # Without the Plasma widget our own panel must open beside the tray icon, which only
        # XWayland allows. GPU-drawn Qt Quick can come out black there (seen with NVIDIA), so it
        # draws in software; the views are light enough for that. A user's own choice wins.
        os.environ['QT_QPA_PLATFORM'] = 'xcb;wayland'
        os.environ.setdefault('QT_QUICK_BACKEND', 'software')
    if args.smoke:
        from .gui import run
        with tempfile.TemporaryDirectory() as temporary:
            return run(Path(temporary), demo=True, mode='window', smoke=args.smoke)
    if args.client:
        from .remote import run_client
        return run_client(args.tab, args.pick)
    if args.service or (not args.demo and autostart.plasmoid_active()):
        # With the Plasma widget, the widget is the panel and this lean service feeds it; no
        # GUI library is loaded here. A menu launch opens a window client beside it.
        from .daemon import run_service
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        return run_service(root, show='' if args.service or args.tray else 'limits')
    from .gui import run
    mode = 'tray' if args.tray or autostart.tray_program() else 'window'
    if args.demo:
        with tempfile.TemporaryDirectory() as temporary:
            return run(Path(temporary), demo=True, mode=mode)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    autostart.packaged_setup(root)
    return run(root, mode=mode)


if __name__ == '__main__':
    sys.exit(main())
