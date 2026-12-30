"""An HTTPS proxy on a Unix socket that lets a jail without network reach only the hosts of its model.

Usage: python model_proxy.py SOCKET HOST...   A HOST also stands for its subdomains. jailed_run starts it, and stops it at the end.
"""

from __future__ import annotations

import asyncio
import sys


async def pass_on(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except OSError:
        pass  # one side hung up
    finally:
        writer.close()


async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, hosts: list[str]) -> None:
    try:
        method, target, _ = (await reader.readuntil(b"\r\n\r\n")).split(b"\r\n")[0].decode().split(" ")
        host, _, port = target.rpartition(":")
        if method != "CONNECT" or port != "443" or not any(host == allowed or host.endswith(f".{allowed}") for allowed in hosts):
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            writer.close()
            return
        model_reader, model_writer = await asyncio.open_connection(host, 443)
        writer.write(b"HTTP/1.1 200 OK\r\n\r\n")
        await writer.drain()
        await asyncio.gather(pass_on(reader, model_writer), pass_on(model_reader, writer))
    except (OSError, ValueError, asyncio.IncompleteReadError):
        writer.close()


async def serve(socket: str, hosts: list[str]) -> None:
    async with await asyncio.start_unix_server(lambda reader, writer: answer(reader, writer, hosts), socket):
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(serve(sys.argv[1], sys.argv[2:]))
