"""Start-at-login and application-menu entries for Linux, macOS and Windows."""

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

APP_ID = 'io.aiusage.Tray'
PLASMOID_ID = 'io.aiusage.plasmoid'
DBUS_NAME = 'io.aiusage.Daemon'


def launch_command(tray=True, flags=None):
    """argv that starts the installed app with the interpreter it was installed into."""
    flags = list(flags) if flags is not None else (['--tray'] if tray else [])
    script = shutil.which('ai-usage', path=os.pathsep.join(filter(None, [str(Path(sys.executable).parent),
                                                                          os.environ.get('PATH', '')])))
    if script and Path(script).parent == Path(sys.executable).parent:
        return [script] + flags
    python = Path(sys.executable)
    if os.name == 'nt' and python.with_name('pythonw.exe').exists():
        python = python.with_name('pythonw.exe')  # no console window
    return [str(python), '-m', 'ai_usage'] + flags


def desktop_quote(value):
    escaped = ''.join(('\\' + char) if char in ('"', '`', '$', '\\') else char for char in str(value))
    return '"' + escaped.replace('\\', '\\\\').replace('%', '%%') + '"'


def _xdg(var, default):
    return Path(os.environ.get(var) or Path.home() / default)


def _linux_paths():
    return (_xdg('XDG_DATA_HOME', '.local/share') / 'applications' / f'{APP_ID}.desktop',
            _xdg('XDG_CONFIG_HOME', '.config') / 'autostart' / f'{APP_ID}.desktop')


def _desktop_entry(argv, comment, not_show_in=''):
    icon = Path(__file__).with_name('icon.svg')
    return ('[Desktop Entry]\nType=Application\nName=AI Usage\n'
            f'Comment={comment}\nIcon={icon if icon.exists() else "utilities-system-monitor"}\n'
            f'Exec={" ".join(desktop_quote(part) for part in argv)}\nTerminal=false\n'
            'Categories=Utility;Monitor;\nStartupNotify=false\nX-GNOME-Autostart-enabled=true\n'
            + (f'NotShowIn={not_show_in};\n' if not_show_in else ''))


def _mac_plist():
    return Path.home() / 'Library/LaunchAgents' / f'{APP_ID}.plist'


RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'


def supported():
    return sys.platform.startswith('linux') or sys.platform == 'darwin' or os.name == 'nt'


def enabled():
    if sys.platform.startswith('linux'):
        return _linux_paths()[1].exists()
    if sys.platform == 'darwin':
        return _mac_plist().exists()
    if os.name == 'nt':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                winreg.QueryValueEx(key, 'AI Usage')
                return True
        except OSError:
            return False
    return False


def enable(skip_plasma=False):
    """skip_plasma: the Plasma widget starts the service there, so the login item is only for
    other desktops on the same machine."""
    argv = launch_command(tray=True)
    if sys.platform.startswith('linux'):
        path = _linux_paths()[1]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_desktop_entry(argv, 'AI abonelik limitleri ve token kullanımı', 'KDE' if skip_plasma else ''),
                        encoding='utf-8')
    elif sys.platform == 'darwin':
        path = _mac_plist()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'wb') as handle:
            plistlib.dump({'Label': APP_ID, 'ProgramArguments': argv, 'RunAtLoad': True,
                           'ProcessType': 'Interactive'}, handle)
    elif os.name == 'nt':
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.SetValueEx(key, 'AI Usage', 0, winreg.REG_SZ, subprocess.list2cmdline(argv))
    else:
        raise OSError('unsupported platform')


def disable():
    if sys.platform.startswith('linux'):
        _linux_paths()[1].unlink(missing_ok=True)
    elif sys.platform == 'darwin':
        _mac_plist().unlink(missing_ok=True)
    elif os.name == 'nt':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, 'AI Usage')
        except OSError:
            pass


def install_menu():
    """Application menu / Start Menu entry. Returns the created path (or None)."""
    argv = launch_command(tray=False)
    if sys.platform.startswith('linux'):
        path = _linux_paths()[0]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_desktop_entry(argv, 'AI abonelik limitleri ve token kullanımı'), encoding='utf-8')
        return path
    if os.name == 'nt' and os.environ.get('APPDATA'):
        link = Path(os.environ['APPDATA']) / 'Microsoft/Windows/Start Menu/Programs/AI Usage.lnk'
        script = ('$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);'
                  '$s.TargetPath=$env:TGT;$s.Arguments=$env:ARGS;$s.Save()')
        env = dict(os.environ, LNK=str(link), TGT=argv[0], ARGS=subprocess.list2cmdline(argv[1:]))
        subprocess.run(['powershell', '-NoProfile', '-Command', script], env=env, check=False,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return link
    return None


def remove_menu():
    if sys.platform.startswith('linux'):
        _linux_paths()[0].unlink(missing_ok=True)
    elif os.name == 'nt' and os.environ.get('APPDATA'):
        (Path(os.environ['APPDATA']) / 'Microsoft/Windows/Start Menu/Programs/AI Usage.lnk').unlink(missing_ok=True)


# Plasma widget ---------------------------------------------------------------------------


def plasma_session():
    return sys.platform.startswith('linux') and 'KDE' in os.environ.get('XDG_CURRENT_DESKTOP', '').upper().split(':')


def plasmoid_installed():
    dirs = [_xdg('XDG_DATA_HOME', '.local/share')]
    dirs += [Path(item) for item in (os.environ.get('XDG_DATA_DIRS') or '/usr/local/share:/usr/share').split(':') if item]
    return any((root / 'plasma/plasmoids' / PLASMOID_ID / 'metadata.json').exists() for root in dirs)


def plasmoid_active():
    """The Plasma widget is the front end: on a Plasma session with the widget installed.
    AI_USAGE_PLASMOID=0/1 overrides the check."""
    forced = os.environ.get('AI_USAGE_PLASMOID')
    if forced in ('0', '1'):
        return forced == '1'
    return plasma_session() and plasmoid_installed()


def dbus_service_path():
    return _xdg('XDG_DATA_HOME', '.local/share') / 'dbus-1/services' / f'{DBUS_NAME}.service'


def install_dbus_service():
    """Let the session bus start the app on the widget's first call (D-Bus activation)."""
    argv = launch_command(flags=['--service'])
    path = dbus_service_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    quoted = ' '.join(f"'{part}'" if any(c in part for c in ' \t"') else part for part in argv)
    path.write_text(f'[D-BUS Service]\nName={DBUS_NAME}\nExec={quoted}\n', encoding='utf-8')
    return path


def remove_dbus_service():
    dbus_service_path().unlink(missing_ok=True)
