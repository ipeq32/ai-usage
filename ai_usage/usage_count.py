"""Anonymous usage count (Settings → "Anonymous usage count"), so that the number of people who use
AI Usage can be known.

While the switch is on, the app sends one small POST a day to the Pofuduk site's Worker
(pofuduk-site: src/worker/index.js): {"app": "ai-usage", "id", "v", "os", "arch"}. id is a random
UUID made on the first send and kept in settings.json (usage_id); nothing else goes with it: no
accounts, no figures, no settings. The Worker keeps one row per install and UTC day and does not
write the IP address to its database. The Backend sends the first ping five minutes after start (a short run sends
nothing) and looks at the day every hour; usage_day keeps the UTC day of the last one that went
through.

Nothing is sent with sample data (demo, smoke), from a checkout (only a packaged build or an
install.sh install counts), under CI (the workflows start packaged builds in their tests) or from
the Microsoft Store build, which Partner Center counts. AI_USAGE_PING_URL points it at a test
server, also from a checkout.
"""

import json
import os
import platform
import sys
import time
import urllib.error
import urllib.request
import uuid

from . import __version__, autostart
from .net import opener

PING = 'https://pofuduk.kshup.com/api/ping'
FIRST = 5 * 60    # seconds after start before the first ping
EVERY = 3600      # seconds between looks at the day
ARCH = {'x86_64': 'x64', 'amd64': 'x64', 'x64': 'x64', 'arm64': 'arm64', 'aarch64': 'arm64',
        'i386': 'ia32', 'i686': 'ia32', 'x86': 'ia32', 'armv7l': 'arm', 'armv6l': 'arm'}


def target():
    return os.environ.get('AI_USAGE_PING_URL') or PING


def allowed(demo=False):
    """Whether this copy may send at all (the switch aside)."""
    if demo:
        return False
    if os.environ.get('AI_USAGE_PING_URL'):
        return True
    if os.environ.get('CI') or autostart.package_family():
        return False
    from .update import script_install
    return autostart.frozen() or script_install() is not None


def today():
    return time.strftime('%Y-%m-%d', time.gmtime())


def new_id():
    return str(uuid.uuid4())


def payload(install_id):
    os_name = 'win32' if sys.platform == 'win32' else 'darwin' if sys.platform == 'darwin' else 'linux'
    return {'app': 'ai-usage', 'id': install_id, 'v': __version__, 'os': os_name,
            'arch': ARCH.get(platform.machine().lower(), 'other')}


def send(install_id, timeout=20):
    """True when the Worker took the ping. Never raises: offline waits for the next hour."""
    body = json.dumps(payload(install_id)).encode()
    request = urllib.request.Request(target(), data=body, method='POST', headers={
        'Content-Type': 'application/json', 'User-Agent': f'ai-usage/{__version__}'})
    try:
        with opener().open(request, timeout=timeout) as response:
            return 200 <= response.status < 300
    except urllib.error.HTTPError as error:   # a refused ping: let go of its connection
        error.close()
        return False
    except Exception:
        return False
