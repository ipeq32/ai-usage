"""Trusted certificates for HTTPS: when the bundle Python's OpenSSL was built to find is missing
(a packaged build on another machine), the system's own bundle is loaded."""

import os
import ssl
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_usage import net


class FakeContext:
    def __init__(self, broken=()):
        self.loaded, self.broken = [], set(broken)

    def load_verify_locations(self, cafile=None):
        if cafile in self.broken:
            raise ssl.SSLError('[X509: NO_CERTIFICATE_OR_CRL_FOUND] no certificate or crl found')
        self.loaded.append(cafile)


@unittest.skipIf(sys.platform == 'win32', 'Windows reads the system certificate store')
class SystemBundleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.broken = self.dir / 'broken.pem'
        self.good = self.dir / 'good.pem'
        self.later = self.dir / 'later.pem'
        for path in (self.broken, self.good, self.later):
            path.write_text('-----BEGIN CERTIFICATE-----\n')
        # the place OpenSSL was built to look in, as on a computer that lacks it
        self.env = patch.dict(os.environ, {'SSL_CERT_FILE': str(self.dir / 'built-in.pem'),
                                           'SSL_CERT_DIR': str(self.dir / 'built-in')})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def bundles(self):
        return (str(self.dir / 'missing.pem'), str(self.broken), str(self.good), str(self.later))

    def test_missing_built_in_bundle_loads_the_first_system_bundle_that_reads(self):
        context = FakeContext(broken={str(self.broken)})
        self.assertEqual(net.add_system_bundle(context, self.bundles()), str(self.good))
        self.assertEqual(context.loaded, [str(self.good)])

    def test_built_in_bundle_present_loads_nothing_more(self):
        (self.dir / 'built-in.pem').write_text('-----BEGIN CERTIFICATE-----\n')
        context = FakeContext()
        self.assertIsNone(net.add_system_bundle(context, self.bundles()))
        self.assertEqual(context.loaded, [])

    def test_no_system_bundle_leaves_the_context_as_it_was(self):
        context = FakeContext(broken={str(self.broken)})
        self.assertIsNone(net.add_system_bundle(context, (str(self.dir / 'missing.pem'), str(self.broken))))
        self.assertEqual(context.loaded, [])

    def test_windows_uses_its_certificate_store(self):
        context = FakeContext()
        with patch.object(net.sys, 'platform', 'win32'):
            self.assertIsNone(net.add_system_bundle(context, self.bundles()))
        self.assertEqual(context.loaded, [])


if __name__ == '__main__':
    unittest.main()
