"""Session D-Bus endpoint for the Plasma widget.

The widget polls State(rev) and gets the same JSON document the Qt views read (or '' when
nothing changed since rev). Call(name, args) runs one of the view slots; args is a JSON list.
Only the slots below are reachable, each with its argument types, so the bus can never reach
anything else in the process.
"""

import json

SERVICE = 'io.aiusage.Daemon'
PATH = '/io/aiusage/Backend'
INTERFACE = 'io.aiusage.Backend'

CALLS = {
    'refresh': (), 'rescan': (), 'openDataDir': (), 'setupClaude': (),
    'openWindow': (str,), 'addProfile': (str,), 'addProfilePath': (str, str), 'setAutostart': (bool,),
    'setOption': (str, object), 'setIncluded': (str, bool), 'setAlias': (str, str),
    'setOmni': (str, str), 'testOmni': (str, str), 'removeProfile': (str, str),
    'setTokenFilter': (str, str, str),
    'addRouter': (str, str, str), 'removeRouter': (str,), 'testRouter': (str, str, str),
    'addApiKey': (str, str, str, str), 'removeApiKey': (str,), 'setLocalQuota': (str, bool),
    'setAgentLogs': (str, bool), 'checkUpdate': (), 'installUpdate': (),
}


def dispatch(backend, name, args_json):
    """Run one allowed slot; returns 'ok' or a short error text (never raises)."""
    types = CALLS.get(name)
    if types is None:
        return f'error: unknown call {name}'
    try:
        args = json.loads(args_json or '[]')
    except ValueError:
        return 'error: arguments are not JSON'
    if not isinstance(args, list) or len(args) != len(types):
        return f'error: {name} takes {len(types)} arguments'
    for value, kind in zip(args, types):
        if kind is not object and not isinstance(value, kind):
            return f'error: {name} got {type(value).__name__}, expected {kind.__name__}'
        if kind is object and not isinstance(value, (str, bool, int, float)):
            return f'error: {name} takes a plain value'
    try:
        getattr(backend, name)(*args)
    except Exception as error:   # a bad call must never take the service down
        return f'error: {type(error).__name__}: {error}'
    return 'ok'


def register(backend):
    """Publish the backend on the session bus; None when there is no bus or the name is taken."""
    try:
        from PySide6.QtCore import ClassInfo, QObject, Slot
        from PySide6.QtDBus import QDBusAbstractAdaptor, QDBusConnection
    except ImportError:
        return None

    @ClassInfo({'D-Bus Interface': INTERFACE})
    class Adaptor(QDBusAbstractAdaptor):
        def __init__(self, parent):
            super().__init__(parent)

        @Slot(str, result=str)
        def State(self, rev):
            # with the UI strings inline: what widgets installed before 1.1 read
            text = backend.state_text(strings=True)
            return '' if rev == str(backend.rev) else text

        @Slot(str, result=str)
        def Core(self, rev):
            # the state without the strings (they change only with the language: see Strings)
            text = backend.state_text(strings=False)
            return '' if rev == str(backend.rev) else text

        @Slot(str, result=str)
        def Strings(self, lang):
            return backend.strings_text(lang)

        @Slot(str, str, result=str)
        def Call(self, name, args):
            return dispatch(backend, name, args)

    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        return None
    holder = QObject(backend)
    holder.adaptor = Adaptor(holder)
    if not bus.registerObject(PATH, holder) or not bus.registerService(SERVICE):
        bus.unregisterObject(PATH)
        holder.deleteLater()
        return None
    return holder
