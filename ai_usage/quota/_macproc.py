"""macOS side of _codeium: the processes of this user with their exact argv, the CSRF token a
current Antigravity launcher hands its language server through the environment, and the TCP ports a
process itself listens on, through libproc and sysctl (ctypes). No subprocess.

- Candidates come from proc_listallpids by executable path (proc_pidpath): a language server or agy,
  so no other process's arguments are read.
- A process counts only when its effective, real and saved uid (proc_pidinfo PROC_PIDTBSDINFO) are
  all this user's.
- argv: sysctl KERN_PROCARGS2, the block the kernel keeps for the process (argc, the executable
  path, argv, then the environment). macOS hands it out only for processes of the same user.
- The token: Google's Antigravity hub launchers (2.34 and later) give the app's language server its
  CSRF token in ANTIGRAVITY_SERVER_CSRF_TOKEN instead of argv (CodexBar @ d4cbf118,
  docs/antigravity.md:276-282; Sources/CodexBarCore/Providers/Antigravity/
  AntigravityStatusProbe+DesktopAuth.swift:4-25; DarwinProcessEnumerator.swift:28-48 for the block's
  layout). Only that one variable is taken from the block; every other variable is skipped without
  being kept. An empty or missing environment means no token (Darwin may leave it out). The uid,
  executable path and start time are compared before and after the read, so a pid that ended and
  was reused in between gives nothing.
- Ports: the pid's own socket descriptors (PROC_PIDLISTFDS, then PROC_PIDFDSOCKETINFO) in TCP
  LISTEN state, bound to 127.0.0.1, 0.0.0.0, ::, or ::ffff:127.0.0.1 (CodexBar
  DarwinProcessEnumerator.swift:189-229 does the same). Other users' sockets can't be listed
  without root, so unlike Linux and Windows a port shared with another user's socket is not
  detected; a port that another language server or agy of this user also listens on is refused.
UNVERIFIED: never tried against a real Antigravity on macOS, only against a stand-in server with
the same executable name, flags and environment variable (.github/workflows/antigravity-mac.yml).
"""

import ctypes
import ctypes.util
import os
import socket
import struct

ENV_TOKEN = 'ANTIGRAVITY_SERVER_CSRF_TOKEN'
PROCARGS_LIMIT = 4 * 1024 * 1024       # the kernel's own cap (kern.argmax) is 1 MiB by default
CMDLINE_LIMIT = 256 * 1024
MAX_PIDS = 1 << 17
MAX_FDS = 65536

CTL_KERN = 1
KERN_PROCARGS2 = 49
PROC_PIDLISTFDS = 1
PROC_PIDTBSDINFO = 3
PROC_PIDFDSOCKETINFO = 3
PROX_FDTYPE_SOCKET = 2
SOCKINFO_TCP = 2
TSI_S_LISTEN = 1
INI_IPV4, INI_IPV6 = 0x1, 0x2
PATH_MAX = 4096

# struct proc_bsdinfo (sys/proc_info.h), 136 bytes
BSDINFO_SIZE = 136
_UID, _RUID, _SVUID, _START_SEC, _START_USEC = 20, 28, 36, 120, 128
# struct socket_fdinfo: proc_fileinfo (24 bytes), then socket_info. Offsets from the start:
_SOI_FAMILY = 24 + 160
_SOI_KIND = 24 + 232
_PROTO = 24 + 240                           # union soi_proto: tcp_sockinfo, whose first member is in_sockinfo
_LPORT = _PROTO + 4                         # in_sockinfo.insi_lport (network byte order in an int)
_VFLAG = _PROTO + 24                        # insi_vflag
_LADDR = _PROTO + 48                        # insi_laddr: in4in6_addr (last 4 bytes) or in6_addr
_TCP_STATE = _PROTO + 80                    # tcp_sockinfo.tcpsi_state
SOCKET_FDINFO_MIN = _TCP_STATE + 4
REACHABLE = frozenset({'127.0.0.1', '0.0.0.0', '::', '::ffff:127.0.0.1'})

_lib = None


def _load():
    global _lib
    if _lib is None:
        lib = ctypes.CDLL(ctypes.util.find_library('c') or '/usr/lib/libSystem.B.dylib', use_errno=True)
        lib.proc_listallpids.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.proc_listallpids.restype = ctypes.c_int
        lib.proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        lib.proc_pidpath.restype = ctypes.c_int
        lib.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
        lib.proc_pidinfo.restype = ctypes.c_int
        lib.proc_pidfdinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
        lib.proc_pidfdinfo.restype = ctypes.c_int
        lib.sysctl.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_uint, ctypes.c_void_p,
                               ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p, ctypes.c_size_t]
        lib.sysctl.restype = ctypes.c_int
        _lib = lib
    return _lib


def candidate(path):
    """An executable worth reading: a language server or agy."""
    name = os.path.basename(path).lower()
    return name == 'agy' or name.startswith(('language_server', 'language-server'))


def _path(pid):
    buf = ctypes.create_string_buffer(PATH_MAX)
    length = _load().proc_pidpath(pid, buf, PATH_MAX)
    if length <= 0:
        return None
    try:
        return buf.raw[:length].split(b'\0', 1)[0].decode('utf-8')
    except UnicodeDecodeError:
        return None


def _identity(pid):
    """(uid ok, start time) from proc_bsdinfo, or None when unreadable."""
    buf = ctypes.create_string_buffer(BSDINFO_SIZE)
    if _load().proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, buf, BSDINFO_SIZE) != BSDINFO_SIZE:
        return None
    raw = buf.raw
    mine = os.getuid()
    uids = [struct.unpack_from('<I', raw, offset)[0] for offset in (_UID, _RUID, _SVUID)]
    start = struct.unpack_from('<QQ', raw, _START_SEC)
    return all(uid == mine for uid in uids), start


def owned(pid):
    who = _identity(pid)
    return bool(who and who[0])


def _procargs(pid):
    lib = _load()
    mib = (ctypes.c_int * 3)(CTL_KERN, KERN_PROCARGS2, pid)
    size = ctypes.c_size_t(0)
    if lib.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0 or not 4 <= size.value <= PROCARGS_LIMIT:
        return None
    buf = ctypes.create_string_buffer(size.value)
    if lib.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
        return None
    return buf.raw[:size.value]


def parse_procargs(raw, want_token=False):
    """(argv, token) from a KERN_PROCARGS2 block: argv as exact elements (None when malformed or
    oversized) and, when asked, the ANTIGRAVITY_SERVER_CSRF_TOKEN value (None when absent)."""
    if not raw or len(raw) < 4:
        return None, None
    (argc,) = struct.unpack_from('<i', raw, 0)
    if argc <= 0 or argc > len(raw):
        return None, None
    end = raw.find(b'\0', 4)                 # the executable path
    if end < 0:
        return None, None
    offset = end + 1
    while offset < len(raw) and raw[offset] == 0:
        offset += 1
    argv = []
    for _ in range(argc):
        end = raw.find(b'\0', offset)
        if end < 0:
            return None, None
        try:
            argv.append(raw[offset:end].decode('utf-8'))
        except UnicodeDecodeError:
            return None, None
        offset = end + 1
    if sum(len(item) + 1 for item in argv) > CMDLINE_LIMIT:
        return None, None
    token = None
    if want_token:
        prefix = ENV_TOKEN.encode() + b'='
        while offset < len(raw):
            end = raw.find(b'\0', offset)
            if end < 0 or end == offset:      # the end of the environment (or padding after it)
                break
            if raw.startswith(prefix, offset):
                try:
                    token = raw[offset + len(prefix):end].decode('ascii')
                except UnicodeDecodeError:
                    token = None
            offset = end + 1
    return tuple(argv), token


def argv_of(pid):
    """The process's argv as exact elements; None for another user's process or when unreadable."""
    if not owned(pid):
        return None
    argv, _ = parse_procargs(_procargs(pid))
    return argv if owned(pid) else None


def env_token(pid, argv):
    """The ANTIGRAVITY_SERVER_CSRF_TOKEN this process was started with, or None. The process must be
    this user's, before and after the read, with the same executable path, start time and argv."""
    before, path = _identity(pid), _path(pid)
    if not before or not before[0] or not path:
        return None
    found, token = parse_procargs(_procargs(pid), want_token=True)
    after = _identity(pid)
    if found != argv or after != before or _path(pid) != path:
        return None
    return token


def processes():
    """(pid, argv) of this user's language servers and agy processes, by pid."""
    lib = _load()
    count = lib.proc_listallpids(None, 0)
    if count <= 0:
        return []
    count = min(count + 64, MAX_PIDS)
    pids = (ctypes.c_int * count)()
    got = lib.proc_listallpids(pids, ctypes.sizeof(pids))
    if got <= 0:
        return []
    found = []
    for pid in sorted(set(pids[:min(got, count)])):
        if pid <= 0:
            continue
        path = _path(pid)
        if not path or not candidate(path) or not owned(pid):
            continue
        argv = argv_of(pid)
        if argv:
            found.append((pid, argv))
    return found


def _fds(pid):
    lib = _load()
    size = lib.proc_pidinfo(pid, PROC_PIDLISTFDS, 0, None, 0)
    if size <= 0:
        return []
    size = min(size + 64 * 8, MAX_FDS * 8)
    buf = ctypes.create_string_buffer(size)
    got = lib.proc_pidinfo(pid, PROC_PIDLISTFDS, 0, buf, size)
    if got <= 0:
        return []
    return [fd for fd, kind in struct.iter_unpack('<iI', buf.raw[:got - got % 8]) if kind == PROX_FDTYPE_SOCKET]


def parse_socket(raw):
    """(address, port) of a TCP socket in LISTEN state from a socket_fdinfo, else None."""
    if len(raw) < SOCKET_FDINFO_MIN:
        return None
    (kind,) = struct.unpack_from('<i', raw, _SOI_KIND)
    (state,) = struct.unpack_from('<i', raw, _TCP_STATE)
    if kind != SOCKINFO_TCP or state != TSI_S_LISTEN:
        return None
    (lport,) = struct.unpack_from('<I', raw, _LPORT)
    port = socket.ntohs(lport & 0xFFFF)
    flag = raw[_VFLAG]
    if flag & INI_IPV6:
        address = socket.inet_ntop(socket.AF_INET6, raw[_LADDR:_LADDR + 16])
    elif flag & INI_IPV4:
        address = socket.inet_ntop(socket.AF_INET, raw[_LADDR + 12:_LADDR + 16])
    else:
        return None
    return address, port


def _listening(pid):
    lib = _load()
    size = 2048
    found = set()
    for fd in _fds(pid):
        buf = ctypes.create_string_buffer(size)
        got = lib.proc_pidfdinfo(pid, fd, PROC_PIDFDSOCKETINFO, buf, size)
        if got <= 0:
            continue
        row = parse_socket(buf.raw[:got])
        if row:
            found.add(row)
    return found


def listening_ports(pid):
    """Ports on which ``pid`` itself listens, reachable at 127.0.0.1; a port that another process of
    this user (a language server or agy) also listens on is refused."""
    mine = {port for address, port in _listening(pid) if address in REACHABLE and 0 < port < 65536}
    if not mine:
        return ()
    others = set()
    for other, _ in processes():
        if other != pid:
            others.update(port for _, port in _listening(other))
    return tuple(sorted(mine - others))
