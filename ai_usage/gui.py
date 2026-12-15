"""Tray icon, panel and window around the QML interface (the full app outside Plasma)."""

import os
import ssl
import sys
import time
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QMetaObject, QObject, QPointF, QRect, QRectF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (QColor, QCursor, QFont, QFontDatabase, QGuiApplication, QIcon,
                           QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import QApplication, QFrame, QMainWindow, QMenu, QSystemTrayIcon, QVBoxLayout

from . import autostart, bus
from .backend import Backend, desktop_notify
from .daemon import give_back_memory, instance_name, run_service, single_instance
from .service import Service
from .storage import read_json

QML = Path(__file__).with_name('qml') / 'Main.qml'
PANEL = QSize(440, 660)
IDLE_FREE = 60_000      # ms a hidden panel or closed window keeps its scene before it is freed
GOOD, WARN, BAD = '#3fbf7f', '#f2a900', '#ef5350'


# Tray icon -----------------------------------------------------------------------------


@lru_cache(maxsize=64)
def ring_icon(value, dark=True, mask=False):
    """Remaining percent as a number inside a ring; '–' when nothing current is known.
    dark: the bar the icon sits on is dark. mask: a single-colour template that the system tints
    to suit its bar (the macOS menu bar); only the alpha counts, so the arc has no colour then."""
    ink = QColor('#000000') if mask else QColor('#f4f4f6' if dark else '#101113')
    track = QColor(0, 0, 0, 70) if mask else QColor(255, 255, 255, 70) if dark else QColor(0, 0, 0, 60)
    icon = QIcon()
    for size in (16, 20, 22, 24, 32, 48, 64, 128):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = max(1.6, size * 0.09)
        inset = width / 2 + 0.5
        circle = QRectF(inset, inset, size - 2 * inset, size - 2 * inset)
        painter.setPen(QPen(track, width))
        painter.drawEllipse(circle)
        text = '–' if value is None else str(value)
        if value is not None:
            tone = ink if mask else QColor(GOOD if value > 30 else WARN if value > 10 else BAD)
            painter.setPen(QPen(tone, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            if value > 0:
                painter.drawArc(circle, 90 * 16, -round(max(value, 2) * 3.6 * 16))
        font = QFont()
        font.setWeight(QFont.Weight.Bold)
        font.setPixelSize(64)
        path = QPainterPath()
        path.addText(QPointF(0, 0), font, text)
        bounds = path.boundingRect()
        scale = min(size * (0.62 if len(text) < 3 else 0.7) / max(bounds.width(), 1), size * 0.46 / max(bounds.height(), 1))
        painter.translate(size / 2, size / 2)
        painter.scale(scale, scale)
        painter.translate(-bounds.center())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        painter.drawPath(path)
        painter.end()
        icon.addPixmap(pixmap)
    icon.setIsMask(mask)    # after the pixmaps: on an empty icon it doesn't stay
    return icon


def popup_rect(anchor, area, size):
    """Place the panel beside the tray anchor, inside the screen's available area."""
    size = size.boundedTo(area.size())
    left = anchor.center().x() - size.width() // 2
    above = anchor.top() - 6 - area.top()
    below = area.bottom() - anchor.bottom() - 6
    if above >= size.height() or (above >= below and above > 0):
        size.setHeight(min(size.height(), above))
        top = anchor.top() - 6 - size.height()
    else:
        size.setHeight(min(size.height(), max(1, below)))
        top = anchor.bottom() + 7
    return QRect(max(area.left(), min(left, area.right() + 1 - size.width())),
                 max(area.top(), min(top, area.bottom() + 1 - size.height())), size.width(), size.height())


def intro(view):
    """Play the entrance motion (meters fill, numbers count up) when a view is shown."""
    if view.rootObject() is not None:
        QMetaObject.invokeMethod(view.rootObject(), 'intro')


def quick(backend, compact):
    # Qt Quick loads only when a panel or window is first shown: a background service that
    # only feeds the Plasma widget never needs it
    from PySide6.QtQuickWidgets import QQuickWidget
    view = QQuickWidget()
    view.setResizeMode(QQuickWidget.ResizeMode.SizeRootObjectToView)
    view.setClearColor(QColor('#07080a'))
    view.engine().rootContext().setContextProperty('backend', backend)
    view.setSource(QUrl.fromLocalFile(str(QML)))
    for error in view.errors():
        print(error.toString(), file=sys.stderr)
    if view.rootObject() is not None:
        view.rootObject().setProperty('compact', compact)
    return view


class Panel(QFrame):
    """Frameless panel next to the tray icon; closes on outside click or Esc."""

    def __init__(self, backend):
        super().__init__(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName('panel')
        self.setStyleSheet('#panel { border: 1px solid #242728; }')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        self.view = quick(backend, True)
        layout.addWidget(self.view)
        self.anchor = QRect()
        self.hidden_at = 0.0
        self.on_hide = None

    def hideEvent(self, event):
        self.hidden_at = time.monotonic()
        super().hideEvent(event)
        if self.on_hide:
            self.on_hide()

    def mousePressEvent(self, event):
        # a click outside closes the panel; it must not be replayed to the tray icon (which would reopen it)
        if not self.rect().contains(event.position().toPoint()):
            self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)
            self.hide()
            event.accept()
        else:
            super().mousePressEvent(event)

    def open_at(self, anchor):
        if not anchor.isValid():
            anchor = QRect(QCursor.pos(), QSize(1, 1))
        screen = QGuiApplication.screenAt(anchor.center()) or QGuiApplication.primaryScreen()
        self.anchor = QRect(anchor)
        self.setGeometry(popup_rect(anchor, screen.availableGeometry(), QSize(PANEL)))
        self.show()
        self.raise_()
        self.activateWindow()
        self.view.setFocus()
        intro(self.view)


class Window(QMainWindow):
    def __init__(self, backend):
        super().__init__()
        self.setWindowTitle('AI Usage')
        self.setWindowIcon(QIcon(str(Path(__file__).with_name('icon.svg'))))
        self.resize(980, 780)
        self.setMinimumSize(460, 520)
        self.view = quick(backend, False)
        self.setCentralWidget(self.view)
        self.on_hide = None

    def hideEvent(self, event):
        super().hideEvent(event)
        if self.on_hide:
            self.on_hide()


# Backend -------------------------------------------------------------------------------


# Application ---------------------------------------------------------------------------


def system_dark(app):
    hints = app.styleHints()
    scheme = hints.colorScheme() if hasattr(hints, 'colorScheme') else Qt.ColorScheme.Unknown
    if scheme == Qt.ColorScheme.Dark:
        return True
    if scheme == Qt.ColorScheme.Light:
        return False
    return app.palette().window().color().lightness() < 128


# The macOS menu bar takes a template icon and tints it itself: black on a light bar, white on a
# dark one. The system's light or dark mode can't tell which: since macOS 26 the bar is clear and
# follows the wallpaper.
MENU_BAR_TEMPLATE = sys.platform == 'darwin'
TASKBAR_KEY = r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'


def tray_dark(app):
    """Whether the bar the tray icon sits on is dark. Windows gives the taskbar a light or dark
    mode of its own (SystemUsesLightTheme), apart from the apps' mode that Qt reports: Windows 10
    comes with a dark taskbar and light apps. Elsewhere the apps' mode is the best guess."""
    if sys.platform == 'win32':
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, TASKBAR_KEY) as key:
                return winreg.QueryValueEx(key, 'SystemUsesLightTheme')[0] == 0
        except (OSError, ImportError):
            pass
    return system_dark(app)


class App(QObject):
    """mode: 'window' (opened from the menu), 'tray' (login item) or 'service' (started by the
    Plasma widget over D-Bus). With the widget installed on Plasma there is no tray icon of our
    own: the widget is the icon and its popup is the panel."""

    def __init__(self, app, service, demo=False, mode='window'):
        super().__init__()
        self.app = app
        self.backend = Backend(service, demo)
        self.backend.font = 'Inter' if 'Inter' in QFontDatabase.families() else ''
        self.backend.plasmoid = not demo and autostart.plasmoid_active()
        self.panel = None
        self.window = None
        self.host = None   # StatusNotifierItem with click position (Linux), attached below
        self.tray = None
        self.menu = QMenu()
        # a panel or window hidden for a minute gives its Qt Quick scene back; it is rebuilt
        # (in well under a second) the next time it opens
        self.reaper = QTimer(self)
        self.reaper.setSingleShot(True)
        self.reaper.setInterval(IDLE_FREE)
        self.reaper.timeout.connect(self.free_hidden)
        self.backend.on_notify = None if demo else self.notify   # sample data must not raise real alerts
        self.backend.on_open_window = self.open_window
        self.backend.on_close_panel = self.hide_panel
        self.backend.on_reopen_panel = self.reopen_panel
        self.bus = None if demo else bus.register(self.backend)
        if mode != 'service' and not self.backend.plasmoid:
            self.tray = QSystemTrayIcon(ring_icon(None, tray_dark(app), MENU_BAR_TEMPLATE))
            self.tray.setToolTip('AI Usage')
            self.build_menu()
            self.tray.setContextMenu(self.menu)
            self.tray.activated.connect(self.tray_clicked)
            self.backend.on_icon = self.set_icon
        self.apply_theme()
        hints = app.styleHints()
        if hasattr(hints, 'colorSchemeChanged'):
            hints.colorSchemeChanged.connect(lambda *_: self.apply_theme())
        self.backend.stateJsonChanged.connect(self.sync_theme)
        if self.tray is not None:
            if sys.platform.startswith('linux') and (app.platformName().startswith('wayland') or os.environ.get('WAYLAND_DISPLAY')):
                try:
                    from .host_tray import attach
                except ImportError:
                    attach = None
                if attach:
                    self.host = attach(self.tray, self.menu, self.toggle_panel)
            if self.host is None:
                self.tray.show()
        self.has_tray = self.tray is not None and QSystemTrayIcon.isSystemTrayAvailable()
        if mode == 'window' or (mode == 'tray' and not self.has_tray and not self.backend.plasmoid):
            self.open_window('limits')
        QTimer.singleShot(0, self.backend.refresh)

    def build_menu(self):
        if self.tray is None:
            return
        t = self.backend.t
        self.menu.clear()
        self.menu.addAction(t('tray.open'), lambda: self.toggle_panel(QRect()))
        self.menu.addAction(t('tray.window'), lambda: self.open_window('limits'))
        self.menu.addAction(t('tray.refresh'), self.backend.refresh)
        self.menu.addSeparator()
        self.menu.addAction(t('tray.quit'), self.app.quit)

    def apply_theme(self):
        mode = self.backend.cfg.get('theme', 'system')
        dark = system_dark(self.app) if mode == 'system' else mode == 'dark'
        if dark != self.backend.dark:
            self.backend.dark = dark
            self.backend.publish()
        self.set_icon(*getattr(self, '_icon', (None, 'AI Usage')))

    def sync_theme(self):
        mode = self.backend.cfg.get('theme', 'system')
        dark = system_dark(self.app) if mode == 'system' else mode == 'dark'
        if dark != self.backend.dark:
            QTimer.singleShot(0, self.apply_theme)
        if getattr(self, '_lang', None) != self.backend.lang():
            self._lang = self.backend.lang()
            self.build_menu()

    def set_icon(self, value, tooltip):
        self._icon = (value, tooltip)
        if self.tray is None:
            return
        icon = ring_icon(value, tray_dark(self.app), MENU_BAR_TEMPLATE)
        self.tray.setIcon(icon)
        self.tray.setToolTip(f'AI Usage\n{tooltip}')
        if self.host is not None:
            self.host.update(icon, tooltip)

    def notify(self, title, message, critical):
        if desktop_notify(title, message, critical) or self.tray is None:
            return
        icon = QSystemTrayIcon.MessageIcon.Critical if critical else QSystemTrayIcon.MessageIcon.Warning
        self.tray.showMessage(title, message, icon, 10000)

    def tray_clicked(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle_panel(self.tray.geometry())

    def toggle_panel(self, anchor):
        if self.panel is not None and (self.panel.isVisible() or time.monotonic() - self.panel.hidden_at < 0.3):
            self.panel.hide()   # the same click that closed it as a popup
            return
        if self.panel is None:
            self.panel = Panel(self.backend)
            self.panel.on_hide = self.reaper.start
        self.panel.open_at(anchor if anchor.isValid() or self.tray is None else self.tray.geometry())

    def hide_panel(self):
        if self.panel is not None and self.panel.isVisible():
            self.panel.hide()
            self._reopen = True
        else:
            self._reopen = False

    def reopen_panel(self):
        if getattr(self, '_reopen', False) and self.panel is not None:
            self.panel.open_at(self.panel.anchor)
        self._reopen = False

    def open_window(self, tab='limits'):
        if self.panel is not None:
            self.panel.hide()
        if self.window is None:
            self.window = Window(self.backend)
            self.window.on_hide = self.reaper.start
        if tab:
            self.backend.showTab.emit(tab)
        appearing = not self.window.isVisible()
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()
        if appearing:
            intro(self.window.view)

    def free_hidden(self):
        if getattr(self, '_reopen', False):
            self.reaper.start()        # a folder picker opened from the panel is still up
            return
        freed = False
        for name in ('panel', 'window'):
            view = getattr(self, name)
            if view is not None and not view.isVisible():
                view.on_hide = None
                view.deleteLater()
                setattr(self, name, None)
                freed = True
        if freed:
            QTimer.singleShot(1000, give_back_memory)


def smoke_report(app, main, messages, shot=None):
    """What --smoke checks in a built package: the window's QML loaded and drew, nothing in the
    QML complained, the pluggable sources were all packaged, menus would start this program, and
    HTTPS verifies on this machine (a real handshake with the update host and Claude's).
    shot: where to save what the window drew (PNG), to look at by eye."""
    from . import __version__, logs, net, quota, routers
    view = main.window.view if main.window is not None else None
    image = view.grab().toImage() if view is not None else None
    colours = set()
    if image is not None and not image.isNull() and shot:
        image.save(str(shot))
    if image is not None and not image.isNull():
        step_x, step_y = max(1, image.width() // 32), max(1, image.height() // 32)
        for y in range(0, image.height(), step_y):
            for x in range(0, image.width(), step_x):
                colours.add(image.pixel(x, y))
    qml = [m for m in messages if '.qml' in m or 'qrc:' in m or 'QML' in m]
    counts = {'logs': len(logs.sources()), 'quota': len(quota.providers()), 'routers': len(routers.routers())}
    launch = autostart.launch_command(tray=True)
    checks = {
        'window': view is not None and view.rootObject() is not None and not view.errors(),
        'drawn': len(colours) >= 8,
        'qml_clean': not qml,
        'sources': all(counts.values()),
        'launch': launch[-1] == '--tray' and (not autostart.frozen() or launch[0] == autostart.app_executable()),
    }
    # a second try for a network hiccup; a certificate that does not verify fails both
    handshakes = {host: (net.handshake(host) and net.handshake(host)) or 'ok'
                  for host in ('github.com', 'api.anthropic.com')}
    checks['tls'] = all(result == 'ok' for result in handshakes.values())
    tls = {'certificates': net.trust_source(), 'built_in': ssl.get_default_verify_paths().openssl_cafile,
           'handshakes': handshakes}
    graphics = view.quickWindow().rendererInterface().graphicsApi().name if view is not None else None
    try:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss     # bytes on macOS, KiB on Linux
        peak_mb = round(peak / (1 << 20 if sys.platform == 'darwin' else 1 << 10))
    except ImportError:                                                 # Windows
        peak_mb = None
    return {'smoke': 'ok' if all(checks.values()) else 'fail', 'version': __version__,
            'platform': sys.platform, 'qt_platform': app.platformName(), 'frozen': autostart.frozen(),
            'checks': checks, 'counts': counts, 'colours': len(colours), 'launch': launch,
            'graphics': graphics, 'peak_mb': peak_mb, 'tls': tls,
            'tray_mask': main.tray.icon().isMask() if main.tray is not None else None,
            'package': autostart.package_family(), 'store_update': main.backend.update_state.get('kind') == 'store',
            'qml_messages': qml[:20]}


def run(root, demo=False, mode='window', smoke=None):
    if mode == 'service':
        return run_service(root, demo)
    messages = []
    if smoke:
        from PySide6.QtCore import qInstallMessageHandler
        qInstallMessageHandler(lambda kind, context, text: messages.append(
            f'{text} ({context.file}:{context.line})' if context.file else text))
    # software drawing: a few small views do not need the GPU, and a GL context (Mesa, drivers)
    # costs far more memory than the pixels it saves. QT_QUICK_BACKEND=opengl brings it back.
    # macOS keeps Qt's own choice, Metal: on a Retina Mac, software drawing left thin stripes of
    # earlier frames on the window now and then. QT_QUICK_BACKEND=software brings that back.
    if sys.platform != 'darwin':
        os.environ.setdefault('QT_QUICK_BACKEND', 'software')
    from PySide6.QtQuickControls2 import QQuickStyle
    QQuickStyle.setStyle('Basic')  # desktop styles (Plasma, Fusion) must not restyle the controls
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName('AI Usage')
    app.setDesktopFileName(autostart.APP_ID)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(QIcon(str(Path(__file__).with_name('icon.svg'))))
    server = None
    if not demo:
        server = single_instance(instance_name(root),
                                 wake=mode == 'window')
        if server is None:
            return 0
    if demo:
        from .demo import DemoService
        service = DemoService(root)
    else:
        service = Service(root)
        service.auto_aliases = read_json(Path(root) / 'aliases-auto.json', {})
    main = App(app, service, demo, mode)
    if server is not None:
        def incoming():
            connection = server.nextPendingConnection()
            if connection is not None:
                connection.readyRead.connect(lambda: main.open_window(
                    bytes(connection.readAll()).decode(errors='replace').partition(':')[2]))
        server.newConnection.connect(incoming)
    if smoke:
        import json

        def finish():
            report = smoke_report(app, main, messages, Path(smoke).with_suffix('.png'))
            Path(smoke).write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding='utf-8')
            app.exit(0 if report['smoke'] == 'ok' else 1)
        # long enough for the entrance motion and the first (sample) refresh to land
        QTimer.singleShot(int(os.environ.get('AI_USAGE_SMOKE_MS', '4000')), finish)
    return app.exec()
