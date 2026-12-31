import asyncio
import contextlib
import importlib.util
import io
import unittest
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / "local" / "gateway.py"
spec = importlib.util.spec_from_file_location("gateway", PATH)
gateway = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gateway)


class GatewayTest(unittest.IsolatedAsyncioTestCase):
    async def forward(self, upstream_port: int) -> int:
        server = await gateway.serve(0, "127.0.0.1", upstream_port, bind="127.0.0.1")
        self.addCleanup(server.close)
        return server.sockets[0].getsockname()[1]

    async def test_bytes_go_both_ways_and_half_close_is_passed_on(self) -> None:
        async def echo(reader, writer):
            writer.write(b"got " + await reader.read())  # answers after the client's EOF
            await writer.drain()
            writer.close()

        upstream = await asyncio.start_server(echo, "127.0.0.1", 0)
        self.addCleanup(upstream.close)
        port = await self.forward(upstream.sockets[0].getsockname()[1])
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        payload = b"x" * 300_000
        writer.write(payload)
        writer.write_eof()
        self.assertEqual(await asyncio.wait_for(reader.read(), 5), b"got " + payload)
        writer.close()

    async def test_unreachable_target_closes_the_connection(self) -> None:
        closed = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
        dead_port = closed.sockets[0].getsockname()[1]
        closed.close()
        await closed.wait_closed()
        port = await self.forward(dead_port)
        with contextlib.redirect_stdout(io.StringIO()):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            self.assertEqual(await asyncio.wait_for(reader.read(), 5), b"")
        writer.close()

    def test_parse_forwards(self) -> None:
        self.assertEqual(
            gateway.parse_forwards("8929:gitlab:8929, 8000:host.docker.internal:8000"),
            [(8929, "gitlab", 8929), (8000, "host.docker.internal", 8000)],
        )
        with self.assertRaises(ValueError):
            gateway.parse_forwards("")


if __name__ == "__main__":
    unittest.main()
