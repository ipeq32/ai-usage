"""Codeium-style language servers on this machine (Antigravity runs one): find the server process,
the ports it listens on, and ask it read-only questions over loopback. Private: providers() skips it.

Linux: from /proc. Windows: through the Win32 API (_winproc.py); macOS: through libproc and sysctl
(_macproc.py). Both follow the same rules: this user's processes only, exact argv, the pid's own
listeners. None of them starts, signals or lists anything through a subprocess.

- A process counts only when all four values on the ``Uid:`` line of /proc/<pid>/status are this
  user's uid, and its argv is read from /proc/<pid>/cmdline (NUL-separated, exact elements).
- Ports: TCP sockets in LISTEN state whose inode is one of that pid's own descriptors
  (/proc/<pid>/fd -> ``socket:[inode]``), bound to 127.0.0.1, 0.0.0.0, :: or ::ffff:127.0.0.1, in this
  process's own network namespace (<proc>/net/tcp and tcp6; 127.0.0.1 here reaches only these). A port
  with a LISTEN row that belongs to any other socket is refused. No port is guessed or swept.
- Requests: http.client to 127.0.0.1 exactly (it never reads proxy variables and never follows a
  redirect; anything but 200 is a failure), one of the server's own ports, an allow-list of
  read-only methods, a short timeout, one overall deadline and a size limit. The process's argv
  and uid are checked again right before each request, so a reused pid gets nothing.
- The server presents a self-signed certificate, so TLS verification is off, in this helper only
  (CodexBar @ d4cbf118 docs/antigravity.md:674 "insecure TLS only for loopback hosts";
  Sources/CodexBarCore/Providers/Antigravity/AntigravityStatusProbe+LocalEndpoints.swift:14-22 tries
  https, then http, on Linux; codeburn @ ad1c7f9 src/quota/antigravity.ts:15-16,50-74). The shared
  TLS context and ``request_json`` are not touched.
- The CSRF token is never logged, never put in an exception, a note or a return value, and never
  passed to a subprocess (there is none).

Sources for the parts shared by every Codeium-style server (provider-specific ones are in
antigravity.py):
- CodexBar @ d4cbf118, Sources/CodexBarCore/Providers/Antigravity/AntigravityStatusProbe.swift:
  893-898 service ``/exa.language_server_pb.LanguageServerService/<Method>``; 1307-1310 the server's
  executable name ``language[_-]server(...)``; 1347-1354 flags as ``--flag value`` or ``--flag=value``;
  1756-1786 ``POST``, ``Content-Type: application/json``, ``Connect-Protocol-Version: 1``,
  ``X-Codeium-Csrf-Token``, 200 only. AntigravityStatusProbe+PortDetection.swift:12-50,147-174 LISTEN
  (``0A``) rows of tcp/tcp6 matched against the pid's ``socket:[inode]`` descriptors.
- Henrik-3/AntigravityQuota @ 34238a2, src/core/quota_manager.ts:40-84 the same headers, 127.0.0.1,
  5 s timeout; codeburn @ ad1c7f9, src/quota/antigravity.ts:30 a 3 s timeout.
- pacebar @ 1c44a39, apps/desktop/src-tauri/src/plugin_engine/host_api.rs:1265-1310 exact
  ``--ide_name`` / ``--app_data_dir`` values decide which product a server belongs to;
  docs/providers/windsurf.md:7-21 Windsurf runs the same binary with ``--ide_name windsurf`` or
  ``windsurf-next`` (also anshuman55a/usagedock-vscode @ 1377703, src/providers/windsurf.ts:56,85).
"""

import http.client
import json
import os
import re
import socket
import ssl
import struct
import sys
import threading
import time
from dataclasses import dataclass, field

from ..limits import LimitError

WINDOWS = sys.platform == 'win32'
MAC = sys.platform == 'darwin'
if WINDOWS:
    from . import _winproc
if MAC:
    from . import _macproc

PROC = '/proc'                      # tests point this at a fake tree
HOST = '127.0.0.1'
SERVICE = '/exa.language_server_pb.LanguageServerService/'
READ_ONLY = ('GetUserStatus', 'RetrieveUserQuotaSummary')     # status and quota queries only
SCHEMES = ('https', 'http')
REQUEST_TIMEOUT = 4.0
DEADLINE = 8.0                      # CodexBar's probe timeout (AntigravityStatusProbe.swift:890)
LIMIT = 4_000_000                   # a GetUserStatus answer is ~170 KB (pacebar docs/providers/windsurf.md:101)
CMDLINE_LIMIT = 256 * 1024
STATUS_LIMIT = 64 * 1024
TABLE_LIMIT = 32 * 1024 * 1024
MAX_FDS = 65536
LISTEN = '0A'
REACHABLE = frozenset({'127.0.0.1', '0.0.0.0', '::', '::ffff:127.0.0.1'})
TOKEN = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_-]{7,255}')
WINDSURF_IDES = ('windsurf', 'windsurf-next')
ANTIGRAVITY_DIRS = ('antigravity', 'antigravity-ide')
_SERVER_NAME = re.compile(r'language[_-]server(?:[_-][a-z0-9]+)*')


@dataclass(frozen=True)
class Server:
    """A language server of this user: its pid, the argv it was found with, its own listening ports
    and its CSRF token. argv and token stay out of repr (argv holds the token too)."""
    pid: int
    argv: tuple = field(repr=False)
    ports: tuple
    token: str = field(repr=False)


# processes ----------------------------------------------------------------------------


def _read(path, limit):
    with open(path, 'rb') as handle:
        return handle.read(limit + 1)


def owned(pid):
    """True when the real, effective, saved and filesystem uid of ``pid`` are all this user's
    (Windows: the user SID of its token is this process's)."""
    if WINDOWS:
        return _winproc.owned(pid)
    if MAC:
        return _macproc.owned(pid)
    try:
        raw = _read(f'{PROC}/{pid}/status', STATUS_LIMIT)
    except OSError:
        return False
    mine = str(os.getuid()).encode()
    for line in raw.split(b'\n'):
        if line.startswith(b'Uid:'):
            values = line.split()[1:]
            return len(values) == 4 and all(value == mine for value in values)
    return False


def argv_of(pid):
    """The process's argv as exact elements, or None when unreadable, empty or oversized."""
    if WINDOWS:
        return _winproc.argv_of(pid)
    if MAC:
        return _macproc.argv_of(pid)
    try:
        raw = _read(f'{PROC}/{pid}/cmdline', CMDLINE_LIMIT)
    except OSError:
        return None
    if not raw or len(raw) > CMDLINE_LIMIT:
        return None
    parts = raw.split(b'\0')
    if parts[-1] == b'':
        parts.pop()
    try:
        return tuple(part.decode('utf-8') for part in parts) or None
    except UnicodeDecodeError:
        return None


def processes():
    """(pid, argv) of every process of this user, by pid (Windows and macOS: of this user's language
    servers and agy processes only, picked by executable name before anything is read)."""
    if WINDOWS:
        return _winproc.processes()
    if MAC:
        return _macproc.processes()
    try:
        names = os.listdir(PROC)
    except OSError:
        return []
    found = []
    for name in names:
        if not (name.isascii() and name.isdigit()):
            continue
        pid = int(name)
        if not owned(pid):
            continue
        argv = argv_of(pid)
        if argv and owned(pid):            # still ours after reading argv
            found.append((pid, argv))
    return sorted(found)


def flag_values(argv, name):
    """Every value given for ``name`` as ``name value`` or ``name=value`` after argv[0]."""
    values, prefix = [], name + '='
    for index in range(1, len(argv)):
        item = argv[index]
        if item == name:
            values.append(argv[index + 1] if index + 1 < len(argv) else '')
        elif item.startswith(prefix):
            values.append(item[len(prefix):])
    return values


def flag(argv, name):
    """(present, value): the value when the flag is given once or always with the same value;
    present with value None when it is given with conflicting values."""
    values = set(flag_values(argv, name))
    if not values:
        return False, None
    return True, (values.pop() if len(values) == 1 else None)


def product(argv):
    """'antigravity', 'windsurf' or None for one process's argv; never both.

    The executable must be a language server (or Antigravity's ``agy --hub``, see antigravity.py).
    Exact flag values decide; the ``/antigravity/`` install path counts only when neither
    ``--ide_name`` nor ``--app_data_dir`` is given. Workspace paths and other arguments are never
    searched, so a Windsurf server opened on a folder called "antigravity" stays Windsurf."""
    if not argv:
        return None
    executable = argv[0]
    if WINDOWS:                             # C:\...\language_server_windows_x64.exe, agy.exe
        executable = executable.replace('\\', '/')
    base = executable.rsplit('/', 1)[-1].lower()
    if WINDOWS and base.endswith('.exe'):
        base = base[:-4]
    server = bool(_SERVER_NAME.fullmatch(base))
    hub = base == 'agy' and '--hub' in argv[1:]
    if not server and not hub:
        return None
    has_ide, ide = flag(argv, '--ide_name')
    has_dir, app_dir = flag(argv, '--app_data_dir')
    if (has_ide and ide is None) or (has_dir and app_dir is None):
        return None                         # conflicting values: refuse
    ide, app_dir = (ide or '').lower(), (app_dir or '').lower()
    windsurf = server and ide in WINDSURF_IDES
    if hub:
        antigravity = app_dir == 'antigravity'
    elif has_ide or has_dir:
        antigravity = ide == 'antigravity' or app_dir in ANTIGRAVITY_DIRS
    else:
        antigravity = '/antigravity/' in executable.lower()
    if antigravity == windsurf:
        return None
    return 'antigravity' if antigravity else 'windsurf'


def env_token(pid, argv):
    """macOS only: the ANTIGRAVITY_SERVER_CSRF_TOKEN the process was started with, when well-formed.
    Nothing else of its environment is kept (_macproc.py)."""
    if not MAC:
        return None
    value = _macproc.env_token(pid, argv)
    return value if isinstance(value, str) and TOKEN.fullmatch(value) else None


def argv_token(argv):
    """The ``--csrf_token`` value when given once and well-formed, else None."""
    present, value = flag(argv, '--csrf_token')
    return value if present and value is not None and TOKEN.fullmatch(value) else None


# ports --------------------------------------------------------------------------------


def _socket_inodes(pid):
    base = f'{PROC}/{pid}/fd'
    try:
        names = os.listdir(base)
    except OSError:
        return set()
    inodes = set()
    for name in names[:MAX_FDS]:
        try:
            target = os.readlink(f'{base}/{name}')
        except OSError:
            continue
        if target.startswith('socket:[') and target.endswith(']'):
            inode = target[8:-1]
            if inode.isascii() and inode.isdigit():
                inodes.add(inode)
    return inodes


def _address(text):
    """A /proc/net/tcp{,6} address (32-bit words in host byte order) as an IP string."""
    if len(text) == 8:
        return socket.inet_ntop(socket.AF_INET, struct.pack('=I', int(text, 16)))
    if len(text) == 32:
        words = b''.join(struct.pack('=I', int(text[start:start + 8], 16)) for start in range(0, 32, 8))
        return socket.inet_ntop(socket.AF_INET6, words)
    raise ValueError('address')


def _listeners():
    """(port, address, inode) of every LISTEN row in this namespace's tcp and tcp6 tables; None when
    a table is unreadable or oversized (then no port can be proven safe)."""
    rows = []
    for name in ('tcp', 'tcp6'):
        try:
            raw = _read(f'{PROC}/net/{name}', TABLE_LIMIT)
        except FileNotFoundError:
            continue                        # no IPv6 support: nothing listens there
        except OSError:
            return None
        if len(raw) > TABLE_LIMIT:
            return None
        for line in raw.decode('ascii', 'replace').splitlines()[1:]:
            columns = line.split()
            if len(columns) < 10 or columns[3] != LISTEN:
                continue
            local, _, port = columns[1].rpartition(':')
            try:
                rows.append((int(port, 16), _address(local), columns[9]))
            except (ValueError, OSError, struct.error):
                continue
    return rows


def listening_ports(pid):
    """Ports on which ``pid`` itself listens, reachable at 127.0.0.1 and shared with no other socket."""
    if WINDOWS:
        return _winproc.listening_ports(pid)
    if MAC:
        return _macproc.listening_ports(pid)
    inodes = _socket_inodes(pid)
    rows = _listeners() if inodes else None
    if not rows:
        return ()
    mine = {port for port, address, inode in rows if inode in inodes and address in REACHABLE}
    other = {port for port, address, inode in rows if inode not in inodes}
    return tuple(sorted(port for port in mine - other if 0 < port < 65536))


# requests -----------------------------------------------------------------------------

_tls_lock = threading.Lock()
_tls = None


def _loopback_tls():
    """Verification off: the server's certificate is self-signed. Used for 127.0.0.1 only."""
    global _tls
    with _tls_lock:
        if _tls is None:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            _tls = context
        return _tls


def unchanged(server):
    """The pid still runs the same argv as the same user."""
    return owned(server.pid) and argv_of(server.pid) == server.argv and owned(server.pid)


def call(server, port, scheme, method, body, deadline):
    """POST one read-only Connect RPC to ``server`` on 127.0.0.1:``port``; the decoded JSON object.
    ``deadline`` is a time.monotonic() value shared by every request of one read."""
    if port not in server.ports or scheme not in SCHEMES or method not in READ_ONLY:
        raise LimitError('unsupported', 'refused request')
    if not isinstance(server.token, str) or not TOKEN.fullmatch(server.token):
        raise LimitError('unsupported', 'token')
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise LimitError('network', 'timeout')
    if not unchanged(server):
        raise LimitError('not_running')
    data = json.dumps(body).encode()
    headers = {'Content-Type': 'application/json', 'Connect-Protocol-Version': '1',
               'X-Codeium-Csrf-Token': server.token, 'Content-Length': str(len(data))}
    timeout = min(REQUEST_TIMEOUT, remaining)
    # every failure is raised after its except block, so no exception chain carries anything the
    # request held; only the exception's type name is kept as detail
    failure = connection = None
    status, raw = 0, b''
    try:
        if scheme == 'https':
            connection = http.client.HTTPSConnection(HOST, port, timeout=timeout, context=_loopback_tls())
        else:
            connection = http.client.HTTPConnection(HOST, port, timeout=timeout)
        connection.request('POST', SERVICE + method, body=data, headers=headers)
        response = connection.getresponse()
        status = response.status
        if status == 200:
            raw = response.read(LIMIT + 1)
    except (OSError, http.client.HTTPException, ValueError) as error:
        failure = ('network', type(error).__name__)
    finally:
        if connection is not None:
            connection.close()
    if failure:
        raise LimitError(*failure)
    if status != 200:
        raise LimitError('http', str(status))
    if len(raw) > LIMIT:
        raise LimitError('http', 'too large')
    answer = None
    try:
        answer = json.loads(raw)
    except ValueError:
        pass
    if not isinstance(answer, dict):
        raise LimitError('http', 'invalid JSON')
    return answer
