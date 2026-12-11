"""Windows side of _codeium: the processes of this user with their exact argv, and the TCP ports a
process itself listens on, through the Win32 API (ctypes). No subprocess, no PEB reading.

- Candidates come from a Toolhelp process snapshot by executable name (a language server or agy),
  so no other process is opened.
- A process counts only when the user SID of its primary token equals this process's (OpenProcess
  with PROCESS_QUERY_LIMITED_INFORMATION, OpenProcessToken, GetTokenInformation(TokenUser), EqualSid).
- argv: NtQueryInformationProcess(ProcessCommandLineInformation = 60, Windows 8.1+) gives the
  command line as the process was started; CommandLineToArgvW splits it the way the C runtime
  does. Nothing else of the process is read.
- Ports: GetExtendedTcpTable(AF_INET, TCP_TABLE_OWNER_PID_ALL) rows in LISTEN state, bound to
  127.0.0.1 or 0.0.0.0, owned by the pid. A port another process also listens on is refused.
  IPv6 listeners are not used: 127.0.0.1 never reaches them (IPV6_V6ONLY is Windows' default).
UNVERIFIED: never tried against a real Antigravity on Windows, only against a stand-in server with
the same executable name and flags (.github/workflows/antigravity-windows.yml). Henrik-3/
AntigravityQuota issue #37 reports agy.exe's loopback listeners showing an odd state in
Get-NetTCPConnection; here only MIB_TCP_STATE_LISTEN rows count.
"""

import ctypes
import socket
import struct
from ctypes import wintypes

CMDLINE_LIMIT = 256 * 1024
TABLE_LIMIT = 32 * 1024 * 1024
NAMES = ('agy.exe',)                         # plus language_server*.exe, see candidate()

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_USER_CLASS = 1
COMMAND_LINE_CLASS = 60
STATUS_INFO_LENGTH_MISMATCH = 0xC0000004
STATUS_BUFFER_TOO_SMALL = 0xC0000023
STATUS_BUFFER_OVERFLOW = 0x80000005
TH32CS_SNAPPROCESS = 0x00000002
ERROR_INSUFFICIENT_BUFFER = 122
AF_INET = 2
TCP_TABLE_OWNER_PID_ALL = 5
MIB_TCP_STATE_LISTEN = 2
REACHABLE = ('127.0.0.1', '0.0.0.0')
INVALID_HANDLE = ctypes.c_void_p(-1).value


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD),
                ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', wintypes.DWORD),
                ('cntThreads', wintypes.DWORD), ('th32ParentProcessID', wintypes.DWORD),
                ('pcPriClassBase', ctypes.c_long), ('dwFlags', wintypes.DWORD),
                ('szExeFile', ctypes.c_wchar * 260)]


class UNICODE_STRING(ctypes.Structure):
    _fields_ = [('Length', ctypes.c_ushort), ('MaximumLength', ctypes.c_ushort), ('Buffer', ctypes.c_void_p)]


class SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [('Sid', ctypes.c_void_p), ('Attributes', wintypes.DWORD)]


_api = None


def _load():
    global _api
    if _api is None:
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        adv = ctypes.WinDLL('advapi32', use_last_error=True)
        ntdll = ctypes.WinDLL('ntdll')
        shell = ctypes.WinDLL('shell32', use_last_error=True)
        iph = ctypes.WinDLL('iphlpapi')
        k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k32.Process32FirstW.restype = k32.Process32NextW.restype = wintypes.BOOL
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.LocalFree.argtypes = [ctypes.c_void_p]
        k32.LocalFree.restype = ctypes.c_void_p
        adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        adv.OpenProcessToken.restype = wintypes.BOOL
        adv.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                            ctypes.POINTER(wintypes.DWORD)]
        adv.GetTokenInformation.restype = wintypes.BOOL
        adv.EqualSid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        adv.EqualSid.restype = wintypes.BOOL
        ntdll.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong,
                                                    ctypes.POINTER(ctypes.c_ulong)]
        ntdll.NtQueryInformationProcess.restype = ctypes.c_ulong
        shell.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
        shell.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
        iph.GetExtendedTcpTable.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL,
                                            wintypes.ULONG, ctypes.c_int, wintypes.ULONG]
        iph.GetExtendedTcpTable.restype = wintypes.DWORD
        _api = (k32, adv, ntdll, shell, iph)
    return _api


def candidate(name):
    """An executable name worth opening: a language server or agy."""
    name = name.lower()
    return name in NAMES or (name.startswith(('language_server', 'language-server')) and name.endswith('.exe'))


def _user_sid(k32, adv, process):
    """(buffer, sid pointer) of a process's token user, or None."""
    token = wintypes.HANDLE()
    if not adv.OpenProcessToken(process, TOKEN_QUERY, ctypes.byref(token)):
        return None
    try:
        size = wintypes.DWORD()
        adv.GetTokenInformation(token, TOKEN_USER_CLASS, None, 0, ctypes.byref(size))
        if not 0 < size.value <= 4096:
            return None
        buf = ctypes.create_string_buffer(size.value)
        if not adv.GetTokenInformation(token, TOKEN_USER_CLASS, buf, size, ctypes.byref(size)):
            return None
        return buf, SID_AND_ATTRIBUTES.from_buffer(buf).Sid
    finally:
        k32.CloseHandle(token)


_mine = None


def _my_sid():
    global _mine
    if _mine is None:
        k32, adv, *_ = _load()
        _mine = _user_sid(k32, adv, k32.GetCurrentProcess()) or False
    return _mine or None


def _open(pid):
    k32 = _load()[0]
    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    return handle or None


def _owned_handle(handle):
    k32, adv, *_ = _load()
    mine, theirs = _my_sid(), _user_sid(k32, adv, handle)
    return bool(mine and theirs and adv.EqualSid(mine[1], theirs[1]))


def _command_line(handle):
    ntdll = _load()[2]
    size = ctypes.c_ulong(0)
    status = ntdll.NtQueryInformationProcess(handle, COMMAND_LINE_CLASS, None, 0, ctypes.byref(size))
    if status not in (STATUS_INFO_LENGTH_MISMATCH, STATUS_BUFFER_TOO_SMALL, STATUS_BUFFER_OVERFLOW, 0):
        return None
    if not ctypes.sizeof(UNICODE_STRING) <= size.value <= CMDLINE_LIMIT * 2 + 64:
        return None
    buf = ctypes.create_string_buffer(size.value)
    if ntdll.NtQueryInformationProcess(handle, COMMAND_LINE_CLASS, buf, size.value, ctypes.byref(size)) != 0:
        return None
    text = UNICODE_STRING.from_buffer(buf)
    start, end = ctypes.addressof(buf), ctypes.addressof(buf) + len(buf)
    if not text.Buffer or not (start <= text.Buffer and text.Buffer + text.Length <= end):
        return None                                       # the string must lie inside our own buffer
    return ctypes.wstring_at(text.Buffer, text.Length // 2)


def _split(line):
    if not line or len(line) > CMDLINE_LIMIT:
        return None
    shell, k32 = _load()[3], _load()[0]
    count = ctypes.c_int(0)
    argv = shell.CommandLineToArgvW(line, ctypes.byref(count))
    if not argv:
        return None
    try:
        return tuple(argv[index] for index in range(count.value)) or None
    finally:
        k32.LocalFree(ctypes.cast(argv, ctypes.c_void_p))


def owned(pid):
    handle = _open(pid)
    if not handle:
        return False
    try:
        return _owned_handle(handle)
    finally:
        _load()[0].CloseHandle(handle)


def argv_of(pid):
    """The process's argv as CommandLineToArgvW splits its command line; None for another user's
    process or when unreadable."""
    handle = _open(pid)
    if not handle:
        return None
    try:
        if not _owned_handle(handle):
            return None
        return _split(_command_line(handle))
    finally:
        _load()[0].CloseHandle(handle)


def processes():
    """(pid, argv) of this user's language servers and agy processes, by pid."""
    k32 = _load()[0]
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE:
        return []
    pids = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        more = k32.Process32FirstW(snap, ctypes.byref(entry))
        while more:
            if entry.th32ProcessID and candidate(entry.szExeFile):
                pids.append(entry.th32ProcessID)
            more = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    found = []
    for pid in sorted(set(pids)):
        argv = argv_of(pid)
        if argv:
            found.append((pid, argv))
    return found


def _tcp_rows():
    """(state, address, port, pid) of every IPv4 TCP row; None when the table can't be read."""
    iph = _load()[4]
    size = wintypes.DWORD(64 * 1024)
    for _ in range(5):
        if size.value > TABLE_LIMIT:
            return None
        buf = ctypes.create_string_buffer(size.value)
        result = iph.GetExtendedTcpTable(buf, ctypes.byref(size), False, AF_INET, TCP_TABLE_OWNER_PID_ALL, 0)
        if result == ERROR_INSUFFICIENT_BUFFER:
            size = wintypes.DWORD(size.value + 16 * 1024)
            continue
        if result != 0:
            return None
        raw = buf.raw
        (count,) = struct.unpack_from('<I', raw, 0)
        if 4 + count * 24 > len(raw):
            return None
        rows = []
        for index in range(count):
            state, local, port, _remote, _rport, pid = struct.unpack_from('<6I', raw, 4 + index * 24)
            rows.append((state, socket.inet_ntoa(struct.pack('<I', local)), socket.ntohs(port & 0xFFFF), pid))
        return rows
    return None


def listening_ports(pid):
    """Ports on which ``pid`` itself listens, reachable at 127.0.0.1 and listened on by no other process."""
    rows = _tcp_rows()
    if not rows:
        return ()
    listen = [(address, port, owner) for state, address, port, owner in rows
              if state == MIB_TCP_STATE_LISTEN and address in REACHABLE]
    mine = {port for address, port, owner in listen if owner == pid}
    other = {port for address, port, owner in listen if owner != pid}
    return tuple(sorted(port for port in mine - other if 0 < port < 65536))
