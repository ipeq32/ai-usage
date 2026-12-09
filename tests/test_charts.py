"""Chart columns never grow past the plot, whatever the switch: a lens with no data yet, a router
a thousand times smaller, or another period. A scale that glided while the values had already
changed once drew columns 800 000 times the chart's height for a few frames."""

import os
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path


def items(item):
    for child in item.childItems():
        yield child
        yield from items(child)


class Columns(unittest.TestCase):
    def test_columns_stay_inside_the_plot_while_lenses_and_periods_change(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtCore import QObject, QSize
        from PySide6.QtQuickControls2 import QQuickStyle
        from PySide6.QtWidgets import QApplication
        QQuickStyle.setStyle('Basic')
        app = QApplication.instance() or QApplication([])
        from ai_usage.backend import Backend
        from ai_usage.demo import DemoService
        from ai_usage.gui import quick
        from ai_usage.routers import empty_traffic
        with tempfile.TemporaryDirectory() as tmp:
            backend = Backend(DemoService(Path(tmp)), demo=True)
            backend.timer.stop()
            backend.cfg['routers'] = [{'id': 'r1', 'kind': 'litellm', 'url': 'http://localhost:4000', 'traffic': True}]
            backend.catalog = {'routers': [{'kind': 'litellm', 'name': 'LiteLLM'}], 'keys': [], 'local': [], 'agents': []}
            view = quick(backend, True)
            view.resize(QSize(440, 900))
            view.show()

            def spin(seconds, check=None):
                end = time.monotonic() + seconds
                while time.monotonic() < end:
                    app.processEvents()
                    if check:
                        check()
                    time.sleep(0.01)
            backend.refresh()
            deadline = time.monotonic() + 10
            while (backend.status['busy'] or backend.tokens is None or not backend.omni.get('traffic')) \
                    and time.monotonic() < deadline:
                spin(0.05)
            small = empty_traffic('http://localhost:4000')
            small['daily'] = [{'day': (date.today() - timedelta(days=i)).isoformat(), 'tokens': 20_000, 'cost': 0.1}
                              for i in range(30)]
            backend.router_traffic = {'r1': small}
            backend.publish()
            backend.showTab.emit('tokens')
            spin(0.5)
            tokens = view.rootObject().findChild(QObject, 'tokensView')
            tallest = [0.0]

            def measure():
                for chart in items(view.rootObject()):
                    if chart.property('axisMax') is None or not chart.isVisible():
                        continue
                    plot = max(chart.property('plotHeight'), 1)
                    for column in (c for c in chart.childItems() if c.property('glide') is not None):
                        drawn = sum(part.height() for part in items(column)
                                    if part.property('target') is not None and part.isVisible())
                        tallest[0] = max(tallest[0], drawn / plot)
            for change in (lambda: tokens.setProperty('lens', 'omni'), lambda: tokens.setProperty('lens', 'local'),
                           lambda: tokens.setProperty('lens', 'r1'), lambda: tokens.setProperty('lens', 'omni'),
                           lambda: (tokens.setProperty('lens', 'local'), backend.setTokenFilter('365d', 'all', 'all')),
                           lambda: backend.setTokenFilter('today', 'all', 'all')):
                change()
                spin(0.7, measure)
            self.assertGreater(tallest[0], 0.2)        # the charts were really drawn
            self.assertLessEqual(tallest[0], 1.0)


if __name__ == '__main__':
    unittest.main()
