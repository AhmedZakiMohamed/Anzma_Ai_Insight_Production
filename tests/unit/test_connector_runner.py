"""Connector runner (step 18): auth, allow-list, body cap, secrecy, sanitized errors, no app/ import.

Only 127.0.0.1 fakes started here; nothing else is contacted.
"""
from __future__ import annotations

import ast
import json
import socket
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from connectors.runner import service

ROOT = Path(__file__).parents[2]
SECRET = "runner-secret-0123456789"
TOKEN = "vendor-token-SUPERSECRET-42"


class _Vendor(BaseHTTPRequestHandler):
    mode = "ok"
    seen: list = []

    def do_GET(self):
        type(self).seen.append((self.path, self.headers.get("Authorization")))
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            return self._send(401, {"error": "bad token detail-from-vendor"})
        if self.mode == "500":
            return self._send(500, {"error": "boom stacktrace-from-vendor"})
        if self.mode == "drip":  # status line one byte at a time: no single socket read ever times out
            for byte in b"HTTP/1.1 200 OK" + bytes([13, 10]) + (b"X-A: b" + bytes([13, 10])) * 100:  # headers never end
                try:
                    self.wfile.write(bytes([byte]))
                    self.wfile.flush()
                except OSError:
                    return
                threading.Event().wait(0.1)
            return
        if self.mode == "big":
            return self._send(200, {"items": [], "pad": "x" * 1_100_000})
        if self.mode == "hang":
            threading.Event().wait(1.5)  # time.sleep is patched in tests
        if self.mode == "redirect":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{_Victim.port}/steal")
            self.end_headers()
            return
        self._send(200, {"items": [], "next_cursor": None, "complete": True})

    def _send(self, status, value):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _Victim(BaseHTTPRequestHandler):
    port = 0
    hits: list = []

    def do_GET(self):
        type(self).hits.append(self.path)
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # the test client never uses a proxy


def _serve(server):
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    return server


class RunnerTests(unittest.TestCase):
    def setUp(self):
        _Vendor.mode, _Vendor.seen = "ok", []
        _Victim.hits = []
        self.victim = _serve(ThreadingHTTPServer(("127.0.0.1", 0), _Victim))
        _Victim.port = self.victim.server_port
        self.vendor = _serve(ThreadingHTTPServer(("127.0.0.1", 0), _Vendor))
        self.origin = f"http://127.0.0.1:{self.vendor.server_port}"
        self.config = service.RunnerConfig({
            "ANZMA_RUNNER_SECRET": SECRET, "ANZMA_RUNNER_PORT": "0",
            "ANZMA_CONNECTOR_ALLOWED_ORIGINS": self.origin,
            "ANZMA_CONNECTOR_ALLOW_HTTP_ORIGINS": self.origin,
            "ANZMA_RUNNER_ALLOW_PRIVATE_HOSTS": "127.0.0.1"})  # the fakes live on loopback
        self.runner = self.start_runner(self.config)
        sleep = mock.patch("connectors.reference_rest.connector.time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)
        for server in (self.vendor, self.victim):
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

    def start_runner(self, config):
        runner = _serve(service.make_server(config))
        self.url = f"http://127.0.0.1:{runner.server_port}"
        self.addCleanup(runner.server_close)
        self.addCleanup(runner.shutdown)
        return runner

    def call(self, path="/v1/test-connection", body=None, secret=SECRET, raw=None, method="POST"):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
        request = urllib.request.Request(self.url + path, data=None if method == "GET" else data, method=method)
        if secret is not None:
            request.add_header(service.SECRET_HEADER, secret)
        try:
            with _DIRECT.open(request, timeout=10) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode()

    def good(self, **over):
        return {"connector_id": "anzma.reference-rest", "endpoint_url": self.origin,
                "bearer_token": TOKEN, **over}

    def test_happy_path_shape(self):
        status, text = self.call(body=self.good())
        data = json.loads(text)
        self.assertEqual(status, 200)
        self.assertEqual(set(data), {"connector_id", "ok", "checked_at", "latency_ms", "capabilities",
                                     "error_code", "message"})
        self.assertTrue(data["ok"])
        self.assertEqual(data["capabilities"], ["history.events"])
        self.assertIsNone(data["error_code"])
        # read-only probe: only GETs of the events history endpoint
        self.assertTrue(_Vendor.seen and all(p.startswith("/v1/events?") for p, _ in _Vendor.seen))

    def test_health(self):
        status, text = self.call("/health", method="GET", secret=None)
        self.assertEqual((status, json.loads(text)["status"]), (200, "ok"))

    def test_auth_missing_and_wrong_secret(self):
        for secret in (None, "wrong-secret-0123456789", ""):
            status, text = self.call(body=self.good(), secret=secret)
            self.assertEqual(status, 401)
            self.assertEqual(json.loads(text)["detail"]["code"], "RUNNER_AUTH_INVALID")
        self.assertEqual(_Vendor.seen, [])

    def test_unset_or_short_secret_refuses_to_start(self):
        for env in ({}, {"ANZMA_RUNNER_SECRET": ""}, {"ANZMA_RUNNER_SECRET": "short"}):
            with self.assertRaises(service.RunnerConfigError):
                service.RunnerConfig(env)
        with self.assertRaises(SystemExit):
            with mock.patch.dict("os.environ", {}, clear=True):
                service.main()

    def test_allow_list_rejects_unlisted_and_empty(self):
        status, text = self.call(body=self.good(endpoint_url="http://127.0.0.1:1"))
        self.assertEqual((status, json.loads(text)["detail"]["code"]), (422, "ENDPOINT_NOT_APPROVED"))
        empty = service.RunnerConfig({"ANZMA_RUNNER_SECRET": SECRET})
        with self.assertRaises(service._Reject) as ctx:
            service.check_connection(empty, json.dumps(self.good()).encode())
        self.assertEqual(ctx.exception.code, "ENDPOINT_NOT_APPROVED")
        self.assertEqual(_Vendor.seen, [])

    def test_http_needs_explicit_http_approval(self):
        config = service.RunnerConfig({"ANZMA_RUNNER_SECRET": SECRET, "ANZMA_CONNECTOR_ALLOWED_ORIGINS": self.origin})
        with self.assertRaises(service._Reject) as ctx:
            service.check_connection(config, json.dumps(self.good()).encode())
        self.assertEqual(ctx.exception.code, "HTTPS_REQUIRED")

    def test_invalid_endpoints_and_bodies(self):
        for url in (self.origin + "/path", "http://user:pw@127.0.0.1", "ftp://x", "http://169.254.169.254"):
            self.assertEqual(self.call(body=self.good(endpoint_url=url))[0], 422, url)
        for bad in (b"not json", b"[]", json.dumps({**self.good(), "extra": 1}).encode(),
                    json.dumps(self.good(bearer_token="")).encode()):
            self.assertEqual(self.call(raw=bad)[0], 422)
        self.assertIn("CONNECTOR_UNAVAILABLE", self.call(body=self.good(connector_id="other"))[1])
        self.assertEqual(self.call(body=self.good(bearer_token="a\nb"))[0], 422)
        self.assertEqual(self.call("/nope", body=self.good())[0], 404)

    def test_oversized_body_rejected(self):
        status, text = self.call(raw=b"x" * (service.MAX_BODY_BYTES + 1))
        self.assertEqual((status, json.loads(text)["detail"]["code"]), (413, "REQUEST_TOO_LARGE"))

    def test_vendor_errors_are_sanitized(self):
        for mode, token in (("500", TOKEN), ("ok", "wrong-token")):
            _Vendor.mode = mode
            status, text = self.call(body=self.good(bearer_token=token))
            data = json.loads(text)
            self.assertEqual(status, 200)
            self.assertFalse(data["ok"])
            self.assertEqual(data["error_code"], "CONNECTION_FAILED")
            for leak in ("stacktrace", "detail-from-vendor", "HTTP 500", "HTTP 401", token):
                self.assertNotIn(leak, text)

    def test_redirect_not_followed(self):
        _Vendor.mode = "redirect"
        status, text = self.call(body=self.good())
        self.assertFalse(json.loads(text)["ok"])
        self.assertEqual(_Victim.hits, [])  # the redirect target was never contacted

    def test_vendor_timeout_returns_failure(self):
        _Vendor.mode = "hang"
        with mock.patch.object(service, "PROBE_DEADLINE_SECONDS", 0.2):
            status, text = self.call(body=self.good())
        data = json.loads(text)
        self.assertEqual((status, data["ok"], data["error_code"]), (200, False, "CONNECTION_FAILED"))

    def test_unexpected_error_is_generic_and_token_not_logged(self):
        with self.assertLogs("anzma.connectors.runner", level="DEBUG") as logs, \
                mock.patch.object(service, "_probe", side_effect=RuntimeError("leak " + TOKEN)):
            status, text = self.call(body=self.good())
            self.call(body=self.good(), secret="wrong-secret-0123456789")
        self.assertEqual((status, json.loads(text)["detail"]["code"]), (500, "RUNNER_ERROR"))
        self.assertNotIn(TOKEN, text)
        self.assertNotIn(TOKEN, "\n".join(logs.output))
        self.assertNotIn(SECRET, "\n".join(logs.output))

    def test_probe_failure_logs_locations_at_debug_without_the_message(self):
        with self.assertLogs("anzma.connectors.runner", level="DEBUG") as logs, \
                mock.patch.object(service.ReferenceRESTConnector, "test_connection",
                                  side_effect=RuntimeError("leak " + TOKEN)):
            self.call(body=self.good())
        debug = [r for r in logs.records if r.levelname == "DEBUG" and "probe failure at" in r.getMessage()]
        self.assertEqual(len(debug), 1)
        self.assertIn("work", debug[0].getMessage())
        for record in logs.records:
            self.assertNotIn(TOKEN, record.getMessage())
            self.assertIsNone(record.exc_info)

    def test_token_not_in_logs_or_responses_on_normal_calls(self):
        with self.assertLogs("anzma.connectors.runner", level="DEBUG") as logs:
            texts = [self.call(body=self.good())[1], self.call(body=self.good(endpoint_url="http://127.0.0.1:1"))[1]]
        self.assertTrue(logs.output)
        for blob in texts + logs.output:
            self.assertNotIn(TOKEN, blob)
            self.assertNotIn(SECRET, blob)
        self.assertNotIn(SECRET, repr(self.config))


    def runner_with(self, **env):
        base = {"ANZMA_RUNNER_SECRET": SECRET, "ANZMA_RUNNER_PORT": "0",
                "ANZMA_CONNECTOR_ALLOWED_ORIGINS": self.origin + ",http://169.254.169.254",
                "ANZMA_CONNECTOR_ALLOW_HTTP_ORIGINS": self.origin + ",http://169.254.169.254"}
        self.start_runner(service.RunnerConfig({**base, **env}))

    def test_metadata_and_loopback_blocked_by_range_even_if_allow_listed(self):
        self.runner_with()  # origins listed, but no ALLOW_PRIVATE_HOSTS
        for url in ("http://169.254.169.254", self.origin):
            status, text = self.call(body=self.good(endpoint_url=url))
            self.assertEqual((status, json.loads(text)["detail"]["code"]), (422, "ENDPOINT_NOT_APPROVED"), url)
        self.assertEqual(_Vendor.seen, [])

    def test_connected_peer_is_rechecked_against_rebinding(self):
        self.runner_with()
        public = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        fake = mock.Mock(SOCK_STREAM=socket.SOCK_STREAM, getaddrinfo=mock.Mock(return_value=public))
        with mock.patch.object(service, "socket", fake):  # pre-check sees a public IP
            status, text = self.call(body=self.good())
        self.assertFalse(json.loads(text)["ok"])  # the real peer is loopback: blocked at connect
        self.assertEqual(_Vendor.seen, [])  # no request (and no token) was sent

    def test_environment_proxies_are_never_used(self):
        proxy = f"http://127.0.0.1:{_Victim.port}"
        env = {k: proxy for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")}
        with mock.patch.dict("os.environ", env):
            data = json.loads(self.call(body=self.good())[1])
        self.assertTrue(data["ok"])
        self.assertTrue(_Vendor.seen)  # went direct to the vendor
        self.assertEqual(_Victim.hits, [])  # the proxy received nothing (and so never saw the token)

    def test_slow_drip_vendor_is_cut_at_the_wall_clock_limit(self):
        _Vendor.mode = "drip"
        with mock.patch.object(service, "PROBE_DEADLINE_SECONDS", 0.5),                 mock.patch.object(service, "PROBE_TIMEOUT_SECONDS", 1.0):
            started = time.monotonic()
            data = json.loads(self.call(body=self.good())[1])
            self.assertFalse(data["ok"])
            for _ in range(100):  # the slot must come back soon after the limit, not after the 20 s drip
                if self.config.probe_slots._value == 4:  # every slot back (default cap 4)
                    break
                threading.Event().wait(0.05)
            else:
                self.fail("probe slot still held")
            self.assertLess(time.monotonic() - started, 3.5)

    def test_embedded_ipv4_forms_blocked(self):
        for addr in ("::127.0.0.1", "::10.0.0.1", "2002:7f00:1::", "2002:a9fe:a9fe::", "64:ff9b::7f00:1",
                     "64:ff9b::a9fe:a9fe", "::ffff:169.254.169.254"):
            self.assertTrue(service.peer_blocked(addr), addr)
        self.assertFalse(service.peer_blocked("64:ff9b::5db8:d822"))
        self.assertFalse(service.peer_blocked("2606:2800:220:1::1"))

    def test_private_host_allowance_still_blocks_link_local_unspecified_multicast(self):
        for addr in ("169.254.169.254", "fe80::1", "0.0.0.0", "::", "224.0.0.1", "ff02::1", "::ffff:169.254.169.254",
                     "2002:a9fe:a9fe::"):
            self.assertTrue(service.peer_blocked(addr, strict=False), addr)
        for addr in ("127.0.0.1", "::1", "10.0.0.1", "192.168.0.1"):
            self.assertFalse(service.peer_blocked(addr, strict=False), addr)
        # end to end: a listed host that resolves to the metadata address is refused
        fake = mock.Mock(SOCK_STREAM=socket.SOCK_STREAM, getaddrinfo=mock.Mock(
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 0))]))
        with mock.patch.object(service, "socket", fake):
            status, text = self.call(body=self.good())
        self.assertEqual((status, json.loads(text)["detail"]["code"]), (422, "ENDPOINT_NOT_APPROVED"))

    def test_request_path_is_not_logged(self):
        with self.assertLogs("anzma.connectors.runner", level="DEBUG") as logs:
            self.call("/attacker-path-xyz", body=self.good())
        self.assertNotIn("attacker-path-xyz", "{B}n".join(logs.output))

    def test_peer_blocked_ranges(self):
        for addr in ("127.0.0.1", "::1", "10.0.0.1", "172.16.0.1", "192.168.1.1", "169.254.169.254", "fe80::1",
                     "0.0.0.0", "224.0.0.1", "100.64.0.1", "::ffff:127.0.0.1", "garbage"):
            self.assertTrue(service.peer_blocked(addr), addr)
        self.assertFalse(service.peer_blocked("93.184.216.34"))

    def test_concurrency_cap_returns_busy(self):
        self.runner_with(ANZMA_RUNNER_ALLOW_PRIVATE_HOSTS="127.0.0.1", ANZMA_RUNNER_MAX_PROBES="1")
        _Vendor.mode = "hang"
        first = threading.Thread(target=lambda: self.call(body=self.good()), daemon=True)
        first.start()
        for _ in range(100):
            if _Vendor.seen:
                break
            threading.Event().wait(0.02)
        status, text = self.call(body=self.good())
        self.assertEqual((status, json.loads(text)["detail"]["code"]), (503, "RUNNER_BUSY"))
        first.join(10)
        _Vendor.mode = "ok"
        self.assertEqual(self.call(body=self.good())[0], 200)  # slot released afterwards

    def test_response_cap(self):
        _Vendor.mode = "big"
        data = json.loads(self.call(body=self.good())[1])
        self.assertEqual((data["ok"], data["error_code"]), (False, "CONNECTION_FAILED"))

    def test_non_ascii_token_rejected(self):
        status, text = self.call(body=self.good(bearer_token="tokén"))
        self.assertEqual((status, json.loads(text)["detail"]["code"]), (422, "CREDENTIAL_INVALID"))

    def test_content_length_must_be_ascii_digits(self):
        crlf = b"\r\n"
        for value in (b"1x", "\u00b2".encode("latin-1"), b"-5", b"", b"9999999999"):
            with socket.create_connection(("127.0.0.1", self.runner.server_port), timeout=5) as sock:
                sock.sendall(b"POST /v1/test-connection HTTP/1.1" + crlf + b"Host: x" + crlf + SECRET_LINE
                             + b"Content-Length: " + value + crlf + crlf)
                reply = sock.recv(4096).decode("latin-1")
            self.assertRegex(reply, r"^HTTP/1[.][01] (411|413)", value)

    def test_config_rejects_bad_secret_and_probe_cap(self):
        base = {"ANZMA_RUNNER_SECRET": SECRET}
        for env in ({"ANZMA_RUNNER_SECRET": "sécret-0123456789"}, {**base, "ANZMA_RUNNER_MAX_PROBES": "0"},
                    {**base, "ANZMA_RUNNER_MAX_PROBES": "x"}):
            with self.assertRaises(service.RunnerConfigError):
                service.RunnerConfig(env)


SECRET_LINE = (service.SECRET_HEADER + ": " + SECRET + "\r\n").encode()


class NoAppImportTest(unittest.TestCase):
    def test_connectors_never_import_app(self):
        offenders = []
        for path in (ROOT / "connectors").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = ([a.name for a in node.names] if isinstance(node, ast.Import) else
                         [node.module or ""] if isinstance(node, ast.ImportFrom) and node.level == 0 else [])
                offenders += [f"{path.relative_to(ROOT)}: {n}" for n in names if n.split(".")[0] == "app"]
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
