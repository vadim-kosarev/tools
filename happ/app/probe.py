"""Stage 1: ping through the tunnel. Stage 2: check that real data gets through."""

import asyncio
import json
import logging
import time

import aiohttp
from pydantic import BaseModel

from settings import Settings
from vless import VlessLink
from xray import XrayProcess, free_port

logger = logging.getLogger("happ.probe")


class PingResult(BaseModel):
    ok: int
    total: int
    latency_ms: int | None = None


class TrafficResult(BaseModel):
    ok: bool
    received_kb: int
    mbps: float
    method: str


async def _ping_one(session: aiohttp.ClientSession, url: str, proxy: str) -> int | None:
    started = time.monotonic()
    try:
        async with session.get(url, proxy=proxy, allow_redirects=False) as response:
            if response.status >= 400:
                return None
    except (aiohttp.ClientError, TimeoutError):
        return None
    return int((time.monotonic() - started) * 1000)


async def ping_through(proxy_url: str, settings: Settings) -> PingResult:
    urls = settings.ping_url_list
    timeout = aiohttp.ClientTimeout(total=settings.ping_timeout)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        latencies = await asyncio.gather(*(_ping_one(session, url, proxy_url) for url in urls))
    answered = [latency for latency in latencies if latency is not None]
    return PingResult(ok=len(answered), total=len(urls), latency_ms=min(answered, default=None))


async def ping_link(link: VlessLink, settings: Settings) -> PingResult:
    async with XrayProcess(link, free_port()) as xray:
        return await ping_through(xray.url, settings)


def _result(received: int, seconds: float, method: str, settings: Settings) -> TrafficResult:
    return TrafficResult(
        ok=received >= settings.traffic_min_kb * 1024,
        received_kb=received // 1024,
        mbps=round(received * 8 / max(seconds, 0.001) / 1e6, 1),
        method=method,
    )


async def _iperf(port: int, settings: Settings) -> TrafficResult | None:
    """iperf3 -R through the forwarded port, None if the test itself failed."""
    process = await asyncio.create_subprocess_exec(
        "iperf3", "-c", "127.0.0.1", "-p", str(port), "-R", "-J",
        "-t", str(settings.traffic_seconds), "--connect-timeout", "5000",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(),
                                           timeout=settings.traffic_seconds + 15)
        report = json.loads(output)
        if "error" in report:
            logger.info("iperf3: %s", report["error"])
            return None
        received = report["end"]["sum_received"]
        return _result(received["bytes"], received["seconds"], "iperf3", settings)
    except (TimeoutError, ValueError, KeyError) as error:
        logger.info("iperf3 failed: %s", type(error).__name__)
        return None
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def http_traffic(proxy_url: str, settings: Settings,
                       stop_at_minimum: bool = False) -> TrafficResult:
    """Download through the proxy and count the bytes that arrived."""
    received = 0
    started = time.monotonic()
    timeout = aiohttp.ClientTimeout(total=settings.traffic_seconds + 10, sock_read=8)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(settings.traffic_url, proxy=proxy_url) as response:
                response.raise_for_status()
                started = time.monotonic()
                async for chunk in response.content.iter_chunked(65536):
                    received += len(chunk)
                    if stop_at_minimum and received >= settings.traffic_min_kb * 1024:
                        break
                    if time.monotonic() - started >= settings.traffic_seconds:
                        break
    except (aiohttp.ClientError, TimeoutError) as error:
        logger.info("traffic download failed: %s", type(error).__name__)
    return _result(received, time.monotonic() - started, "http", settings)


async def check_traffic(link: VlessLink, settings: Settings) -> TrafficResult:
    """iperf3 first; plain HTTP when the server is busy, unreachable or got nothing."""
    forward = None
    if settings.iperf_server:
        forward = (free_port(), settings.iperf_server, settings.iperf_port)
    async with XrayProcess(link, free_port(), forward=forward) as xray:
        if forward:
            result = await _iperf(forward[0], settings)
            if result and result.ok:
                return result
        return await http_traffic(xray.url, settings)
