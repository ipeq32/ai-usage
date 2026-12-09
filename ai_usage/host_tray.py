from gi.repository import Gio, GLib
from PySide6.QtCore import QAbstractEventDispatcher, QPoint, QRect
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication


ITEM = 'org.kde.StatusNotifierItem'
MENU = 'com.canonical.dbusmenu'
WATCHER = 'org.kde.StatusNotifierWatcher'
VAR = GLib.Variant
ITEM_PATH, MENU_PATH = '/StatusNotifierItem', '/Menu'


def interface(name, properties, methods, signals):
    body = ''.join(f'<property name="{key}" type="{kind}" access="read"/>' for key, kind in properties.items())
    for method, (inputs, outputs) in methods.items():
        args = ''.join(f'<arg type="{kind}" direction="{direction}"/>' for direction, group in
                       [('in', inputs), ('out', outputs)] for kind in group)
        body += f'<method name="{method}">{args}</method>'
    for signal, types in signals.items():
        args = ''.join(f'<arg type="{kind}"/>' for kind in types)
        body += f'<signal name="{signal}">{args}</signal>'
    return Gio.DBusNodeInfo.new_for_xml(f'<node><interface name="{name}">{body}</interface></node>')


class HostItem:
    def __init__(self, bus, menu, fallback):
        self.bus, self.menu, self.fallback = bus, menu, fallback
        self.revision, self.rows, self.ids, self.next_id = 0, {}, {}, 1
        self.icon_key, self.tooltip = None, ''
        self.pixmaps = []
        self.watch, self.objects = 0, []
        self.registrar = None
        self.snapshot = None
        item = interface(ITEM, {'Category': 's', 'Id': 's', 'Title': 's', 'Status': 's', 'WindowId': 'u',
                                'ItemIsMenu': 'b', 'Menu': 'o', 'IconName': 's', 'IconPixmap': 'a(iiay)',
                                'ToolTip': '(sa(iiay)ss)'},
                         {method: (['i', 'i'], []) for method in ('Activate', 'ContextMenu', 'SecondaryActivate')},
                         {'NewIcon': [], 'NewToolTip': []})
        layout = interface(MENU, {'Version': 'u', 'TextDirection': 's', 'Status': 's', 'IconThemePath': 'as'},
                           {'GetLayout': (['i', 'i', 'as'], ['u', '(ia{sv}av)']),
                            'GetGroupProperties': (['ai', 'as'], ['a(ia{sv})']),
                            'GetProperty': (['i', 's'], ['v']), 'AboutToShow': (['i'], ['b']),
                            'AboutToShowGroup': (['ai'], ['ai', 'ai']),
                            'Event': (['i', 's', 'v', 'u'], []), 'EventGroup': (['a(isvu)'], ['ai'])},
                           {'LayoutUpdated': ['u', 'i']})
        try:
            for path, node in [(ITEM_PATH, item), (MENU_PATH, layout)]:
                self.objects.append(bus.register_object(path, node.interfaces[0], self.call, self.property, None))
        except GLib.Error:
            self.close()
            raise

    def property(self, bus, sender, path, iface, key):
        props = {'Version': ('u', 3), 'TextDirection': ('s', 'ltr'), 'Status': ('s', 'normal'), 'IconThemePath': ('as', [])}
        if iface == ITEM:
            props = {'Category': ('s', 'ApplicationStatus'), 'Id': ('s', 'ai-usage'), 'Title': ('s', 'AI Usage'),
                     'Status': ('s', 'Active'), 'WindowId': ('u', 0), 'ItemIsMenu': ('b', False),
                     'Menu': ('o', MENU_PATH), 'IconName': ('s', ''), 'IconPixmap': ('a(iiay)', self.pixmaps),
                     'ToolTip': ('(sa(iiay)ss)', ('', [], 'AI Usage', self.tooltip))}
        return VAR(*props[key])

    def update(self, icon, tooltip):
        if icon.cacheKey() != self.icon_key:
            self.icon_key = icon.cacheKey()
            self.pixmaps = []
            for size in (22, 32, 48):
                image = icon.pixmap(size).toImage().convertToFormat(QImage.Format.Format_RGBA8888)
                rgba = bytes(image.constBits())
                argb = bytearray(len(rgba))
                for offset in range(4):
                    argb[offset::4] = rgba[(offset + 3) % 4::4]
                self.pixmaps.append((image.width(), image.height(), bytes(argb)))
            self.bus.emit_signal(None, ITEM_PATH, ITEM, 'NewIcon', None)
        if tooltip != self.tooltip:
            self.tooltip = tooltip
            self.bus.emit_signal(None, ITEM_PATH, ITEM, 'NewToolTip', None)
        actions = self.menu.actions()
        self.ids = {action: self.ids[action] for action in actions if action in self.ids}
        for action in actions:
            if action not in self.ids:
                self.ids[action] = self.next_id
                self.next_id += 1
        snapshot = [(self.ids[action], action.text(), action.isEnabled(), action.isSeparator()) for action in actions]
        if snapshot != self.snapshot:
            self.snapshot = snapshot
            self.rows = {self.ids[action]: action for action in actions}
            self.revision += 1
            self.bus.emit_signal(None, MENU_PATH, MENU, 'LayoutUpdated', VAR('(ui)', (self.revision, 0)))

    def attributes(self, item_id, keys):
        if item_id == 0:
            result = {'children-display': VAR('s', 'submenu')}
        else:
            action = self.rows[item_id]
            result = {'type': VAR('s', 'separator')} if action.isSeparator() else {
                'label': VAR('s', action.text().replace('&&', '&').replace('_', '__')),
                'enabled': VAR('b', action.isEnabled())}
        return {key: value for key, value in result.items() if not keys or key in keys}

    def event(self, item_id, name, data, timestamp):
        if item_id not in self.rows:
            return False
        action = self.rows[item_id]
        if name == 'clicked' and action.isEnabled() and not action.isSeparator():
            action.trigger()
        return True

    def call(self, bus, sender, path, iface, method, parameters, invocation):
        args = parameters.unpack()
        answer = None
        try:
            if iface == ITEM:
                if method == 'Activate':
                    self.fallback(QRect() if args in ((-1, -1), (0, 0)) else QRect(*args, 1, 1))
                elif method == 'ContextMenu':
                    self.menu.popup(QPoint(*args))
            elif method == 'GetLayout':
                parent, depth, keys = args
                children = [VAR('(ia{sv}av)', (key, self.attributes(key, keys), [])) for key in self.rows] if parent == 0 and depth else []
                answer = VAR('(u(ia{sv}av))', (self.revision, (parent, self.attributes(parent, keys), children)))
            elif method == 'GetGroupProperties':
                ids, keys = args
                answer = VAR('(a(ia{sv}))', ([(key, self.attributes(key, keys)) for key in ids or self.rows if key == 0 or key in self.rows],))
            elif method == 'GetProperty':
                key, name = args
                answer = VAR('(v)', (self.attributes(key, [name])[name],))
            elif method == 'AboutToShow':
                answer = VAR('(b)', (False,))
            elif method == 'AboutToShowGroup':
                answer = VAR('(aiai)', ([], []))
            elif method == 'Event':
                self.event(*args)
            elif method == 'EventGroup':
                answer = VAR('(ai)', ([event[0] for event in args[0] if not self.event(*event)],))
        except KeyError:
            invocation.return_dbus_error('com.canonical.dbusmenu.Error.UnknownItem', 'Unknown item or property')
            return
        invocation.return_value(answer)

    def close(self):
        if self.watch:
            Gio.bus_unwatch_name(self.watch)
            self.watch = 0
        for handle in self.objects:
            self.bus.unregister_object(handle)
        self.objects.clear()


def attach(tray, menu, fallback):
    if 'glib' not in QAbstractEventDispatcher.instance().metaObject().className().lower():
        return None
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        item = HostItem(bus, menu, fallback)
    except GLib.Error:
        return None
    item.update(tray.icon(), tray.toolTip())

    def appeared(bus, name, owner):
        item.registrar = owner
        def registered(bus, result):
            if item.registrar != owner or not item.objects:
                return
            try:
                bus.call_finish(result)
                tray.hide()
            except GLib.Error:
                tray.show()
        bus.call(owner, '/StatusNotifierWatcher', WATCHER, 'RegisterStatusNotifierItem', VAR('(s)', (ITEM_PATH,)),
                 None, Gio.DBusCallFlags.NONE, 3000, None, registered)

    def vanished(bus, name):
        item.registrar = None
        tray.show()

    item.watch = Gio.bus_watch_name_on_connection(bus, WATCHER, Gio.BusNameWatcherFlags.NONE, appeared, vanished)
    QApplication.instance().aboutToQuit.connect(item.close)
    return item
