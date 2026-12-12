"""Origin / Graphy login checks against a fake Graphy site (no network).

The fake behaves the way the bot's code expects the real site to:
a signed-out request is redirected to /t/public/login, a wrong password
gets the login page back, and the bare domain redirects to www.
"""
import os
import sys
import types
import unittest
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "modules"))

# Stubs for libraries the login code imports but these tests never use.
if "Crypto" not in sys.modules:
    crypto = types.ModuleType("Crypto")
    cipher = types.ModuleType("Crypto.Cipher")
    cipher.AES = types.SimpleNamespace(MODE_CBC=2, MODE_ECB=1, new=lambda *a, **k: None)
    crypto.Cipher = cipher
    sys.modules["Crypto"] = crypto
    sys.modules["Crypto.Cipher"] = cipher

PASSWORD = "right-pass"
CID = "a" * 24
APK = "ab" * 32


class FakeSite:
    def __init__(self):
        self.logged_in = False
        self.posts = []  # (url, ok)


class FakeResp:
    def __init__(self, url, body=""):
        self.url = url
        self.text = body
        self.content = body.encode()
        self.status_code = 200

    def raise_for_status(self):
        pass


class FakeSession:
    site = None

    def __init__(self):
        self.headers = {}
        self.cookies = {"sid": "x"}

    def mount(self, *_a):
        pass

    @staticmethod
    def _www(url):
        p = urllib.parse.urlparse(url)
        if not p.netloc.startswith("www."):
            p = p._replace(scheme="https", netloc="www." + p.netloc)
        return urllib.parse.urlunparse(p)

    def get(self, url, headers=None, timeout=None, **_k):
        url = self._www(url)
        path = urllib.parse.urlparse(url).path
        base = url.split(path, 1)[0]
        login = f"{base}/t/public/login?url={urllib.parse.quote(path)}"
        if path.startswith("/t/public/login"):
            return FakeResp(url, "<form action='/s/authenticate'>")
        if path == "/s/microservice/token":
            return FakeResp(url, '{"token": "t"}' if self.site.logged_in else "{}")
        if not self.site.logged_in:
            return FakeResp(login, "<form action='/s/authenticate'>")
        if path.endswith("/take"):
            return FakeResp(url, f"<script>apkId = '{APK}';</script>")
        return FakeResp(url, "<html>profile</html>")

    def post(self, url, data=None, timeout=None, **_k):
        p = urllib.parse.urlparse(url)
        if not p.netloc.startswith("www."):
            # A redirect turns the POST into a GET: the password never arrives.
            self.site.posts.append((url, False))
            return self.get(url)
        ok = (data or {}).get("password") == PASSWORD
        self.site.posts.append((url, ok))
        if ok:
            self.site.logged_in = True
            return FakeResp(f"{p.scheme}://{p.netloc}/t/u/myprofile", "<html>profile</html>")
        return FakeResp(f"{p.scheme}://{p.netloc}/t/public/login?error=1", "<form action='/s/authenticate'>")


import origin_client  # noqa: E402


class OriginLoginTests(unittest.TestCase):
    def setUp(self):
        self.site = FakeSite()
        FakeSession.site = self.site
        self._saved = (origin_client.requests, origin_client.HTTPAdapter)
        origin_client.requests = types.SimpleNamespace(Session=FakeSession)
        origin_client.HTTPAdapter = lambda **_k: None

    def tearDown(self):
        origin_client.requests, origin_client.HTTPAdapter = self._saved

    def make(self, password=PASSWORD, base="https://www.site.test"):
        return origin_client.OriginClient("me@example.com", password, None, base)

    def test_wrong_password_is_refused(self):
        with self.assertRaises(RuntimeError) as cm:
            self.make(password="wrong")
        self.assertIn("wrong email or password", str(cm.exception))

    def test_right_password_logs_in(self):
        oc = self.make()
        self.assertTrue(self.site.logged_in)
        self.assertEqual(oc.auth_token, "t")

    def test_expired_session_logs_in_again(self):
        oc = self.make()
        self.site.logged_in = False  # the site dropped the session
        oc._last_auth = 0
        key = oc._get_apk_key(CID)
        self.assertEqual(key, bytes.fromhex(APK[32:]))
        self.assertEqual(sum(ok for _u, ok in self.site.posts), 2)

    def test_bare_domain_follows_to_www(self):
        oc = self.make(base="site.test")
        self.assertEqual(oc.base_url, "https://www.site.test")
        self.assertTrue(self.site.logged_in)

    def test_other_site_redirect_is_not_followed(self):
        oc = self.make()
        oc._adopt_site_host("https://sso.other.test/login")
        self.assertEqual(oc.base_url, "https://www.site.test")


if __name__ == "__main__":
    unittest.main()
