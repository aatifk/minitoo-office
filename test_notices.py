"""Notice boundary and pure scene tests; no Bluetooth, SSH, or display writes."""
import contextlib
import http.client
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import desk


class AccessTests(unittest.TestCase):
    def config(self, value):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "access.json"
            if value is not None:
                path.write_text(json.dumps(value))
            return desk.notice_access(path)

    def test_missing_config_is_loopback_only(self):
        self.assertEqual(self.config(None), (("127.0.0.1",), frozenset()))

    def test_exact_addresses_only(self):
        self.assertEqual(self.config({"bind": ["127.0.0.1"], "trusted": ["100.70.1.2"]}),
                         (("127.0.0.1",), frozenset({"100.70.1.2"})))
        for value in ("0.0.0.0", "100.64.0.0/10", "10.0.0.0/8", "::1", "localhost", 123, "224.0.0.1"):
            for key in ("bind", "trusted"):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    self.config({key: [value]})
        for config in ([], {"bind": []}, {"trusted": "100.70.1.2"}, {"typo": []}):
            with self.subTest(config=config), self.assertRaises(ValueError):
                self.config(config)

    def test_no_implicit_private_or_cgnat_trust(self):
        for ip in ("100.64.0.1", "100.127.255.254", "10.0.0.5", "172.17.0.2", "203.0.113.4"):
            with self.subTest(ip=ip):
                self.assertFalse(desk.notice_authorized(ip, "", set(), ""))
                self.assertFalse(desk.notice_authorized(ip, "Bearer wrong", set(), "test-only"))
                self.assertFalse(desk.notice_authorized(ip, "Bearer ", set(), ""))
                self.assertTrue(desk.notice_authorized(ip, "Bearer test-only", set(), "test-only"))
        self.assertTrue(desk.notice_authorized("127.0.0.1", "", set(), ""))
        self.assertTrue(desk.notice_authorized("100.70.1.2", "", {"100.70.1.2"}, ""))
        self.assertFalse(desk.notice_authorized("100.70.1.3", "", {"100.70.1.2"}, ""))

    def test_partial_bind_failure_closes_prior_listeners(self):
        first = mock.Mock()
        with mock.patch.object(desk, "ThreadingHTTPServer", side_effect=[first, OSError("unavailable")]):
            with self.assertRaises(OSError):
                desk.serve_notices(desk.Notices(), (("127.0.0.1", "127.0.0.2"), set()), port=0)
        first.server_close.assert_called_once_with()


class HTTPTests(unittest.TestCase):
    @contextlib.contextmanager
    def server(self, token="", source=None, trusted=()):
        # A fixed peer fixture tests real HTTP parsing without changing host interfaces.
        auth = desk.notice_authorized
        peer = (mock.patch.object(desk, "notice_authorized", side_effect=lambda c, a, t, k: auth(source, a, t, k))
                if source else contextlib.nullcontext())
        with mock.patch.dict(os.environ, {"MINITOO_NOTICE_TOKEN": token}), peer:
            notices = desk.Notices()
            servers = desk.serve_notices(notices, (("127.0.0.1",), frozenset(trusted)), port=0)
            try:
                yield notices, servers[0].server_address[1]
            finally:
                for server in servers:
                    server.shutdown()
                    server.server_close()

    def post(self, port, route, payload=b'{}', headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            conn.request("POST", route, payload, headers or {"Content-Type": "application/json"})
            response = conn.getresponse()
            response.read()
            return response.status
        finally:
            conn.close()

    def test_local_notice_clear_and_weather(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(desk, "WEATHER", Path(directory) / "weather.json"):
            with self.server() as (notices, port):
                self.assertEqual(self.post(port, "/notice", b'{"title":"Test","seconds":5}'), 204)
                self.assertEqual(notices.current()["title"], "Test")
                self.assertEqual(self.post(port, "/notice", b'{"clear":true}'), 204)
                self.assertIsNone(notices.current())
                self.assertEqual(self.post(port, "/weather", b'{"condition":"sunny","elevation":12}'), 204)
                self.assertEqual(json.loads(desk.WEATHER.read_text())["elevation"], 12)

    def test_untrusted_cannot_change_either_endpoint(self):
        with self.server(source="100.70.9.9") as (notices, port), mock.patch.object(desk, "save_weather") as weather:
            for route in ("/notice", "/weather"):
                self.assertEqual(self.post(port, route, b'{"title":"Denied"}'), 403)
                self.assertEqual(self.post(port, route, b'{"clear":true}',
                                           {"X-Forwarded-For": "127.0.0.1", "X-Real-IP": "127.0.0.1"}), 403)
            self.assertIsNone(notices.current())
            weather.assert_not_called()

    def test_token_required_for_unlisted_peer(self):
        with self.server(token="test-only", source="100.70.9.9") as (notices, port), mock.patch.object(desk, "save_weather") as weather:
            for route in ("/notice", "/weather"):
                self.assertEqual(self.post(port, route, b'{"title":"Accepted"}', {"Authorization": "Bearer wrong"}), 403)
                self.assertEqual(self.post(port, route, b'{"title":"Accepted"}', {"Authorization": "Bearer test-only"}), 204)
            self.assertEqual(notices.current()["title"], "Accepted")
            weather.assert_called_once()

    def test_allowlisted_peer_needs_no_token(self):
        with self.server(source="100.70.9.9", trusted=["100.70.9.9"]) as (notices, port):
            self.assertEqual(self.post(port, "/notice", b'{"title":"Allowed"}'), 204)
            self.assertEqual(notices.current()["title"], "Allowed")

    def test_routes_and_body_limits_remain(self):
        with self.server() as (_, port):
            self.assertEqual(self.post(port, "/scene", b'{}'), 404)
            for payload in (b'', b'x' * 2049, b'not json', b'[]', b'{}'):
                with self.subTest(payload=payload[:12]):
                    self.assertEqual(self.post(port, "/notice", payload), 400)


class SceneTests(unittest.TestCase):
    def test_notice_caps_duration_and_text(self):
        notices = desk.Notices()
        with mock.patch.object(desk.time, "monotonic", return_value=100):
            notices.post({"title": "x" * 130, "seconds": 900})
            assert notices._current is not None
            self.assertEqual(notices._current[1], 700)
            self.assertEqual(len(notices.current()["title"]), 120)
        with mock.patch.object(desk.time, "monotonic", return_value=700):
            self.assertIsNone(notices.current())

    def test_scene_priority(self):
        states = {"eve": {"state": "busy", "verb": "CODING"}, "friday": {"state": "idle"}}
        self.assertEqual(desk.plan(states, {"title": "Test"}, now=100)["scene"], "notice")
        self.assertEqual(desk.plan(states, now=100)["scene"], "eve")
        states["friday"]["state"] = "waiting"
        self.assertEqual(desk.plan(states, now=100)["scene"], "both")


if __name__ == "__main__":
    unittest.main()
