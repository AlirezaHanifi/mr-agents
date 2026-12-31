"""A tiny TCP forwarder: the only door between the internal network and outside.

GATEWAY_FORWARDS lists what it forwards, as listen_port:host:port, comma separated.
It can reach those targets and nothing else on anyone's behalf: it is not a proxy.
"""

from __future__ import annotations

import asyncio
import os
import signal


def parse_forwards(text: str) -> list[tuple[int, str, int]]:
    forwards = []
    for item in filter(None, (part.strip() for part in text.split(","))):
        listen, host, port = item.split(":")
        forwards.append((int(listen), host, int(port)))
    if not forwards:
        raise ValueError("GATEWAY_FORWARDS is empty")
    return forwards


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()  # pass the half close on; the answer may still be coming


async def serve(listen: int, host: str, port: int, bind: str = "0.0.0.0") -> asyncio.Server:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        upstream = None
        try:
            upstream_reader, upstream = await asyncio.open_connection(host, port)
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(_pipe(reader, upstream))
                tasks.create_task(_pipe(upstream_reader, writer))
        except* OSError as errors:
            print(f"{listen} -> {host}:{port}: {errors.exceptions[0]}", flush=True)
        finally:
            writer.close()
            if upstream is not None:
                upstream.close()

    return await asyncio.start_server(handle, bind, listen)


async def main() -> None:
    forwards = parse_forwards(os.environ.get("GATEWAY_FORWARDS", ""))
    servers = [await serve(*forward) for forward in forwards]
    for listen, host, port in forwards:
        print(f"forwarding :{listen} -> {host}:{port}", flush=True)
    stop = asyncio.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(signum, stop.set)
    await stop.wait()
    for server in servers:
        server.close()


if __name__ == "__main__":
    asyncio.run(main())
