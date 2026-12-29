"""The Suite's first HTTPS call on a fresh Windows: a missing root certificate is fetched, up to twice
(Sandbox tests, 2026-12-10 and 2026-12-29). Fakes only: no network, no PowerShell."""
import ssl
import unittest
import urllib.error
from unittest import mock

from suite import world as W


def cert_error():
    return urllib.error.URLError(ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] unable to get local issuer certificate"))


class Reply:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n):
        return b'{"ok": true}'


class FakeWorld(W.RealWorld):
    def __init__(self, plat="windows"):
        self.plat, self.ran, self.slept = plat, [], []

    def sleep(self, seconds):
        self.slept.append(seconds)

    def platform(self):
        return self.plat

    def run(self, argv, cwd=None, input=None, timeout=None):
        self.ran.append(argv)
        return W.Ran(0, "")


class CertRetryTests(unittest.TestCase):
    URL = "https://suite-invite.example.workers.dev/v1/activate"

    def call(self, world, effects):
        with mock.patch.object(W.urllib.request, "urlopen", side_effect=effects) as opened:
            try:
                return world.http("POST", self.URL, b"{}"), opened.call_count
            except W.NetworkError as err:
                return err, opened.call_count

    def test_fetches_root_then_retries(self):
        w = FakeWorld()
        reply, calls = self.call(w, [cert_error(), Reply()])
        self.assertEqual(reply.status, 200)
        self.assertEqual(calls, 2)
        self.assertEqual(len(w.ran), 1)
        cmd = w.ran[0][-1]
        self.assertIn("'https://suite-invite.example.workers.dev/'", cmd)
        self.assertNotIn("/v1/activate", cmd)

    def test_a_second_fetch_when_the_first_did_not_bring_it(self):
        w = FakeWorld()
        reply, calls = self.call(w, [cert_error(), cert_error(), Reply()])
        self.assertEqual((reply.status, calls, len(w.ran), w.slept), (200, 3, 2, [0, 3]))

    def test_third_failure_is_reported_not_looped(self):
        w = FakeWorld()
        err, calls = self.call(w, [cert_error()] * 3 + [Reply()])
        self.assertIsInstance(err, W.NetworkError)
        self.assertTrue(err.cert_failed)
        self.assertEqual(calls, 3)

    def test_the_retry_reads_the_certificates_again(self):
        # urlopen without a context keeps its first list for good, so the root Windows just fetched was never seen
        w = FakeWorld()
        with mock.patch.object(W.urllib.request, "urlopen", side_effect=[cert_error(), Reply()]) as opened:
            w.http("POST", self.URL, b"{}")
        first, second = (c.kwargs["context"] for c in opened.call_args_list)
        self.assertIsNot(first, second)
        for context in (first, second):
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(context.check_hostname)

    def test_not_on_mac_or_linux(self):
        for plat in ("mac", "linux"):
            w = FakeWorld(plat=plat)
            err, calls = self.call(w, [cert_error(), Reply()])
            self.assertIsInstance(err, W.NetworkError)
            self.assertEqual((calls, w.ran), (1, []))

    def test_other_network_errors_untouched(self):
        w = FakeWorld()
        err, calls = self.call(w, [urllib.error.URLError(TimeoutError("timed out")), Reply()])
        self.assertIsInstance(err, W.NetworkError)
        self.assertFalse(err.cert_failed)
        self.assertEqual((calls, w.ran), (1, []))

    def test_origin_only_plain_https(self):
        self.assertEqual(W.https_origin("https://a.b.dev/x?y=1"), "https://a.b.dev/")
        self.assertEqual(W.https_origin("https://a.b.dev:8443/x"), "https://a.b.dev:8443/")
        for bad in ("http://a.b.dev/", "file:///c", "https://a'b.dev/", "https://", "nonsense"):
            self.assertIsNone(W.https_origin(bad), bad)


if __name__ == "__main__":
    unittest.main()
