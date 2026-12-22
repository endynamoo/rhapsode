"""Security guards for the URL importer. No network access required."""
from __future__ import annotations

import socket
import unittest
from unittest import mock

from murmur import extract


def _addr(ip: str, family: int = socket.AF_INET):
    return (family, socket.SOCK_STREAM, 6, "", (ip, 0))


class PrivateAddressTests(unittest.TestCase):
    def test_loopback_and_lan_names_are_blocked(self) -> None:
        for host in ("localhost", "127.0.0.1", "10.0.0.5", "192.168.1.4", "169.254.1.1", "::1"):
            with self.subTest(host=host):
                self.assertFalse(extract._is_public_host(host))

    def test_public_address_is_allowed(self) -> None:
        with mock.patch("socket.getaddrinfo", return_value=[_addr("93.184.216.34")]):
            self.assertTrue(extract._is_public_host("example.com"))

    def test_any_private_answer_blocks_the_host(self) -> None:
        answers = [_addr("93.184.216.34"), _addr("127.0.0.1")]
        with mock.patch("socket.getaddrinfo", return_value=answers):
            self.assertFalse(extract._is_public_host("mixed.example"))

    def test_unresolvable_host_is_blocked(self) -> None:
        with mock.patch("socket.getaddrinfo", side_effect=socket.gaierror("nope")):
            self.assertFalse(extract._is_public_host("missing.example"))


class UrlSchemeTests(unittest.TestCase):
    def test_extract_url_rejects_unsupported_schemes(self) -> None:
        for url in (
            "file:///etc/passwd",
            "javascript:alert(1)",
            "data:text/html,hi",
            "ftp://example.com/x",
        ):
            with self.subTest(url=url), self.assertRaises(extract.ExtractError):
                extract.extract_url(url)

    def test_file_urls_are_rejected(self) -> None:
        with self.assertRaises(extract.ExtractError):
            extract._check_fetch_url("file:///etc/passwd")

    def test_javascript_urls_are_rejected(self) -> None:
        with self.assertRaises(extract.ExtractError):
            extract._check_fetch_url("javascript:alert(1)")

    def test_private_ip_urls_are_rejected(self) -> None:
        for url in (
            "http://127.0.0.1:8765/api/network",
            "http://192.168.1.4/",
            "http://[::1]/",
        ):
            with self.subTest(url=url), self.assertRaises(extract.ExtractError):
                extract._check_fetch_url(url)

    def test_public_url_passes(self) -> None:
        extract._check_fetch_url("https://8.8.8.8/")


class _FakeResponse:
    def __init__(self, status=200, location=None, body=b"<html><body><p>Hello</p></body></html>"):
        self.status_code = status
        self.is_redirect = location is not None
        self.headers = {"content-type": "text/html; charset=utf-8"}
        if location:
            self.headers["location"] = location
        self._body = body

    def raise_for_status(self):
        return None

    def iter_bytes(self, size):
        yield self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _RecordingClient:
    """Stands in for httpx.Client: records where each request was sent."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def stream(self, method, url, headers=None, extensions=None):
        self.calls.append({"url": str(url), "headers": dict(headers or {}),
                           "extensions": dict(extensions or {})})
        return self.responses.pop(0)


class RebindingTests(unittest.TestCase):
    """#169 S5: the address that was checked is the address that is connected to.

    A host can answer a public address to the check and loopback to a second lookup at
    connect time. The importer must not resolve twice: it connects to the checked address
    and sends the name only in the Host header and the TLS server name.
    """

    def test_the_request_goes_to_the_address_that_was_checked(self) -> None:
        answers = [[_addr("93.184.216.34")], [_addr("127.0.0.1")], [_addr("127.0.0.1")]]
        client = _RecordingClient([_FakeResponse()])
        with mock.patch("socket.getaddrinfo", side_effect=answers) as lookup:
            extract._fetch_page(client, "https://rebind.example/page?x=1")
        self.assertEqual(1, lookup.call_count, "the host must be resolved once per hop")
        call = client.calls[0]
        self.assertEqual("https://93.184.216.34/page?x=1", call["url"])
        self.assertEqual("rebind.example", call["headers"].get("Host"))
        self.assertEqual("rebind.example", call["extensions"].get("sni_hostname"))

    def test_each_redirect_hop_is_pinned_to_its_own_checked_address(self) -> None:
        def resolve(host, *args, **kwargs):
            return {"first.example": [_addr("93.184.216.34")],
                    "second.example": [_addr("151.101.1.69")]}[host]

        client = _RecordingClient([_FakeResponse(301, "https://second.example:8443/b"),
                                   _FakeResponse()])
        with mock.patch("socket.getaddrinfo", side_effect=resolve):
            extract._fetch_page(client, "https://first.example/a")
        self.assertEqual("https://151.101.1.69:8443/b", client.calls[1]["url"])
        self.assertEqual("second.example:8443", client.calls[1]["headers"].get("Host"))
        self.assertEqual("second.example", client.calls[1]["extensions"].get("sni_hostname"))

    def test_a_redirect_to_a_private_address_is_still_refused(self) -> None:
        def resolve(host, *args, **kwargs):
            return {"first.example": [_addr("93.184.216.34")],
                    "inside.example": [_addr("192.168.1.4")]}[host]

        client = _RecordingClient([_FakeResponse(302, "http://inside.example/admin")])
        with mock.patch("socket.getaddrinfo", side_effect=resolve), \
                self.assertRaises(extract.ExtractError):
            extract._fetch_page(client, "https://first.example/")
        self.assertEqual(1, len(client.calls))

    def test_ipv6_addresses_are_bracketed_and_ip_hosts_send_no_server_name(self) -> None:
        url, headers, extensions = extract._pinned_request(
            "https://www.example.org/p", "2606:2800:220:1::1")
        self.assertEqual("https://[2606:2800:220:1::1]/p", url)
        self.assertEqual("www.example.org", headers["Host"])
        url, headers, extensions = extract._pinned_request("https://8.8.8.8/", "8.8.8.8")
        self.assertEqual({}, extensions)   # a server name is never an IP address
        url, headers, extensions = extract._pinned_request("http://plain.example/", "8.8.8.8")
        self.assertEqual({}, extensions)   # no TLS, no server name

    def test_a_real_client_sends_the_name_to_the_pinned_address(self) -> None:
        """Real httpx against a local server: the bytes go to the pinned address, with the
        original Host header. (The address check is patched; nothing leaves this machine.)"""
        import http.server
        import threading

        import httpx

        seen: list[str] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.headers.get("Host", ""))
                body = b"<html><body><p>pinned</p></body></html>"
                self.send_response(200)
                self.send_header("content-type", "text/html")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with mock.patch.object(extract, "_public_address", return_value="127.0.0.1"), \
                    httpx.Client(follow_redirects=False, timeout=5, trust_env=False) as client:
                response, raw = extract._fetch_page(client, f"http://pinned.example:{port}/x")
        finally:
            server.shutdown()
        self.assertIn(b"pinned", raw)
        self.assertEqual([f"pinned.example:{port}"], seen)


if __name__ == "__main__":
    unittest.main()
