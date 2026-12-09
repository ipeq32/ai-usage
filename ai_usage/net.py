"""Shared HTTPS plumbing: one TLS context for every request.

urllib otherwise builds a fresh context, and parses the system certificate bundle again, for
every connection: a few milliseconds of CPU and a few MB of short-lived memory each time.
"""

import ssl
import threading
import urllib.error
import urllib.request

_lock = threading.Lock()
_context = None


def tls():
    global _context
    with _lock:
        if _context is None:
            _context = ssl.create_default_context()
        return _context


class NoRedirect(urllib.request.HTTPRedirectHandler):
    # urllib would forward the Authorization header to any redirect target.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, 'redirect refused', headers, fp)


def opener(redirects=False):
    """An opener on the shared TLS context; redirects are refused unless asked for (requests
    that carry a token must never follow one)."""
    handlers = [urllib.request.HTTPSHandler(context=tls())]
    if not redirects:
        handlers.insert(0, NoRedirect())
    return urllib.request.build_opener(*handlers)
