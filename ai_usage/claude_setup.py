"""Helps someone who uses Claude only in the desktop app or on claude.ai.

AI Usage reads Claude's limits with Claude Code's sign-in, so Claude Code has to be installed and
signed in once. The button for it opens a terminal window that runs Anthropic's official installer
(only when Claude Code is missing) and then `claude`, whose first start signs in through the
browser. Nothing is installed or run without that click, and the window shows every command.

Commands from https://code.claude.com/docs/en/setup (native install, no admin rights):
  macOS, Linux: curl -fsSL https://claude.ai/install.sh | bash   ->  ~/.local/bin/claude
  Windows:      irm https://claude.ai/install.ps1 | iex           ->  %USERPROFILE%\\.local\\bin\\claude.exe
Claude Code needs a Pro, Max or higher plan; the free claude.ai plan does not include it.
"""

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

INSTALL_POSIX = 'curl -fsSL https://claude.ai/install.sh | bash'
INSTALL_WINDOWS = 'irm https://claude.ai/install.ps1 | iex'
KEEP_OPEN = 'Enter: kapat / close'

# Linux terminals and how each takes a command to run, most likely first per desktop
TERMINALS = {
    'konsole': ['-e'], 'gnome-terminal': ['--'], 'ptyxis': ['--'], 'kgx': ['--'],
    'xfce4-terminal': ['-x'], 'mate-terminal': ['-x'], 'tilix': ['-e'], 'x-terminal-emulator': ['-e'],
    'kitty': [], 'alacritty': ['-e'], 'foot': [], 'wezterm': ['start', '--'], 'xterm': ['-e'],
}


def candidates():
    """Where Claude Code usually lives; a program started from the desktop often lacks the PATH
    a terminal has (~/.local/bin, Node version managers)."""
    home = Path.home()
    if os.name == 'nt':
        found = [home / '.local/bin/claude.exe']
        if os.environ.get('APPDATA'):
            found.append(Path(os.environ['APPDATA']) / 'npm/claude.cmd')
        return found
    found = [home / '.local/bin/claude', home / '.claude/local/claude', home / '.npm-global/bin/claude',
             home / '.volta/bin/claude', home / '.bun/bin/claude', Path('/opt/homebrew/bin/claude'),
             Path('/usr/local/bin/claude'), Path('/usr/bin/claude')]
    for pattern in ('.nvm/versions/node/*/bin/claude', '.local/share/fnm/node-versions/*/installation/bin/claude',
                    '.fnm/node-versions/*/installation/bin/claude'):
        found.extend(sorted(home.glob(pattern), reverse=True))
    return found


def find():
    """The installed `claude` program, or None."""
    found = shutil.which('claude')
    if found:
        return found
    for path in candidates():
        if path.is_file() and (os.name == 'nt' or os.access(path, os.X_OK)):
            return str(path)
    return None


def shown_command(installed):
    """The commands the window runs, as the user would type them."""
    if installed:
        return 'claude'
    return f'{INSTALL_WINDOWS}\nclaude' if os.name == 'nt' else f'{INSTALL_POSIX}\nclaude'


def script(installed):
    """What the terminal window runs (a PowerShell command on Windows, POSIX shell elsewhere)."""
    if os.name == 'nt':
        program = installed or r'$env:USERPROFILE\.local\bin\claude.exe'
        run = "& '" + installed.replace("'", "''") + "'" if installed else f'& "{program}"'
        return run if installed else f'{INSTALL_WINDOWS}; {run}'
    run = shlex.quote(installed) if installed else '"$HOME/.local/bin/claude"'
    steps = run if installed else f'{INSTALL_POSIX} && {run}'
    # the window stays open afterwards, so a failed download can still be read
    return f"echo '$ {shown_command(installed).replace(chr(10), ' && ')}'; {steps}; echo; printf '%s ' '{KEEP_OPEN}'; read -r _"


def child_env():
    """The environment for the terminal: without the library paths a packaged build sets for its
    own Qt, which would otherwise be loaded into the terminal program, and with the session's own
    Qt settings rather than the ones the app chose for itself."""
    from . import START_ENV
    env = dict(os.environ)
    for key, value in START_ENV.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    if getattr(sys, 'frozen', False):
        for key in ('LD_LIBRARY_PATH', 'DYLD_LIBRARY_PATH'):
            original = env.pop(f'{key}_ORIG', None)
            if original:
                env[key] = original
            else:
                env.pop(key, None)
        for key in ('QT_PLUGIN_PATH', 'QML2_IMPORT_PATH', 'QML_IMPORT_PATH', 'QT_QPA_PLATFORM_PLUGIN_PATH'):
            env.pop(key, None)
    return env


def linux_terminals(env=None):
    env = env if env is not None else os.environ
    desktop = (env.get('XDG_CURRENT_DESKTOP') or '').upper()
    order = list(TERMINALS)
    if 'KDE' in desktop:
        order.remove('konsole'); order.insert(0, 'konsole')
    elif 'GNOME' in desktop:
        order = ['ptyxis', 'kgx', 'gnome-terminal'] + [name for name in order if name not in ('ptyxis', 'kgx', 'gnome-terminal')]
    elif 'XFCE' in desktop:
        order.remove('xfce4-terminal'); order.insert(0, 'xfce4-terminal')
    chosen = (env.get('TERMINAL') or '').strip()
    if chosen and os.path.basename(chosen) in TERMINALS:
        order.insert(0, os.path.basename(chosen))
    return list(dict.fromkeys(order))


def terminal_argv(text, env=None, which=shutil.which):
    """The command that opens a terminal running `text`, or None when no terminal is found."""
    if sys.platform.startswith('linux'):
        for name in linux_terminals(env):
            program = which(name)
            if program:
                return [program, *TERMINALS[name], 'bash', '-c', text]
        return None
    if os.name == 'nt':
        return powershell_argv(text)
    return None


def powershell_argv(text):
    """PowerShell in a window of its own; the command travels encoded, so no quoting can change it."""
    import base64
    return ['powershell.exe', '-NoProfile', '-NoExit', '-ExecutionPolicy', 'Bypass',
            '-EncodedCommand', base64.b64encode(text.encode('utf-16-le')).decode('ascii')]


def open_terminal(text=None):
    """Opens the window. Returns True if it was started. `text` replaces the commands (CI probe)."""
    text = text or script(find())
    env = child_env()
    try:
        if sys.platform == 'darwin':
            # a .command file opens in Terminal without asking for permission to control it
            folder = Path(tempfile.mkdtemp(prefix='ai-usage-'))
            command = folder / 'claude-code.command'
            command.write_text(f'#!/bin/bash\n{text}\n', encoding='utf-8')
            command.chmod(0o700)
            subprocess.Popen(['open', '-a', 'Terminal', str(command)], env=env)
            return True
        argv = terminal_argv(text)
        if not argv:
            return False
        if os.name == 'nt':
            # no redirection: the new console window is PowerShell's input and output (with any
            # redirection Windows hands the child those handles instead, and claude gets no keyboard)
            subprocess.Popen(argv, env=env, creationflags=subprocess.CREATE_NEW_CONSOLE)
        else:
            subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False
