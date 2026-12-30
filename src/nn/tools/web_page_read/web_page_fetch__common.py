"""Fetch a page from the public internet, and never one from this computer or the home network.

Databases and a file share listen there without a password, and a web page can tell the model that reads it to open any address.
So each address, also one that a redirect leads to, is looked up once, checked, and then connected to by the number that was checked.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import sys
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote, urljoin, urlsplit

MAX_REDIRECTS = 10
MAX_BYTES = 20_000_000
WAIT_S = 20.0  # for one answer of the server
WHOLE_PAGE_S = 60.0
# A provider gives a home a range of this many leading bits or more, and every device in it an address that counts as public.
HOME_IPV6_PREFIX_BITS = 56
REQUEST_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; page-reader)",
    "Accept": "text/html,application/pdf,text/*;q=0.9,*/*;q=0.5",
    "Accept-Encoding": "gzip",
}

FindNumbers = Callable[[str, int], list[str]]
FindOwnNumber = Callable[[str, int], str]
Connect = Callable[[str, int], socket.socket]


class PageRefused(Exception):
    """The page can't be read this way, and trying the same again won't change that. next_step says what may work."""

    def __init__(self, reason: str, next_step: str = "Use another source.") -> None:
        super().__init__(reason)
        self.next_step = next_step


class PageUnreachable(Exception):
    """No answer came, so nobody knows whether the page is there."""


@dataclass(frozen=True)
class FetchedPage:
    address: str  # after redirects
    content_type: str  # in lower case, without its parameters
    charset: str | None
    content: bytes


def find_numbers(host: str, port: int) -> list[str]:
    return list(dict.fromkeys(str(entry[4][0]) for entry in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))


def find_own_number(number: str, port: int) -> str:
    """The number that this computer would use to talk to ``number``. Connecting a UDP socket sends nothing."""
    with socket.socket(socket.AF_INET6 if ":" in number else socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect((number, port))
        return str(probe.getsockname()[0])


def connect(number: str, port: int) -> socket.socket:
    return socket.create_connection((number, port), timeout=WAIT_S)


def is_public(number: str, port: int, own_number: FindOwnNumber) -> bool:
    ip = ipaddress.ip_address(number)
    if not ip.is_global or ip.is_multicast:
        return False
    try:
        own = ipaddress.ip_address(own_number(number, port))
    except OSError:
        return True  # no way leads there, so the connection fails too
    prefix = HOME_IPV6_PREFIX_BITS if ip.version == 6 else 32
    return ip not in ipaddress.ip_network(f"{own}/{prefix}", strict=False)


def _open(address: str, numbers: FindNumbers, own_number: FindOwnNumber, connect_to: Connect) -> http.client.HTTPResponse:
    try:
        parts = urlsplit(address)
        host, port = parts.hostname, parts.port
    except ValueError as error:
        raise PageRefused(f"{address} isn't a valid address: {error}.") from None
    if parts.scheme not in ("http", "https") or not host:
        raise PageRefused(f"{address} isn't a full web address.", "Give one that starts with https:// or http://.")
    port = port or (443 if parts.scheme == "https" else 80)
    try:
        found = numbers(host, port)
    except (OSError, UnicodeError) as error:
        raise PageUnreachable(f"The name {host} couldn't be looked up: {error}.") from None
    if not all(is_public(number, port, own_number) for number in found):
        raise PageRefused(f"{address} is on this computer or in the home network, and this command reads only the public internet.")

    link: socket.socket | None = None
    problem: OSError | None = None
    for number in found:
        try:
            link = connect_to(number, port)
            break
        except OSError as error:
            problem = error
    if link is None:
        raise PageUnreachable(f"{host} can't be reached: {problem}.")
    try:
        if parts.scheme == "https":
            connection: http.client.HTTPConnection = http.client.HTTPSConnection(host, port)
            connection.sock = link = ssl.create_default_context().wrap_socket(link, server_hostname=host)
        else:
            connection = http.client.HTTPConnection(host, port)
            connection.sock = link
        target = quote(parts.path or "/", safe="/%:@!$&'()*+,;=~-._") + (f"?{quote(parts.query, safe='/%:@!$&()*+,;=~-._?[]|')}" if parts.query else "")
        connection.request("GET", target, headers=REQUEST_HEADERS)
        return connection.getresponse()
    except (OSError, http.client.HTTPException) as error:
        link.close()
        raise PageUnreachable(f"{host} didn't answer as a web server should: {type(error).__name__}: {error}.") from None


def _read_content(response: http.client.HTTPResponse, address: str) -> bytes:
    too_long = PageRefused(f"{address} is longer than {MAX_BYTES // 1_000_000} MB, the most that this command reads.")
    content = bytearray()
    announced = response.length  # in bytes, or None; read1 gives no error when the connection closes before that
    ends_at = time.monotonic() + WHOLE_PAGE_S
    try:
        while piece := response.read1(65536):
            content += piece
            if len(content) > MAX_BYTES:
                raise too_long
            if time.monotonic() > ends_at:
                raise PageUnreachable(f"{address} hadn't arrived whole after {WHOLE_PAGE_S:.0f} seconds.")
        if announced is not None and len(content) < announced:
            raise PageUnreachable(f"{address} stopped before its end: {len(content)} of {announced} bytes came.")
        if response.headers.get("Content-Encoding", "").lower() in ("gzip", "x-gzip"):
            unpacker = zlib.decompressobj(zlib.MAX_WBITS | 16)
            packed = bytes(content)
            content = bytearray(unpacker.decompress(packed, MAX_BYTES))
            if unpacker.unconsumed_tail:
                raise too_long
            if packed and not unpacker.eof:
                raise PageUnreachable(f"{address} stopped before its end: its compressed text is cut off.")
    except (OSError, http.client.HTTPException, zlib.error) as error:
        raise PageUnreachable(f"{address} stopped before its end: {type(error).__name__}: {error}.") from None
    return bytes(content)


def fetch_page(address: str, *, numbers: FindNumbers = find_numbers, own_number: FindOwnNumber = find_own_number, connect_to: Connect = connect) -> FetchedPage:
    """Raises PageRefused or PageUnreachable."""
    for _ in range(MAX_REDIRECTS + 1):
        response = _open(address, numbers, own_number, connect_to)
        with response:
            if response.status in (301, 302, 303, 307, 308) and (target := response.headers.get("Location")):
                address = urljoin(address, target)
                continue
            if response.status == 429 or response.status >= 500:
                raise PageUnreachable(f"{address} answered {response.status} {response.reason}, so its server can't give the page now.")
            if response.status != 200:
                raise PageRefused(f"{address} answered {response.status} {response.reason}, so there is no page to read.")
            return FetchedPage(address, response.headers.get_content_type().lower(), response.headers.get_content_charset(), _read_content(response, address))
    raise PageRefused(f"{address} was reached after more than {MAX_REDIRECTS} redirects, so this command stopped.")


if __name__ == "__main__":
    sys.stderr.write("web_page_read: Run the command instead: uv run python -m nn.tools.web_page_read --help\n")
    sys.exit(2)
