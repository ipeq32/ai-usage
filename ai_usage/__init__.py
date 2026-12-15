"""AI Usage: subscription limits and token usage for Claude Code, Codex and OmniRoute."""

__version__ = '1.4.10'

import os as _os

# Qt settings as the session had them before the app picked its own (XWayland, software drawing):
# the Claude Code setup terminal gets these back
START_ENV = {key: _os.environ.get(key) for key in ('QT_QPA_PLATFORM', 'QT_QUICK_BACKEND')}
