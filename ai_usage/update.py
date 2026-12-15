"""New versions for the packaged app.

The latest release carries update.json: its version, and for each package its file name, size and
SHA-256. The check reads that one file (nothing is sent). An install downloads the file for this
kind of install, checks size and SHA-256, and puts it in place:

- windows:  the Inno Setup installer, run silently once the app has quit; then the app again
- mac:      the .dmg's app replaces this one once the app has quit; then the app again
- appimage: the new AppImage replaces this file; then the app again
- deb:      dpkg -i through pkexec (the desktop asks for the admin password); then the app again
- source:   a source install made by install.sh: the release's source archive is unpacked and its
            install.sh --update runs once the app has quit (the old venv comes back if it fails);
            then the app again, or the Plasma widget starts the new service. A run from a checkout
            (not installed) only gets the release page.
- manual:   anything else (an .rpm, a copy on a read-only disk, the packaged Plasma service): the
            release page

The app comes back with --tray. A new copy started while the old one still runs would find it
(single instance) and quit, so every helper waits for the old process to end first.
"""

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import START_ENV, __version__, autostart
from .net import opener

FEED = 'https://github.com/ipeq32/ai-usage/releases/latest/download/update.json'
PAGE = 'https://github.com/ipeq32/ai-usage/releases/latest'


class UpdateError(Exception):
    """code: net | missing | checksum | auth | failed; detail: the first line of what went wrong."""

    def __init__(self, code, detail=''):
        super().__init__(f'{code}: {detail}' if detail else code)
        self.code, self.detail = code, str(detail).splitlines()[0][:300] if detail else ''


def feed():
    # tests point this at a local server that serves a higher version
    return os.environ.get('AI_USAGE_UPDATE_FEED') or FEED


def parse(version):
    return tuple(int(part) for part in re.findall(r'\d+', str(version))[:3])


def newer(version, than=__version__):
    return parse(version) > parse(than)


# what kind of install this is ---------------------------------------------------------------


def bundle():
    """macOS: the .app this program runs from."""
    exe = Path(sys.executable).resolve()
    app = exe.parents[2] if len(exe.parents) > 2 else None
    return app if app is not None and app.suffix == '.app' and exe.parent.name == 'MacOS' else None


def deb_installed():
    try:
        out = subprocess.run(['dpkg-query', '-W', '-f=${Status}', 'ai-usage'], capture_output=True, text=True,
                             timeout=10, env=clean_env()).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return out.strip().endswith('installed') and 'not-installed' not in out


def kind(service=False):
    if not autostart.frozen():
        return 'source'
    if service:
        return 'manual'   # the Plasma service: installing from there is not tried yet
    exe = Path(sys.executable).resolve()
    if autostart.package_family():
        return 'store'   # the Microsoft Store build: the Store updates it, nothing is installed over it
    if os.name == 'nt':
        return 'windows' if (exe.parent / 'unins000.exe').is_file() else 'manual'
    if sys.platform == 'darwin':
        app = bundle()
        ok = app is not None and not str(app).startswith('/Volumes/') and os.access(app.parent, os.W_OK)
        return 'mac' if ok else 'manual'
    if os.environ.get('APPIMAGE'):
        return 'appimage' if os.access(Path(os.environ['APPIMAGE']).parent, os.W_OK) else 'manual'
    if str(exe).startswith('/opt/ai-usage/') and shutil.which('pkexec') and deb_installed():
        return 'deb'
    return 'manual'   # .rpm: not tried on a real system yet


def script_install():
    """A source install made by install.sh: its folder (…/ai-usage-app, which holds the venv this
    program runs from), else None."""
    if autostart.frozen():
        return None
    prefix = Path(sys.prefix).resolve()
    ok = prefix.name == 'venv' and prefix.parent.name == 'ai-usage-app' and prefix != Path(sys.base_prefix).resolve()
    return prefix.parent if ok else None


def asset(kind_):
    if kind_ == 'source':
        return 'source' if script_install() else None
    if kind_ == 'mac':
        return 'mac-arm64' if platform.machine() == 'arm64' else 'mac-x64'
    return kind_ if kind_ in ('windows', 'appimage', 'deb') else None


# check and download -------------------------------------------------------------------------


def _request(url):
    return urllib.request.Request(url, headers={'User-Agent': f'ai-usage/{__version__}'})


def _fail(error):
    """An exception from the network as an UpdateError."""
    if isinstance(error, UpdateError):
        return error
    if isinstance(error, urllib.error.HTTPError):
        return UpdateError('missing' if error.code == 404 else 'net', f'HTTP {error.code}')
    if isinstance(error, (urllib.error.URLError, OSError, TimeoutError)):
        return UpdateError('net', getattr(error, 'reason', None) or error)
    return UpdateError('failed', error)


RETRY = (2, 5)   # seconds before the 2nd and the 3rd try when the network fails: a DNS blip passes


def check(timeout=20):
    """The latest release's update.json: {'version', 'files': {key: {'name', 'size', 'sha256'}}}.
    A network failure is tried twice more: a name lookup that fails for a moment (DNS over TLS
    switching servers, a VPN coming up) shouldn't end a check the user asked for."""
    for wait in (*RETRY, None):
        try:
            return _check(timeout)
        except UpdateError as error:
            if error.code != 'net' or wait is None:
                raise
            log(f'check: {error.detail}; again in {wait} s')
            time.sleep(wait)


def _check(timeout):
    try:
        with opener(redirects=True).open(_request(feed()), timeout=timeout) as response:
            info = json.loads(response.read(1_000_000).decode('utf-8'))
    except ValueError as error:
        raise UpdateError('missing', error)
    except Exception as error:
        raise _fail(error)
    if not isinstance(info, dict) or not isinstance(info.get('version'), str) or not isinstance(info.get('files'), dict):
        raise UpdateError('missing', 'update.json has no version or files')
    return info


def entry(info, kind_):
    item = (info.get('files') or {}).get(asset(kind_) or '')
    if not isinstance(item, dict):
        return None
    name = str(item.get('name') or '')
    if not name or '/' in name or '\\' in name or name.startswith('.'):
        return None
    return {'name': name, 'size': int(item.get('size') or 0), 'sha256': str(item.get('sha256') or '').lower()}


def download(item, folder, progress=lambda done, size: None):
    """Fetch the file next to the feed into folder; returns its path once size and SHA-256 match."""
    url = urllib.parse.urljoin(feed(), urllib.parse.quote(item['name']))
    final = Path(folder) / item['name']
    part = Path(folder) / f'.{item["name"]}.part'
    digest, done = hashlib.sha256(), 0
    try:
        with opener(redirects=True).open(_request(url), timeout=60) as response, open(part, 'wb') as out:
            size = item['size'] or int(response.headers.get('Content-Length') or 0)
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                progress(done, size)
    except Exception as error:
        part.unlink(missing_ok=True)
        raise _fail(error)
    if (item['size'] and done != item['size']) or digest.hexdigest() != item['sha256']:
        part.unlink(missing_ok=True)
        raise UpdateError('checksum', f'{done} bytes, sha256 {digest.hexdigest()[:12]}…')
    os.replace(part, final)
    return final


def folder_for(kind_):
    """Where the download goes: beside the AppImage (so it can be renamed into place), beside the
    .app (the same disk, so it can be moved into place), elsewhere a temporary folder."""
    if kind_ == 'appimage':
        return Path(os.environ['APPIMAGE']).parent
    if kind_ == 'mac':
        return Path(tempfile.mkdtemp(prefix='.ai-usage-update-', dir=bundle().parent))
    return Path(tempfile.mkdtemp(prefix='ai-usage-update-'))


# install ------------------------------------------------------------------------------------


def clean_env(relaunch=False):
    """The environment for a program this one starts: without what PyInstaller's bootloader and
    this app set for themselves (library paths, Qt's platform choice), as the session had it."""
    env = dict(os.environ)
    for key in list(env):
        if key.startswith('_PYI_') or key.startswith('_MEIPASS'):
            del env[key]
    for var in ('LD_LIBRARY_PATH', 'LIBPATH'):
        if f'{var}_ORIG' in env:
            env[var] = env.pop(f'{var}_ORIG')
        else:
            env.pop(var, None)
    base = getattr(sys, '_MEIPASS', None)
    if base and env.get('PATH'):
        env['PATH'] = os.pathsep.join(p for p in env['PATH'].split(os.pathsep) if not p.startswith(base))
    for key, value in START_ENV.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    if relaunch:
        # the new copy must start as an app of its own, not as a child of this one
        env['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
        for key in ('APPIMAGE', 'APPDIR', 'ARGV0', 'OWD'):
            env.pop(key, None)
    return env


def _detached_posix(script, args, extra_env=None):
    """sh -c script, in a session of its own, outliving this process. Python closes every other
    file descriptor in the child (close_fds), so nothing of this process (an AppImage's mount,
    sockets) stays open in it."""
    env = clean_env(relaunch=True)
    env.update(extra_env or {})
    subprocess.Popen(['/bin/sh', '-c', script, 'sh', *map(str, args)], cwd='/', env=env,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, close_fds=True)


WAIT = 'while kill -0 "$1" 2>/dev/null; do sleep 0.3; done; shift; '


def relaunch_posix(argv):
    """After this process (its pid is passed) has ended, start argv."""
    _detached_posix(WAIT + 'exec "$@"', [os.getpid(), *argv])


def install_appimage(new_file, item):
    old = Path(os.environ['APPIMAGE'])
    # a versioned name follows the version; a name without one (AI-Usage.AppImage) is kept
    dest = old.parent / item['name'] if re.search(r'\d+\.\d+\.\d+', old.name) else old
    os.chmod(new_file, 0o755)
    os.replace(new_file, dest)
    if dest != old:
        old.unlink(missing_ok=True)
    relaunch_posix([dest, '--tray'])


def install_deb(file):
    try:
        result = subprocess.run(['pkexec', '--disable-internal-agent', '/usr/bin/dpkg', '-i', str(file)],
                                capture_output=True, text=True, timeout=900, env=clean_env())
    except (OSError, subprocess.SubprocessError) as error:
        raise UpdateError('failed', error)
    finally:
        shutil.rmtree(file.parent, ignore_errors=True)
    if result.returncode in (126, 127):
        raise UpdateError('auth', f'pkexec exited with code {result.returncode}')
    if result.returncode:
        detail = (result.stderr or result.stdout).strip().splitlines()
        raise UpdateError('failed', f'dpkg exited with code {result.returncode}' + (f': {detail[-1]}' if detail else ''))
    relaunch_posix(['/opt/ai-usage/ai-usage', '--tray'])


def install_mac(dmg):
    app, work = bundle(), dmg.parent
    mount = work / 'dmg'
    mount.mkdir()
    run = lambda *argv: subprocess.run(argv, check=True, capture_output=True, timeout=300, env=clean_env())
    try:
        run('hdiutil', 'attach', '-nobrowse', '-readonly', '-noautoopen', '-mountpoint', str(mount), str(dmg))
        try:
            run('ditto', str(mount / 'AI Usage.app'), str(work / 'AI Usage.app'))
        finally:
            subprocess.run(['hdiutil', 'detach', str(mount), '-force'], capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as error:
        shutil.rmtree(work, ignore_errors=True)
        raise UpdateError('failed', getattr(error, 'stderr', b'').decode(errors='replace').strip() or error)
    # once this process has ended: the old app aside, the new one in its place (the old one back
    # if that fails), then start it and clear up
    script = WAIT + (
        'app="$1"; work="$2"; '
        'mv "$app" "$work/old.app" || exit 1; '
        'if ! mv "$work/AI Usage.app" "$app"; then mv "$work/old.app" "$app"; fi; '
        'xattr -dr com.apple.quarantine "$app" 2>/dev/null; '
        'open "$app" --args --tray; rm -rf "$work"')
    _detached_posix(script, [os.getpid(), app, work])


def extract_source(archive, folder):
    """The release's source archive (git archive: one top folder) into folder; returns the folder
    that holds install.sh. Only plain files and folders are taken, and only inside folder."""
    import tarfile
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(archive, 'r:gz') as tar:
            members = []
            for member in tar.getmembers():
                parts = Path(member.name).parts
                if member.name.startswith(('/', '\\')) or '..' in parts or not parts:
                    raise UpdateError('checksum', f'unsafe path in the archive: {member.name}')
                if member.isfile() or member.isdir():
                    members.append(member)
            if hasattr(tarfile, 'data_filter'):
                tar.extractall(folder, members=members, filter='data')
            else:
                tar.extractall(folder, members=members)
    except (tarfile.TarError, OSError, EOFError) as error:
        raise UpdateError('failed', error)
    found = sorted(folder.glob('*/install.sh'))
    if len(found) != 1 or not (found[0].parent / 'ai_usage').is_dir():
        raise UpdateError('failed', 'the source archive has no install.sh')
    return found[0].parent


# once this process has ended: install.sh --update from the new source (it keeps the old venv
# until the new one works, and puts it back if anything fails), its output in the update log,
# and a line for the next start to report. Paths come in the environment: install.sh stops
# running copies with `pkill -f <venv path>`, which must not match this script's own command line.
SOURCE_HELPER = WAIT + (
    'echo "[helper $(date +%H:%M:%S)] install.sh $*" >> "$AIU_LOG"; '
    'limit=; command -v timeout >/dev/null 2>&1 && limit="timeout 1500"; '
    '$limit /bin/sh "$AIU_SRC/install.sh" "$@" >> "$AIU_LOG" 2>&1; rc=$?; '
    'echo "[helper $(date +%H:%M:%S)] install.sh exit code $rc" >> "$AIU_LOG"; '
    'if [ "$rc" = 0 ]; then echo "ok $AIU_VERSION" > "$AIU_RESULT"; else echo "failed $AIU_VERSION $rc" > "$AIU_RESULT"; fi; '
    'rm -rf "$AIU_WORK"')


def install_source(archive, item):
    home = script_install()
    if home is None:
        raise UpdateError('failed', 'not a source install')
    src = extract_source(archive, archive.parent / 'src')
    version = re.search(r'(\d+\.\d+\.\d+)', item['name'])
    flags = ['--update'] + ([] if autostart.enabled() else ['--no-autostart'])
    extra = {'AIU_SRC': str(src), 'AIU_WORK': str(archive.parent), 'AIU_LOG': str(log_file()),
             'AIU_RESULT': str(result_file()), 'AIU_VERSION': version.group(1) if version else '?'}
    if sys.platform != 'darwin':
        extra['XDG_DATA_HOME'] = str(home.parent)    # where install.sh finds this install's venv
    log_file().parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _detached_posix(SOURCE_HELPER, [os.getpid(), *flags], extra)


def result_file():
    from .storage import data_dir
    return data_dir() / 'update-result'


def take_result():
    """What the last source update left for this start: ('ok', version) or ('failed', version,
    exit code), once; None when there is nothing."""
    path = result_file()
    try:
        words = path.read_text(encoding='utf-8').split()
    except OSError:
        return None
    path.unlink(missing_ok=True)
    return tuple(words) if words and words[0] in ('ok', 'failed') and len(words) >= 2 else None


def install_windows(setup):
    exe = Path(autostart.app_executable()).resolve()
    # the installer remembers the login item from the first install; what the app's own switch
    # says now is what must stay
    tasks = 'startup' if autostart.enabled() else '!startup'
    quote = lambda value: "'" + str(value).replace("'", "''") + "'"
    setup_log = Path(tempfile.gettempdir()) / 'ai-usage-setup.log'   # Inno Setup's own log
    script = '\n'.join([
        "$ErrorActionPreference = 'SilentlyContinue'",
        f'$log = {quote(log_file())}',
        'function Note($text) { Add-Content -LiteralPath $log -Value ("[helper " + (Get-Date -Format HH:mm:ss) + "] " + $text) }',
        'Note "waiting for the app to end"',
        f'while (Get-Process -Id {os.getpid()}) {{ Start-Sleep -Milliseconds 300 }}',
        'Note "running the installer"',
        f"$p = Start-Process -FilePath {quote(setup)} -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "
        f"'/MERGETASKS=\"{tasks}\"', '/LOG=\"{setup_log}\"' -PassThru",
        'if ($p) { $p.WaitForExit(); Note ("installer exit code " + $p.ExitCode) } else { Note ("installer did not start: " + $Error[0]) }',
        'Set-Location -LiteralPath $env:TEMP',
        f"Start-Process -FilePath {quote(exe)} -ArgumentList '--tray'",
        'Note "app started"',
        f'Remove-Item -LiteralPath {quote(setup.parent)} -Recurse -Force',
    ])
    import base64
    import ctypes
    encoded = base64.b64encode(script.encode('utf-16-le')).decode()
    # a console of its own that is never shown (PowerShell needs one: started without, with
    # DETACHED_PROCESS, it ended before its first line), in a process group of its own; a
    # Windows child outlives its parent anyway
    flags = 0x08000000 | 0x00000200   # CREATE_NO_WINDOW, CREATE_NEW_PROCESS_GROUP
    out = open(Path(tempfile.gettempdir()) / 'ai-usage-helper.out', 'w', encoding='utf-8')
    # PyInstaller's DLL folder is passed on to children; PowerShell must load its own DLLs
    ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        helper = subprocess.Popen(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                                   '-EncodedCommand', encoded],
                                  creationflags=flags, env=clean_env(relaunch=True), cwd=tempfile.gettempdir(),
                                  close_fds=True, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
        log(f'helper started: powershell pid {helper.pid}')
    finally:
        out.close()
        if getattr(sys, '_MEIPASS', None):
            ctypes.windll.kernel32.SetDllDirectoryW(sys._MEIPASS)


def install(kind_, file, item):
    """Put the downloaded file in place. When this returns without an error, the caller quits
    the app: a helper starts the new version once it has."""
    if kind_ == 'windows':
        install_windows(file)
    elif kind_ == 'mac':
        install_mac(file)
    elif kind_ == 'appimage':
        install_appimage(file, item)
    elif kind_ == 'deb':
        install_deb(file)
    elif kind_ == 'source':
        install_source(file, item)
    else:
        raise UpdateError('failed', f'no installer for {kind_}')


def log_file():
    """Windows: the user's own temporary folder, where the installer's helper writes too.
    Elsewhere: the app's data folder (only this user can read it)."""
    if os.name == 'nt':
        return Path(tempfile.gettempdir()) / 'ai-usage-update.log'
    from .storage import data_dir
    return data_dir() / 'update.log'


def log(text):
    """One line on stderr and in log_file() (a windowed Windows app has no stderr; the file is
    where a failed update can be looked into, and where the Windows update test reads)."""
    line = f'[update {time.strftime("%H:%M:%S")}] {text}'
    if sys.stderr is not None:
        try:
            print(line, file=sys.stderr, flush=True)
        except (OSError, ValueError):
            pass
    try:
        path = log_file()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.exists() and path.stat().st_size > 200_000:
            path.unlink()
        with open(path, 'a', encoding='utf-8') as out:
            out.write(line + '\n')
    except OSError:
        pass
