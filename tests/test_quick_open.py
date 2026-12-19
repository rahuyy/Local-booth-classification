"""Loopback-only tests. No registry, browser, catalog, or handler is opened."""
from http.client import HTTPConnection
from pathlib import PureWindowsPath
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import quick_open as quick


class QuickOpenTest(unittest.TestCase):
    def setUp(self):
        self.spec = {"scheme": "boothcloset-" + "a" * 16, "ticket": "b" * 32, "inside": True}
        self.cfg = {"root": r"C:\SyntheticCloset", "app": "catalog.html", "openFiles": self.spec}
        self.binding = self.create_patch(quick, "binding", return_value=self.cfg)
        self.launch = self.create_patch(quick.subprocess, "Popen")
        self.server = quick.Session(self.cfg)
        self.addCleanup(self.server.server_close)
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.shutdown)
        self.origin = "http://" + self.server.host
        self.headers = {"Host": self.server.host, "Origin": self.origin,
                        "X-Closet": "open", "Content-Type": "text/plain;charset=UTF-8"}
        self.selection = "demo_1/0/2"
        self.body = self.server.nonce + "/" + self.selection

    def create_patch(self, obj, name, **kwargs):
        p = patch.object(obj, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def request(self, method="POST", target="/select", body=None, headers=None):
        if headers is None:
            headers = self.headers if method == "POST" else {}
        if body is None and method == "POST":
            body = self.body
        client = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            client.request(method, target, body=body, headers=headers)
            response = client.getresponse()
            payload = response.read()
            wire = str(response.getheaders()).encode() + payload
            for secret in (self.cfg["root"], self.cfg["app"], self.spec["scheme"],
                           self.spec["ticket"], self.server.nonce):
                self.assertNotIn(secret.encode(), wire)
            return response.status, payload
        finally:
            client.close()

    def test_authorized_post_launches_one_validated_selection(self):
        self.assertEqual(self.request(), (204, b""))
        self.binding.assert_called_once_with()
        self.launch.assert_called_once()
        command, = self.launch.call_args.args
        self.assertEqual(command[-2], str(quick.HOME / "open_file.py"))
        link = self.spec["scheme"] + "://open/" + self.spec["ticket"] + "/" + self.selection
        self.assertEqual(command[-1], link)
        self.assertNotIn(self.server.nonce, link)

    def test_get_never_launches_or_discloses_binding(self):
        status, page = self.request("GET", "/open")
        self.assertEqual(status, 200)
        self.assertIn(b"location.hash", page)
        for target in ("/", "/select", "/open?selection=" + self.body, "/catalog.html"):
            with self.subTest(target=target):
                self.assertEqual(self.request("GET", target), (404, b""))
        self.assertEqual(self.request("GET", "/open", headers={"Host": "example.invalid"})[0], 404)
        self.binding.assert_not_called()
        self.launch.assert_not_called()

    def test_catalog_url_has_only_temporary_session_in_fragment(self):
        catalog = PureWindowsPath(self.cfg["root"]) / self.cfg["app"]
        url = self.server.catalog_url(catalog)
        self.assertEqual(urlsplit(url).scheme, "file")
        self.assertEqual(url.split("#", 1)[0], catalog.as_uri())
        self.assertEqual(urlsplit(url).fragment, f"closet={self.server.server_port}.{self.server.nonce}")
        self.assertNotIn(self.spec["ticket"], url)
        self.assertNotIn(self.spec["scheme"], url)

    def test_rejects_bad_host_origin_and_headers(self):
        for key, value in (("Host", "example.invalid"), ("Origin", "null"),
                           ("Origin", "https://" + self.server.host), ("Origin", None),
                           ("X-Closet", None), ("X-Closet", "other"),
                           ("Content-Type", "application/json"), ("Transfer-Encoding", "chunked")):
            with self.subTest(header=key, value=value):
                headers = self.headers.copy()
                if value is None:
                    del headers[key]
                else:
                    headers[key] = value
                self.assertEqual(self.request(headers=headers), (403, b""))
        self.assertEqual(self.request(target="/select?extra=1"), (403, b""))
        self.binding.assert_not_called()
        self.launch.assert_not_called()

    def test_rejects_bad_nonce_and_untrusted_selections(self):
        for body in ("", "wrong/" + self.selection, self.server.nonce, b"\xff",
                     self.server.nonce + "/../0/file", self.body + "?path=other",
                     self.server.nonce + "/demo/0/C:/file.zip", self.server.nonce + "/demo/0/-1",
                     self.server.nonce + "/https://example.invalid", self.body + "x" * 171):
            with self.subTest(body=body):
                self.assertEqual(self.request(body=body), (403, b""))
        self.binding.assert_not_called()
        self.launch.assert_not_called()

    def test_disabled_members_still_allow_outer_file(self):
        self.spec["inside"] = False
        self.assertEqual(self.request(), (403, b""))
        self.launch.assert_not_called()
        self.assertEqual(self.request(body=self.server.nonce + "/demo/0/file"), (204, b""))
        self.launch.assert_called_once()

    def test_changed_binding_rejects_previously_valid_session(self):
        self.binding.return_value = dict(self.cfg, app="replacement.html")
        self.assertEqual(self.request(), (403, b""))
        self.binding.assert_called_once_with()
        self.launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
