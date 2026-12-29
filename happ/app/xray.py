"""Runs an Xray process for one VLESS link."""

import asyncio
import json
import logging
import os
import socket
import tempfile
from collections import deque
from typing import Any

from vless import VlessLink

logger = logging.getLogger("happ.xray")

START_TIMEOUT = 5.0


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class XrayError(RuntimeError):
    pass


class XrayProcess:
    """HTTP+SOCKS inbound on `port`, optional TCP forward through the tunnel."""

    def __init__(
        self,
        link: VlessLink,
        port: int,
        listen: str = "127.0.0.1",
        forward: tuple[int, str, int] | None = None,
    ) -> None:
        self.port = port
        self._config = self._build_config(link, port, listen, forward)
        self._process: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task[None] | None = None
        self._output: deque[str] = deque(maxlen=20)
        self._config_path = ""

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.returncode is None

    @staticmethod
    def _build_config(
        link: VlessLink, port: int, listen: str, forward: tuple[int, str, int] | None
    ) -> dict[str, Any]:
        inbounds: list[dict[str, Any]] = [{
            "tag": "proxy-in",
            "listen": listen,
            "port": port,
            "protocol": "mixed",
            "settings": {"udp": True},
        }]
        if forward:
            local_port, host, remote_port = forward
            inbounds.append({
                "tag": "forward-in",
                "listen": "127.0.0.1",
                "port": local_port,
                "protocol": "dokodemo-door",
                "settings": {"address": host, "port": remote_port, "network": "tcp"},
            })
        return {
            "log": {"loglevel": "warning"},
            "inbounds": inbounds,
            "outbounds": [link.to_outbound()],
        }

    async def __aenter__(self) -> "XrayProcess":
        handle, self._config_path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(handle, "w", encoding="utf-8") as config_file:
            json.dump(self._config, config_file)
        try:
            self._process = await asyncio.create_subprocess_exec(
                "xray", "run", "-c", self._config_path,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            )
            self._reader = asyncio.create_task(self._read_output())
            await self._wait_ready()
        except BaseException:
            await self.stop()
            raise
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.stop()

    async def _read_output(self) -> None:
        assert self._process and self._process.stdout
        async for raw in self._process.stdout:
            line = raw.decode("utf-8", "replace").rstrip()
            self._output.append(line)
            logger.debug(line)

    async def _wait_ready(self) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + START_TIMEOUT
        while loop.time() < deadline:
            if not self.alive:
                if self._reader:
                    await self._reader
                reason = self._output[-1] if self._output else "no output"
                raise XrayError(f"xray did not start: {reason[-300:]}")
            try:
                _, writer = await asyncio.open_connection("127.0.0.1", self.port)
            except OSError:
                await asyncio.sleep(0.05)
                continue
            writer.close()
            return
        raise XrayError("xray did not open the port in time")

    async def stop(self) -> None:
        if self._process and self._process.returncode is None:
            self._process.terminate()
            try:
                await asyncio.wait_for(self._process.wait(), timeout=5)
            except TimeoutError:
                self._process.kill()
                await self._process.wait()
        if self._reader:
            await self._reader
            self._reader = None
        if self._config_path:
            try:
                os.unlink(self._config_path)
            except FileNotFoundError:
                pass
            self._config_path = ""
