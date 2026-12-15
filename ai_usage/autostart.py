"""Start-at-login and application-menu entries for Linux, macOS and Windows."""

import os
import plistlib
import shutil
import subprocess
import sys
from functools import cache
from pathlib import Path

APP_ID = 'io.aiusage.Tray'
PLASMOID_ID = 'io.aiusage.plasmoid'
DBUS_NAME = 'io.aiusage.Daemon'


def frozen():
    """A packaged build (PyInstaller): there is no interpreter and no install script."""
    return bool(getattr(sys, 'frozen', False))


@cache
def package_family():
    """The MSIX package this program runs from (the Microsoft Store build), else None.
    Windows treats a packaged program differently: its writes to AppData and to HKCU go to a
    private copy, it starts at sign-in through the package's StartupTask (which the user turns on
    and off in Windows Settings), and the Store updates it."""
    if os.name != 'nt':
        return None
    import ctypes
    kernel = ctypes.WinDLL('kernel32')
    length = ctypes.c_uint32(0)
    # APPMODEL_ERROR_NO_PACKAGE (15700) for a program that is not packaged; with a package and an
    # empty buffer, ERROR_INSUFFICIENT_BUFFER (122) and the length the name needs
    if kernel.GetCurrentPackageFamilyName(ctypes.byref(length), None) != 122:
        return None
    name = ctypes.create_unicode_buffer(length.value)
    if kernel.GetCurrentPackageFamilyName(ctypes.byref(length), name):
        return None
    return name.value or None


_dll_dirs = []   # os.add_dll_directory handles: a directory stays searched while its handle lives


def package_dll_search():
    """Inside an MSIX package Windows looks for a library's dependencies in the package's top
    folder, the libraries already loaded and System32 only: not PATH, not SetDllDirectory. A Qt
    plugin then cannot find the Qt libraries it needs, which PyInstaller put in _internal\\PySide6
    (seen in CI: "qtquickcontrols2basicstyleplugin.dll: The specified module could not be found").
    Every later load also searches PyInstaller's folders, added with AddDllDirectory."""
    if not (frozen() and package_family()):
        return False
    import ctypes
    ctypes.WinDLL('kernel32').SetDefaultDllDirectories(0x00001000)   # LOAD_LIBRARY_SEARCH_DEFAULT_DIRS
    base = Path(getattr(sys, '_MEIPASS', Path(sys.executable).parent))
    for folder in (base, base / 'PySide6', base / 'shiboken6'):
        if folder.is_dir():
            _dll_dirs.append(os.add_dll_directory(str(folder)))
    return True


TRAY_PROGRAM = 'ai-usage-tray'   # the MSIX's StartupTask program: a copy of ai-usage.exe that starts in the tray


def tray_program():
    """Started as the package's StartupTask program, which cannot be given --tray."""
    return frozen() and Path(sys.executable).stem.lower() == TRAY_PROGRAM


def app_executable():
    """The packaged app's own program: the one menus and login items start."""
    if os.environ.get('APPIMAGE'):
        # an AppImage runs from a mount point that changes every time; the file itself stays put
        return os.environ['APPIMAGE']
    exe = Path(sys.executable)
    if exe.name.lower() == 'ai-usage-cli.exe':
        exe = exe.with_name('ai-usage.exe')   # Windows' console twin; menus start the windowed program
    return str(exe)


def launch_command(tray=True, flags=None):
    """argv that starts the installed app with the interpreter it was installed into."""
    flags = list(flags) if flags is not None else (['--tray'] if tray else [])
    if frozen():
        return [app_executable()] + flags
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


def _desktop_icon():
    icon = Path(__file__).with_name('icon.svg')
    if not icon.exists():
        return 'utilities-system-monitor'
    if not frozen():
        return str(icon)
    # a packaged app's own files can move (an AppImage is mounted at a new path on every run),
    # so the entry names a copy in the user's icon theme instead
    target = _xdg('XDG_DATA_HOME', '.local/share') / 'icons/hicolor/scalable/apps' / f'{APP_ID}.svg'
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(icon, target)
    except OSError:
        return 'utilities-system-monitor'
    return APP_ID


def _desktop_entry(argv, comment, not_show_in=''):
    return ('[Desktop Entry]\nType=Application\nName=AI Usage\n'
            f'Comment={comment}\nIcon={_desktop_icon()}\n'
            f'Exec={" ".join(desktop_quote(part) for part in argv)}\nTerminal=false\n'
            'Categories=Utility;Monitor;\nStartupNotify=false\nX-GNOME-Autostart-enabled=true\n'
            + (f'NotShowIn={not_show_in};\n' if not_show_in else ''))


def _mac_plist():
    return Path.home() / 'Library/LaunchAgents' / f'{APP_ID}.plist'


RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'


def supported():
    """Whether this program can turn its own login item on and off. Not in the MSIX: a Run value
    written from there lands in the package's private copy of HKCU and starts nothing."""
    return sys.platform.startswith('linux') or sys.platform == 'darwin' or (os.name == 'nt' and not package_family())


def enabled():
    if sys.platform.startswith('linux'):
        return _linux_paths()[1].exists()
    if sys.platform == 'darwin':
        return _mac_plist().exists()
    if os.name == 'nt' and not package_family():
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
    elif os.name == 'nt' and not package_family():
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
    elif os.name == 'nt' and not package_family():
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


def packaged_setup(root):
    """What install.sh does for a source install, done by a packaged build when it starts.
    The login item is on by default, as with install.sh; it is rewritten on every start so it
    follows an app that was moved, and left alone once the user turns it off. An AppImage also
    keeps its own menu entry. The Windows installer makes its Start menu entry and login item
    itself (same names as below), so nothing is done there."""
    if not frozen() or os.name == 'nt':
        return
    marker = Path(root) / 'packaged-setup'
    first = not marker.exists()
    try:
        if sys.platform.startswith('linux') and os.environ.get('APPIMAGE'):
            install_menu()
        if first or enabled():
            enable()
        if first:
            Path(root).mkdir(parents=True, exist_ok=True, mode=0o700)
            marker.write_text('login item set up once; turning it off in Settings is kept\n', encoding='utf-8')
    except OSError:
        pass   # a read-only home or a locked file must not keep the app from starting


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
