"""Redirects, credentials, byte budgets, time and interruptions of a download (#26). Offline.

Written by the collector's author. The independent cases of #27 run here too, but what they show
counts only once the verifier's own adapter calls this code.
"""

import http.client
import io
import unittest
import urllib.request
from collections.abc import Callable, Iterator, Mapping
from typing import Any
from unittest import mock

from ci_collector import HttpsExchange, Reply, fetch
from ci_controls.interface import Refused, Response, Subject, Transport
from ci_controls.matrix import run
from fzkml_common import ContractError
from support import ContractTest

API, STORE = "https://api.example.invalid", "https://store.example.invalid"
TOKEN = "synthetic-token-7f3a"


def go(target: str, status: int = 302) -> Response:
    return Response(status, {"Location": target})


class Broken(Transport):
    """Cuts the connection after the first chunk, for a number of requests."""

    cuts = 0

    def __call__(self, url: str, headers: Mapping[str, str]) -> tuple[Response, Iterator[bytes]]:
        response, body = super().__call__(url, headers)

        def cut() -> Iterator[bytes]:
            yield next(body)
            raise ConnectionResetError

        if self.cuts:
            self.cuts -= 1
            return response, cut()
        return response, body


class Download(ContractTest):
    def get(self, routes: dict[str, Response], *, transport: Any = None, **options: Any) -> Reply:
        self.transport = transport or Transport(routes)
        settings: dict[str, Any] = {"token": TOKEN, "limit": 64, "destinations": [API, STORE], **options}
        return fetch(self.transport, f"{API}/a", **settings)

    def stops(self, code: str, routes: dict[str, Response], **options: Any) -> None:
        self.refused(code, self.get, routes, **options)

    def test_independent_cases(self) -> None:
        class Collector(Subject):
            def fetch(self, transport: Transport, url: str, token: str, limit: int) -> bytes:
                places = {"/".join(item.split("/")[:3]) for item in transport.routes if item.startswith("https:")}
                try:
                    return fetch(transport, url, token=token, limit=limit, destinations=places).body
                except ContractError:
                    raise Refused from None

        for control in run(Collector(), ["c01", "c03"]):
            for case in control["cases"]:
                self.assertEqual(case["status"], "PASSED", f"{control['id']}/{case['id']}")

    def test_only_named_destinations(self) -> None:
        for target in (
            "https://other.invalid/b", f"{API}:8443/b", "https://api.example.invalid./b", "http://store.example.invalid/b",
            "https://user@store.example.invalid/b", "https://store.example.invalid@other.invalid/b",
            "https://169.254.169.254/latest", "file:///etc/passwd", "//other.invalid/b", "https://[::1/b", f"{STORE}:x/b",
        ):
            self.stops("destination_refused", {f"{API}/a": go(target)})
            self.assertEqual(len(self.transport.requests), 1, target)
        for target in ("", "/b c", "/b\n", "/b#c", f"https:\\\\{STORE[8:]}/b", "/é"):
            self.stops("redirect_refused", {f"{API}/a": go(target)})
        self.stops("redirect_refused", {f"{API}/a": Response(302)})
        self.stops("destination_refused", {}, destinations=[STORE])
        self.assertEqual(self.transport.requests, [])
        self.stops("destination_refused", {}, destinations=["http://api.example.invalid"])

    def test_case_and_default_port_name_the_same_place(self) -> None:
        routes = {f"{API}/a": go("https://API.example.invalid:443/b"), "https://API.example.invalid:443/b": Response(200)}
        self.assertEqual(self.get(routes).status, 200)
        self.assertIn("authorization", self.transport.requests[1][1])

    def test_nothing_of_ours_travels_and_nothing_comes_back(self) -> None:
        routes = {f"{API}/a": go(f"{STORE}/b"), f"{STORE}/b": go(f"{API}/c"), f"{API}/c": Response(200, {}, (b"x",))}
        self.assertEqual(self.get(routes, headers={"X-Own": "1"}), Reply(200, b"x"))
        first, *later = [headers for _, headers in self.transport.requests]
        self.assertEqual((first["authorization"], first["x-own"]), (f"Bearer {TOKEN}", "1"))
        self.assertEqual(later, [{"accept-encoding": "identity"}] * 2)

    def test_a_token_is_not_carried_in_an_address(self) -> None:
        for hidden in (TOKEN, TOKEN.replace("-", "%2D")):
            self.stops("credential_in_url", {f"{API}/a": go(f"{STORE}/b?t={hidden}")})
            self.assertEqual(len(self.transport.requests), 1)

    def test_number_of_redirects(self) -> None:
        routes = {f"{API}/a": go(f"{API}/1", 301), f"{API}/1": go(f"{API}/2", 307), f"{API}/2": Response(404, {}, (b"no",))}
        self.assertEqual(self.get(routes, redirects=2), Reply(404, b"no"))
        self.stops("redirect_refused", routes, redirects=1)
        self.stops("redirect_refused", routes, redirects=0)
        self.assertEqual(self.transport.served, 0)

    def test_budget(self) -> None:
        for size, code in ((64, None), (65, "too_large")):
            routes = {f"{API}/a": Response(200, {"Content-Length": str(size)}, (b"x" * size,))}
            if code is None:
                self.assertEqual(len(self.get(routes).body), size)
            else:
                self.stops(code, routes)
                self.assertEqual(self.transport.served, 0)  # The stated size is enough to refuse.
        # An error page and every page of a redirect chain have the same limit.
        self.stops("too_large", {f"{API}/a": Response(500, {}, (b"x" * 40,) * 9)})
        self.assertEqual((self.transport.served, len(self.transport.requests)), (80, 1))

    def test_answers_that_can_be_read_two_ways(self) -> None:
        class Twice(dict[str, str]):
            def items(self) -> Any:
                return [("Content-Length", "1"), ("content-length", "2")]

        for headers in (Twice(), {"Content-Length": "-1"}, {"Content-Length": "1, 1"}, {"Content-Length": "x"},
                        {"Content-Length": "1"}):
            self.stops("ambiguous_response", {f"{API}/a": Response(200, headers, (b"xx",))})
        self.stops("encoded_response", {f"{API}/a": Response(200, {"Content-Encoding": "gzip"}, (b"x",))})

    def test_interrupted_then_whole(self) -> None:
        routes = {f"{API}/a": go(f"{STORE}/b"), f"{STORE}/b": Response(200, {"Content-Length": "4"}, (b"ab", b"cd"))}
        for cuts in (1, 2):
            transport = Broken(routes)
            real = transport.__call__

            def cut_the_body(url: str, headers: Mapping[str, str], cuts: list[int] = [cuts], real: Any = real) -> Any:  # noqa: B006
                transport.cuts = int(url.endswith("/b") and cuts[0] > 0)
                cuts[0] -= transport.cuts
                return real(url, headers)

            # From the first byte again, and from the first origin with its credential.
            self.assertEqual(self.get({}, transport=cut_the_body), Reply(200, b"abcd"))
            self.assertEqual([url[-1] for url, _ in transport.requests], ["a", "b"] * (cuts + 1))
            self.assertEqual({"authorization" in headers for url, headers in transport.requests if url[-1] == "b"}, {False})

    def test_interrupted_for_good(self) -> None:
        transport = Broken({f"{API}/a": Response(200, {}, (b"ab", b"cd"))})
        transport.cuts = 9
        self.stops("download_interrupted", {}, transport=transport)
        self.assertEqual(len(transport.requests), 3)
        self.stops("download_interrupted", {f"{API}/a": Response(200, {"Content-Length": "9"}, (b"ab",))}, attempts=2)
        self.assertEqual(len(self.transport.requests), 2)
        self.stops("download_interrupted", {}, transport=mock.Mock(side_effect=TimeoutError))

    def test_time_covers_everything(self) -> None:
        now = [0.0]

        def slow(step: float) -> Callable[..., Any]:
            def exchange(url: str, headers: Mapping[str, str]) -> Any:
                def body() -> Iterator[bytes]:
                    for _ in range(4):
                        now[0] += step
                        yield b"x"
                return Response(200), body()
            return exchange

        clock = lambda: now[0]  # noqa: E731
        self.assertEqual(self.get({}, transport=slow(1), seconds=4, clock=clock).body, b"xxxx")
        self.stops("download_timeout", {}, transport=slow(2), seconds=4, clock=clock)
        self.assertEqual(now[0], 10)  # Stopped at the third chunk.

        def fails(url: str, headers: Mapping[str, str]) -> Any:
            now[0] += 3
            raise TimeoutError

        self.stops("download_timeout", {}, transport=fails, seconds=4, attempts=9, clock=clock)
        self.assertEqual(now[0], 16)

    def test_time_is_checked_before_a_redirect_is_followed(self) -> None:
        now = [0.0]

        def moves(url: str, headers: Mapping[str, str]) -> Any:
            now[0] += 3
            return go(f"{API}/b"), iter(())

        transport = mock.Mock(side_effect=moves)
        self.stops("download_timeout", {}, transport=transport, seconds=4, clock=lambda: now[0])
        self.assertEqual(transport.call_count, 2)

    def test_errors_do_not_repeat_what_was_received(self) -> None:
        with self.assertRaises(ContractError) as caught:
            self.get({f"{API}/a": go(f"https://other.invalid/{TOKEN}")})
        self.assertNotIn(TOKEN, str(caught.exception))
        self.assertNotIn("other.invalid", str(caught.exception))


class Wire(urllib.request.HTTPSHandler):
    """Raw bytes from a server, read by the real ``http.client`` and ``urllib``. No socket."""

    answers: Mapping[str, bytes] = {
        "/whole": b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nabc",
        "/chunks": b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n1\r\na\r\n2\r\nbc\r\n0\r\n\r\n",
        "/moved": b"HTTP/1.1 302 Found\r\nLocation: /whole\r\nContent-Length: 0\r\n\r\n",
        "/none": b"HTTP/1.1 404 Not Found\r\nContent-Length: 2\r\n\r\nno",
        "/cut": b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\nabc",
        "/cut-chunks": b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n9\r\nabc",
        "/twice": b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\nContent-Length: 4\r\n\r\nabc",
        "/noise": b"not HTTP at all\r\n\r\n",
    }

    def __init__(self) -> None:
        super().__init__()
        self.opened: list[Any] = []

    def https_open(self, request: urllib.request.Request) -> Any:
        connection = mock.Mock()
        connection.makefile.return_value = io.BytesIO(self.answers[request.selector])
        response = http.client.HTTPResponse(connection)
        response.begin()
        response.msg = response.reason  # type: ignore[assignment]  # What urllib's own handler does.
        self.opened.append(response)
        return response


class RealParser(ContractTest):
    def get(self, path: str, **options: Any) -> Reply:
        exchange = HttpsExchange()
        self.wire = Wire()
        exchange.opener.handle_open["https"] = []
        exchange.opener.add_handler(self.wire)
        return fetch(exchange, API + path, limit=64, destinations=[API], **options)

    def test_answers(self) -> None:
        for path, reply in (("/whole", Reply(200, b"abc")), ("/chunks", Reply(200, b"abc")),
                            ("/moved", Reply(200, b"abc")), ("/none", Reply(404, b"no"))):
            self.assertEqual(self.get(path), reply, path)
            self.assertTrue(all(response.isclosed() for response in self.wire.opened))
        self.refused("redirect_refused", self.get, "/moved", redirects=0)
        self.assertEqual(len(self.wire.opened), 1)  # urllib did not follow it by itself.

    def test_broken_answers(self) -> None:
        for path in ("/cut", "/cut-chunks", "/noise"):
            self.refused("download_interrupted", self.get, path)
        self.refused("ambiguous_response", self.get, "/twice")


class OnlyHttps(ContractTest):
    def test_exchange_itself_opens_nothing_else(self) -> None:
        for url in ("http://api.example.invalid/", "file:///etc/hostname", "ftp://api.example.invalid/"):
            self.refused("destination_refused", HttpsExchange(), url, {})


if __name__ == "__main__":
    unittest.main()
