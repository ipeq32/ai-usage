"""Shared HTTPS plumbing: one TLS context for every request.

urllib otherwise builds a fresh context, and parses the system certificate bundle again, for
every connection: a few milliseconds of CPU and a few MB of short-lived memory each time.

Trusted certificates: Python reads the bundle its OpenSSL was built to find. A packaged build
(PyInstaller) carries the OpenSSL of the machine that built it, so that place is often missing on
the user's computer: on macOS it lies in the build machine's Python folder; a Linux build made on
Ubuntu looks in /usr/lib/ssl, which Arch and Fedora don't have. With no certificates every HTTPS
request fails with CERTIFICATE_VERIFY_FAILED. When that bundle is missing, the system's own bundle
is loaded instead. Windows needs none of this: there Python reads the system's certificate store.
"""

import os
import socket
import ssl
import sys
import threading
import urllib.error
import urllib.request

# The system's own bundles, in the order Go's crypto/x509 looks for them
if sys.platform == 'darwin':
    SYSTEM_BUNDLES = ('/etc/ssl/cert.pem',)
else:
    SYSTEM_BUNDLES = (
        '/etc/ssl/certs/ca-certificates.crt',                 # Debian, Ubuntu, Arch, Gentoo
        '/etc/pki/tls/certs/ca-bundle.crt',                   # Fedora, RHEL
        '/etc/ssl/ca-bundle.pem',                             # openSUSE
        '/etc/pki/tls/cacert.pem',                            # OpenELEC
        '/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem',  # CentOS, RHEL 7
        '/etc/ssl/cert.pem',                                  # Alpine
    )

_lock = threading.Lock()
_context = None
_system_bundle = None


def add_system_bundle(context, bundles=SYSTEM_BUNDLES):
    """Loads the first of `bundles` that reads, when the bundle Python's OpenSSL was built to find
    is missing. Returns its path; None when the built-in one is there (or on Windows), or when
    no bundle could be read."""
    if sys.platform == 'win32' or ssl.get_default_verify_paths().cafile:
        return None
    for path in bundles:
        if not os.path.isfile(path):
            continue
        try:
            context.load_verify_locations(cafile=path)
        except (OSError, ValueError):     # ssl.SSLError is an OSError: an unreadable file
            continue
        return path
    return None


def tls():
    global _context, _system_bundle
    with _lock:
        if _context is None:
            context = ssl.create_default_context()
            _system_bundle = add_system_bundle(context)
            _context = context
        return _context


def trust_source():
    """Where the trusted certificates came from: the system bundle loaded by tls(), or 'built-in'."""
    tls()
    return _system_bundle or 'built-in'


def handshake(host, port=443, timeout=10):
    """One TLS handshake with the shared context, nothing sent; None when the server's
    certificate verified, otherwise the error. For --smoke."""
    try:
        with (socket.create_connection((host, port), timeout=timeout) as sock,
              tls().wrap_socket(sock, server_hostname=host)):
            return None
    except OSError as error:
        return str(error)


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
