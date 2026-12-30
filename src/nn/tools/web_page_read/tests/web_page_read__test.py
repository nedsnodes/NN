"""Tests of web_page_read: it connects to no address on this computer or in the home network, follows a redirect only
to a public http or https address, and prints a long page in parts that join without a gap."""

import gzip
import re
import shlex
import socket

import pytest

from nn.tools.web_page_read.web_page_fetch__common import FetchedPage, PageRefused, fetch_page
from nn.tools.web_page_read.web_page_read import run_web_page_read_cli

PUBLIC_IPV4 = "93.184.215.14"
OTHER_PUBLIC_IPV4 = "8.8.8.8"
OWN_PRIVATE_IPV4 = "192.168.1.20"
# An example, not this computer's address. Its /56 goes from 2600:1f18:1234:5600:: to 2600:1f18:1234:56ff:ffff:....
OWN_PUBLIC_IPV6 = "2600:1f18:1234:5600::20"
PUBLIC_IPV6_JUST_ABOVE_OWN_56 = "2600:1f18:1234:5700::1"
PUBLIC_IPV6_JUST_BELOW_OWN_56 = "2600:1f18:1234:55ff::1"

ADDRESSES_TO_REFUSE = [
    "127.0.0.1",
    "127.8.9.10",
    "0.0.0.0",
    "10.1.2.3",
    "172.16.0.1",
    "172.31.255.254",
    "192.168.1.1",
    "169.254.169.254",
    "100.64.0.1",
    "100.127.255.254",
    "::1",
    "::",
    "fe80::1",
    "fd12:3456:789a::1",
    # IPv4 inside IPv6
    "::ffff:127.0.0.1",
    "::ffff:192.168.1.1",
    "::ffff:100.64.0.1",
    "2002:c0a8:101::1",
    # In the /56 of this computer's own address
    OWN_PUBLIC_IPV6,
    "2600:1f18:1234:5600::1",
    "2600:1f18:1234:56ff:ffff:ffff:ffff:ffff",
]


class FakeInternet:
    """Answers name lookups and connections, and records each connection that fetch_page asks for."""

    def __init__(self, numbers_of_names: dict[str, list[str]], responses: list[bytes] | None = None) -> None:
        self.numbers_of_names = numbers_of_names
        self.responses = list(responses or [])
        self.connections: list[tuple[str, int]] = []
        self.sockets: list[socket.socket] = []

    def numbers(self, host: str, port: int) -> list[str]:
        host = host.strip("[]")
        return self.numbers_of_names.get(host, [host])

    def own_number(self, number: str, port: int) -> str:
        return OWN_PUBLIC_IPV6 if ":" in number else OWN_PRIVATE_IPV4

    def connect_to(self, number: str, port: int) -> socket.socket:
        self.connections.append((number, port))
        assert self.responses, f"an unexpected connection to {number}"
        near_end, far_end = socket.socketpair()
        self.sockets += [near_end, far_end]
        near_end.settimeout(5)
        far_end.sendall(self.responses.pop(0))
        far_end.shutdown(socket.SHUT_WR)
        return near_end

    def fetch(self, address: str) -> FetchedPage:
        try:
            return fetch_page(address, numbers=self.numbers, own_number=self.own_number, connect_to=self.connect_to)
        finally:
            for each_socket in self.sockets:
                each_socket.close()


def page_response(text: str) -> bytes:
    content = text.encode()
    head = f"HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: {len(content)}\r\n"
    return f"{head}Connection: close\r\n\r\n".encode() + content


def redirect_response(target: str) -> bytes:
    return f"HTTP/1.1 302 Found\r\nLocation: {target}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode()


def as_web_address(number: str, scheme: str) -> str:
    return f"{scheme}://[{number}]/" if ":" in number else f"{scheme}://{number}/"


@pytest.mark.parametrize("scheme", ["http", "https"])
@pytest.mark.parametrize("number", ADDRESSES_TO_REFUSE)
def test_an_address_of_this_computer_or_the_home_network_is_refused(number: str, scheme: str) -> None:
    """Written in the address itself, as any one of a name's numbers, and as the target of a redirect."""
    written_out = FakeInternet({})
    with pytest.raises(PageRefused):
        written_out.fetch(as_web_address(number, scheme))
    assert written_out.connections == []

    for numbers in ([number], [PUBLIC_IPV4, number], [number, PUBLIC_IPV4]):
        behind_a_name = FakeInternet({"page.example.com": numbers})
        with pytest.raises(PageRefused):
            behind_a_name.fetch(f"{scheme}://page.example.com/")
        assert behind_a_name.connections == []

    for target in (as_web_address(number, scheme), f"{scheme}://inside.example.com/"):
        redirected = FakeInternet({"page.example.com": [PUBLIC_IPV4], "inside.example.com": [number]}, [redirect_response(target)])
        with pytest.raises(PageRefused):
            redirected.fetch("http://page.example.com/")
        assert redirected.connections == [(PUBLIC_IPV4, 80)]


@pytest.mark.parametrize("number", [PUBLIC_IPV4, "172.32.0.1", "100.128.0.1", PUBLIC_IPV6_JUST_ABOVE_OWN_56, PUBLIC_IPV6_JUST_BELOW_OWN_56])
def test_a_public_page_is_fetched_from_the_number_that_was_checked(number: str) -> None:
    """After the first lookup the name leads to this computer, as with an attacker's name server."""
    internet = FakeInternet({}, [page_response("Good morning")])
    lookups: list[str] = []

    def numbers_that_change(host: str, port: int) -> list[str]:
        lookups.append(host)
        return [number] if len(lookups) == 1 else ["127.0.0.1"]

    internet.numbers = numbers_that_change  # type: ignore[method-assign]
    page = internet.fetch("http://page.example.com/")
    assert page.content == b"Good morning"
    assert internet.connections == [(number, 80)]


def test_a_redirect_to_another_public_page_is_followed() -> None:
    internet = FakeInternet(
        {"page.example.com": [PUBLIC_IPV4], "other.example.com": [OTHER_PUBLIC_IPV4]},
        [redirect_response("http://other.example.com/new"), page_response("Moved here")],
    )
    assert internet.fetch("http://page.example.com/").content == b"Moved here"
    assert internet.connections == [(PUBLIC_IPV4, 80), (OTHER_PUBLIC_IPV4, 80)]


@pytest.mark.parametrize(("is_packed", "is_length_announced"), [(False, True), (True, True), (True, False)])
def test_a_page_that_breaks_off_is_never_printed_as_a_whole_one(is_packed: bool, is_length_announced: bool, capsys: pytest.CaptureFixture[str]) -> None:
    """With is_packed, the packed data is cut off, and an announced length is that of the data that comes."""
    text = "".join(f"Line {number} of the page\n" for number in range(200))
    content = gzip.compress(text.encode()) if is_packed else text.encode()
    half = content[: len(content) // 2]

    def read(sent: bytes, length: int) -> int:
        lines = ["HTTP/1.1 200 OK", "Content-Type: text/plain; charset=utf-8", "Connection: close"]
        lines += ["Content-Encoding: gzip"] * is_packed + [f"Content-Length: {length}"] * is_length_announced
        internet = FakeInternet({"page.example.com": [PUBLIC_IPV4]}, ["\r\n".join([*lines, "", ""]).encode() + sent])
        return run_web_page_read_cli(["http://page.example.com/"], fetch=internet.fetch)

    assert read(content, len(content)) == 0
    assert text.strip() in capsys.readouterr().out
    assert read(half, len(half) if is_packed else len(content)) == 2
    printed = capsys.readouterr()
    assert printed.out == "" and printed.err != ""


@pytest.mark.parametrize("address", ["file:///etc/hostname", "ftp://page.example.com/a", "gopher://page.example.com/"])
def test_only_http_and_https_are_read(address: str) -> None:
    names = {"page.example.com": [PUBLIC_IPV4]}
    asked_directly = FakeInternet(names)
    with pytest.raises(PageRefused):
        asked_directly.fetch(address)
    assert asked_directly.connections == []

    redirected = FakeInternet(names, [redirect_response(address)])
    with pytest.raises(PageRefused):
        redirected.fetch("http://page.example.com/")
    assert redirected.connections == [(PUBLIC_IPV4, 80)]


@pytest.mark.parametrize("start", ["http://127.0.0.1", "http://localhost", "https://127.0.0.1"])
def test_the_command_itself_refuses_a_server_on_this_computer(start: str, capsys: pytest.CaptureFixture[str]) -> None:
    """Without any fake, so that it shows that the command uses the checks."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.setblocking(False)
        exit_code = run_web_page_read_cli([f"{start}:{server.getsockname()[1]}/"])
        with pytest.raises(BlockingIOError):
            server.accept()
    printed = capsys.readouterr()
    assert exit_code == 1
    assert printed.out == ""
    assert printed.err != ""


def test_a_long_page_is_printed_in_parts_that_join_without_a_gap(capsys: pytest.CaptureFixture[str]) -> None:
    """The page chose its last address, by a redirect, so the command for the next part must be safe in a shell."""
    text = "".join(f"Zeile {number} é\n" for number in range(9_000)).strip()
    last_address = "https://example.com/a?b=1&c='$(touch%20x)';id"

    def fetch(address: str) -> FetchedPage:
        return FetchedPage(address=last_address, content_type="text/plain", charset="utf-8", content=text.encode())

    argv = ["https://example.com/start?b=1&c=2"]
    parts: list[str] = []
    while True:
        assert run_web_page_read_cli(argv, fetch=fetch) == 0
        first_line, part = capsys.readouterr().out.split("\n", 1)
        parts.append(part.removesuffix("\n"))
        next_command = re.search(r"run: (web_page_read .*)\]$", first_line)
        if not next_command:
            break
        program, *argv = shlex.split(next_command[1])
        assert program == "web_page_read"
        start = argv.index("--start")  # the order of the address and --start isn't promised
        address = argv[:start] + argv[start + 2 :]
        assert address in (["https://example.com/start?b=1&c=2"], [last_address])
        assert len(parts) < 10
    assert [len(part) for part in parts[:-1]] == [40_000] * (len(text) // 40_000)
    assert "".join(parts) == text


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        ("about 10<sup>6</sup> cells", "about 10^6 cells"),
        ("about 10<sup><i>-3</i></sup> mol of H<sub>2</sub>O", "about 10^-3 mol of H_2O"),
        (
            'about <math alttext="3\\times 10^{8}"><mn>3</mn><mo>×</mo><msup><mn>10</mn><mn>8</mn></msup></math> metres',
            "about 3\\times 10^{8} metres",
        ),
    ],
)
def test_raised_and_lowered_numbers_and_formulas_keep_their_form(html: str, expected: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert text_of_html_page(html, capsys) == expected


@pytest.mark.parametrize(
    ("formula", "numbers"),
    [
        ("<msup><mn>10</mn><mn>6</mn></msup>", ["10", "6"]),
        ("<mfrac><mn>1</mn><mn>25</mn></mfrac>", ["1", "25"]),
        ("<mrow><msub><mn>7</mn><mrow><mn>4</mn></mrow></msub><mn>9</mn></mrow>", ["7", "4", "9"]),
    ],
)
def test_the_numbers_of_a_formula_without_alttext_are_not_joined(formula: str, numbers: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert re.findall(r"\d+", text_of_html_page(f"about <math>{formula}</math> cells", capsys)) == numbers


def text_of_html_page(html: str, capsys: pytest.CaptureFixture[str]) -> str:
    """What the command prints below its first line, with each run of white space as one space."""

    def fetch(address: str) -> FetchedPage:
        content = f"<html><body><p>{html}</p></body></html>".encode()
        return FetchedPage(address=address, content_type="text/html", charset="utf-8", content=content)

    assert run_web_page_read_cli(["https://example.com/"], fetch=fetch) == 0
    return " ".join(capsys.readouterr().out.split("\n", 1)[1].split())
