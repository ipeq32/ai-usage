"""The background service the Plasma widget starts over D-Bus, and the single-instance locks.

Qt Core, Qt Network (the local lock socket) and Qt D-Bus only: no GUI library is loaded, so the
service stays small. Windows run in a separate client process (remote.py)."""

import hashlib
import os
import sys
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from . import autostart, bus
from .backend import Backend, desktop_notify
from .service import Service
from .storage import read_json


def open_path(path):
    """Open a folder in the file manager without a GUI application object."""
    import subprocess
    opener = 'open' if sys.platform == 'darwin' else 'xdg-open'
    try:
        subprocess.Popen([opener, path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def spawn_client(tab='limits', pick=''):
    """Start (or wake) the window client; it reads everything from this service over D-Bus."""
    import subprocess
    args = [sys.executable, '-m', 'ai_usage', '--client', '--tab', tab or 'limits']
    if pick in ('claude', 'codex'):
        args += ['--pick', pick]
    try:
        subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, cwd=str(Path.home()))
    except OSError:
        pass


class ServiceApp(QObject):
    """The background service the Plasma widget starts over D-Bus. It loads no GUI library:
    a QCoreApplication, the data backend and the bus endpoint. Windows run as a separate
    client process (see remote.py) and end when closed."""

    def __init__(self, app, service, demo=False):
        super().__init__()
        self.app = app
        self.backend = Backend(service, demo)
        self.backend.plasmoid = not demo and autostart.plasmoid_active()
        self.backend.on_notify = None if demo else desktop_notify
        self.backend.on_open_window = self.open_window
        self.backend.on_pick_profile = lambda agent: self.open_window('settings', agent)
        self.backend.on_open_dir = open_path
        self.backend.on_open_url = open_path
        self.backend.service_mode = True
        self.tray = self.window = None
        self.bus = None if demo else bus.register(self.backend)
        self.trim = QTimer(self)
        self.trim.setSingleShot(True)
        self.trim.setInterval(5000)            # five seconds after the last change has settled
        self.trim.timeout.connect(give_back_memory)
        self.backend.stateJsonChanged.connect(self.trim.start)
        if not demo:
            QTimer.singleShot(0, self.backend.refresh)

    def open_window(self, tab='limits', pick=''):
        if not self.backend.demo:
            spawn_client(tab or 'limits', pick)


def instance_name(root, kind=''):
    """Lock name for one data folder: instances that keep separate data never block each other."""
    user = os.getuid() if hasattr(os, 'getuid') else os.environ.get('USERNAME', '')
    folder = hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:10]
    return f'ai-usage{"-" + kind if kind else ""}-{user}-{folder}'


def single_instance(name, wake=True, message=b'show'):
    """Return a listening server, or None when another instance runs. Only a launch from the
    menu (wake) asks it to show its window; login items and D-Bus activation just step aside."""
    socket = QLocalSocket()
    socket.connectToServer(name)
    if socket.waitForConnected(300):
        if wake:
            socket.write(message)
            socket.flush()
            socket.waitForBytesWritten(300)
        socket.disconnectFromServer()
        return None
    QLocalServer.removeServer(name)
    server = QLocalServer()
    server.listen(name)
    return server


def be_gentle():
    """Fewer malloc arenas, so the short-lived worker threads do not each keep a heap of their
    own. (Their CPU and I/O priority is lowered per thread, see backend.background.)"""
    if sys.platform.startswith('linux'):
        try:
            import ctypes
            ctypes.CDLL('libc.so.6').mallopt(-8, 2)       # M_ARENA_MAX
        except (OSError, AttributeError):
            pass


def give_back_memory():
    """Return freed heap pages to the system after a refresh (glibc keeps them otherwise)."""
    import gc
    gc.collect()
    if sys.platform.startswith('linux'):
        try:
            import ctypes
            ctypes.CDLL('libc.so.6').malloc_trim(0)
        except (OSError, AttributeError):
            pass


def run_service(root, demo=False, show=''):
    """``show``: a tab to open in a window client once running (a menu launch). When the
    service already runs, it is asked to open that window instead."""
    be_gentle()
    app = QCoreApplication.instance() or QCoreApplication(sys.argv[:1])
    app.setApplicationName('AI Usage')
    server = None
    if not demo:
        server = single_instance(instance_name(root), wake=bool(show), message=f'show:{show}'.encode())
        if server is None:
            return 0
    if demo:
        from .demo import DemoService
        service = DemoService(root)
    else:
        service = Service(root)
        service.auto_aliases = read_json(Path(root) / 'aliases-auto.json', {})
    main = ServiceApp(app, service, demo)
    if not demo and main.bus is None:
        return 1        # another process already serves the bus name
    if server is not None:
        def incoming():   # a menu launch while the service runs: show the window client
            connection = server.nextPendingConnection()
            if connection is not None:
                connection.readyRead.connect(lambda: main.open_window(
                    bytes(connection.readAll()).decode(errors='replace').partition(':')[2] or 'limits'))
        server.newConnection.connect(incoming)
    if show:
        QTimer.singleShot(0, lambda: main.open_window(show))
    return app.exec()
