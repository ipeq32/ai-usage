"""A window that shows the running background service's data instead of reading it again.

On Plasma the service (``ai-usage --service``) runs without any GUI library loaded. When the
user asks for a window, it starts this short-lived client: the same views, fed over the same
D-Bus interface the Plasma widget uses, and every change goes back to the one service that
owns the settings. Closing the window ends the client and frees its memory.
"""

import json
import os
import sys

from PySide6.QtCore import Property, QObject, QTimer, QUrl, Signal, Slot
from PySide6.QtDBus import QDBusConnection, QDBusMessage, QDBusPendingCallWatcher

from . import bus as endpoint


class RemoteBackend(QObject):
    stateJsonChanged = Signal()
    showTab = Signal(str)

    def __init__(self, dark=lambda: True, font=''):
        super().__init__()
        self.bus = QDBusConnection.sessionBus()
        self.dark = dark                 # callable: the desktop's current light/dark
        self.font = font
        self.raw = ''
        self.rev = ''
        self.lang = ''
        self.strings = {}
        self.state = {}
        self._state = '{}'
        self._waiting = False
        self._watchers = set()
        self.on_close = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(1000)
        self.poll()

    @Property(str, notify=stateJsonChanged)
    def stateJson(self):
        return self._state

    # transport -----------------------------------------------------------------------

    def _message(self, member, *args):
        message = QDBusMessage.createMethodCall(endpoint.SERVICE, endpoint.PATH, endpoint.INTERFACE, member)
        message.setArguments(list(args))
        return message

    def _async(self, message, done):
        watcher = QDBusPendingCallWatcher(self.bus.asyncCall(message, 15000), self)
        self._watchers.add(watcher)

        def finished(item):
            self._watchers.discard(item)
            reply = item.reply()
            item.deleteLater()
            args = reply.arguments() if reply.type() == QDBusMessage.MessageType.ReplyMessage else None
            done(args[0] if args else None)
        watcher.finished.connect(finished)

    def poll(self):
        if self._waiting:
            return
        self._waiting = True

        def done(text):
            self._waiting = False
            if text is None:
                self.rev = ''        # the service went away; the bus starts it again on the next call
                return
            if text:
                self.raw, self.state = text, json.loads(text)
                self.rev = str(self.state.get('rev', ''))
                if self.state.get('lang') != self.lang:
                    reply = self.bus.call(self._message('Strings', self.state.get('lang') or ''))
                    if reply.type() == QDBusMessage.MessageType.ReplyMessage and reply.arguments():
                        self.strings, self.lang = json.loads(reply.arguments()[0]), self.state.get('lang')
                self.rebuild()
        self._async(self._message('Core', self.rev), done)

    def rebuild(self):
        if not self.raw:
            return
        state = json.loads(self.raw)
        state['strings'] = self.strings
        state['font'] = self.font
        state['embedded'] = True          # the service keeps running when this window closes
        theme = (state.get('settings') or {}).get('theme', 'system')
        state['dark'] = True if theme == 'dark' else False if theme == 'light' else self.dark()
        self._state = json.dumps(state, ensure_ascii=False)
        self.stateJsonChanged.emit()

    def call(self, name, *args):
        self._async(self._message('Call', name, json.dumps(list(args))), lambda _: self.poll())

    # the slots the shared views call ---------------------------------------------------

    @Slot()
    def refresh(self):
        self.call('refresh')

    @Slot()
    def rescan(self):
        self.call('rescan')

    @Slot(str, 'QVariant')
    def setOption(self, key, value):
        self.call('setOption', key, value)

    @Slot(str, str, str)
    def setTokenFilter(self, period, agent, route):
        self.call('setTokenFilter', period, agent, route)

    @Slot(str, bool)
    def setIncluded(self, key, on):
        self.call('setIncluded', key, on)

    @Slot(str, str)
    def setAlias(self, model, target):
        self.call('setAlias', model, target)

    @Slot(str, str)
    def setOmni(self, url, token):
        self.call('setOmni', url, token)

    @Slot(str, str)
    def testOmni(self, url, token):
        self.call('testOmni', url, token)

    @Slot(str)
    def addProfile(self, agent):
        from PySide6.QtWidgets import QFileDialog
        title = (self.strings.get('set.pickProfile') or '%1').replace('%1', 'Claude Code' if agent == 'claude' else 'Codex')
        path = QFileDialog.getExistingDirectory(None, title, os.path.expanduser('~'))
        if path:
            self.call('addProfilePath', agent, path)

    @Slot(str, str)
    def removeProfile(self, agent, path):
        self.call('removeProfile', agent, path)

    @Slot(bool)
    def setAutostart(self, on):
        self.call('setAutostart', on)

    @Slot()
    def checkUpdate(self):
        self.call('checkUpdate')

    @Slot()
    def installUpdate(self):
        self.call('installUpdate')

    @Slot(str, str, str)
    def addRouter(self, kind, url, token):
        self.call('addRouter', kind, url, token)

    @Slot(str)
    def removeRouter(self, rid):
        self.call('removeRouter', rid)

    @Slot(str, str, str)
    def testRouter(self, kind, url, token):
        self.call('testRouter', kind, url, token)

    @Slot(str, str, str, str)
    def addApiKey(self, provider, label, key, options):
        self.call('addApiKey', provider, label, key, options)

    @Slot(str)
    def removeApiKey(self, cid):
        self.call('removeApiKey', cid)

    @Slot(str, bool)
    def setLocalQuota(self, pid, on):
        self.call('setLocalQuota', pid, on)

    @Slot(str, bool)
    def setAgentLogs(self, agent, on):
        self.call('setAgentLogs', agent, on)

    @Slot()
    def setupClaude(self):
        self.call('setupClaude')

    @Slot()
    def openDataDir(self):
        from PySide6.QtGui import QDesktopServices
        folder = (self.state.get('settings') or {}).get('dataDir')
        if folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    @Slot()
    def openStartupSettings(self):
        pass   # the Microsoft Store build only (Windows); there is no window client there

    @Slot(str)
    def openWindow(self, tab):
        if tab:
            self.showTab.emit(tab)

    @Slot()
    def closePanel(self):
        pass

    @Slot()
    def quit(self):
        if self.on_close:
            self.on_close()


def run_client(tab='limits', pick=''):
    """The window process. One per user: a second start shows the first one's window."""
    from PySide6.QtGui import QFontDatabase, QIcon
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtWidgets import QApplication

    from . import autostart
    from .daemon import instance_name, single_instance
    from .gui import Window, intro, system_dark

    # Qt's own software renderer: a few flat cards need no OpenGL context, which costs a few
    # hundred MB (and spins up llvmpipe threads where the GPU driver is not used). A user's own
    # choice of backend wins.
    os.environ.setdefault('QT_QUICK_BACKEND', 'software')
    QQuickStyle.setStyle('Basic')
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName('AI Usage')
    app.setDesktopFileName(autostart.APP_ID)
    app.setWindowIcon(QIcon(os.path.join(os.path.dirname(__file__), 'icon.svg')))
    from .storage import data_dir
    server = single_instance(instance_name(data_dir(), 'client'), message=f'show:{tab}'.encode())
    if server is None:
        return 0
    backend = RemoteBackend(lambda: system_dark(app), 'Inter' if 'Inter' in QFontDatabase.families() else '')
    window = Window(backend)
    backend.on_close = window.close
    hints = app.styleHints()
    if hasattr(hints, 'colorSchemeChanged'):
        hints.colorSchemeChanged.connect(lambda *_: backend.rebuild())

    def show(name):
        if name:
            backend.showTab.emit(name)
        appearing = not window.isVisible()
        window.show()
        window.raise_()
        window.activateWindow()
        if appearing:
            intro(window.view)

    def incoming():
        connection = server.nextPendingConnection()
        if connection is not None:
            connection.readyRead.connect(
                lambda: show(bytes(connection.readAll()).decode(errors='replace').partition(':')[2]))
    server.newConnection.connect(incoming)
    show(tab)
    if pick in ('claude', 'codex'):
        QTimer.singleShot(300, lambda: backend.addProfile(pick))
    return app.exec()
