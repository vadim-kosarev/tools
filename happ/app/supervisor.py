"""Ping all links, then keep the first one that really passes traffic.

A link chosen on the dashboard goes first until it stops working.
"""

import asyncio
import logging
import time

from probe import TrafficResult, check_traffic, http_traffic, ping_link, ping_through
from settings import Settings
from sources import SourcedLink, SourceLoader
from state import ActiveState, AppState, Event, LinkState
from xray import XrayError, XrayProcess

logger = logging.getLogger("happ.supervisor")

AUTO = ""


class Supervisor:
    def __init__(self, settings: Settings, state: AppState) -> None:
        self._settings = settings
        self._state = state
        self._loader = SourceLoader(settings)
        self._links: list[SourcedLink] = []
        self._loaded_at = 0.0
        self._wake = asyncio.Event()
        self._ping_slots = asyncio.Semaphore(settings.ping_concurrency)
        # Speed tests run one at a time, or they would measure each other.
        self._traffic_lock = asyncio.Lock()
        self._checks: set[asyncio.Task[None]] = set()
        state.pinned = self._loader.pinned()

    def _event(self, message: str, level: int = logging.INFO) -> None:
        logger.log(level, message)
        self._state.events.append(
            Event(at=time.time(), level=logging.getLevelName(level), message=message))

    def request(self, key: str | None) -> bool:
        """Dashboard command: a link key, or None to return to automatic selection."""
        if key is not None and key not in self._state.links:
            return False
        self._state.pending = key or AUTO
        self._wake.set()
        return True

    def check(self, key: str | None, kind: str) -> bool:
        """Dashboard command: ping or speed test one link; ping without a key pings all."""
        if key is None and kind == "ping":
            items = list(self._links)
        else:
            items = [item for item in self._links if item.link.key == key]
        for item in items:
            entry = self._state.links[item.link.key]
            if entry.measuring or (kind == "ping" and entry.pinging):
                continue
            if kind == "ping":
                entry.pinging = True
            else:
                entry.measuring = True
            task = asyncio.create_task(self._run_check(item, kind))
            self._checks.add(task)
            task.add_done_callback(self._checks.discard)
        return bool(items)

    async def _run_check(self, item: SourcedLink, kind: str) -> None:
        entry = self._state.links[item.link.key]
        try:
            if await self._ping(item) and kind == "traffic":
                await self._test_traffic(item)
        except Exception:
            logger.exception("check of %s failed", item.link.name)
        finally:
            entry.pinging = entry.measuring = False

    async def stop_checks(self) -> None:
        for task in self._checks:
            task.cancel()
        await asyncio.gather(*self._checks, return_exceptions=True)

    def _is_active(self, key: str) -> bool:
        return self._state.active is not None and self._state.active.key == key

    async def _ping(self, item: SourcedLink) -> bool:
        """Stage 1 for one link. True if enough URLs answered."""
        entry = self._state.links[item.link.key]
        entry.pinging = True
        try:
            async with self._ping_slots:
                result = await ping_link(item.link, self._settings)
        except (XrayError, ValueError, OSError) as error:
            entry.status, entry.error, entry.ping_ms = "invalid", str(error), None
            entry.pinged_at = time.time()
            return False
        finally:
            entry.pinging = False
        entry.ping_ms = result.latency_ms
        entry.ping_ok, entry.ping_total = result.ok, result.total
        entry.pinged_at = time.time()
        alive = result.ok >= self._settings.ping_min_ok
        entry.status, entry.error = ("alive" if alive else "dead"), ""
        if alive and entry.traffic_ok is False:
            # A ping alone does not clear a failed traffic test.
            entry.status, entry.error = "no traffic", "ping answers, data does not arrive"
        if not alive:
            # An old traffic result would look current next to a dead link.
            entry.traffic_ok = entry.traffic_kb = entry.speed_mbps = entry.traffic_at = None
            entry.traffic_method = ""
        if self._is_active(item.link.key):
            entry.status = "active"
        return alive

    def _take_request(self) -> str | None:
        key, self._state.pending = self._state.pending, None
        self._wake.clear()
        return key

    def _pin(self, key: str | None) -> None:
        self._state.pinned = key
        self._loader.pin(key)

    async def _idle(self, seconds: float) -> None:
        """Sleep that a dashboard command interrupts."""
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=seconds)
        except TimeoutError:
            pass

    async def _switch_to(self, key: str) -> SourcedLink | None:
        """Check the requested link and pin it if it works."""
        item = next((item for item in self._links if item.link.key == key), None)
        if item is None:
            self._event("the chosen link is gone from the subscription", logging.WARNING)
            return None
        self._event(f"checking the chosen link: {item.link.name}")
        if await self._ping(item) and await self._test_traffic(item):
            self._pin(key)
            return item
        self._event(f"not switched, {item.link.name} does not work", logging.WARNING)
        return None

    async def run(self) -> None:
        winner: SourcedLink | None = None
        while True:
            if winner is None:
                self._state.phase = "loading"
                await self.reload()
                self._state.phase = "ping"
                await self.ping_all()
                self._state.phase = "traffic"
                winner = await self.select()
            if winner is None:
                self._state.phase = "waiting"
                self._event("no working link, will retry", logging.WARNING)
                await self._idle(self._settings.rescan_delay)
                key = self._take_request()
                if key == AUTO:
                    self._pin(None)
                elif key:
                    winner = await self._switch_to(key)
                continue
            try:
                winner = await self._serve(winner)
            except XrayError as error:
                self._event(f"{winner.link.name}: {error}", logging.ERROR)
                winner = None
                await asyncio.sleep(5)

    async def check_all(self) -> None:
        """One-off diagnostics: ping and traffic test of every link."""
        await self.reload()
        await self.ping_all()
        for item in self._links:
            if self._state.links[item.link.key].status == "alive":
                await self._test_traffic(item)

    async def reload(self, proxy_url: str | None = None) -> None:
        sources, links = await self._loader.load(proxy_url)
        self._links = links
        self._loaded_at = time.monotonic()
        previous = self._state.links
        self._state.sources = sources
        self._state.links = {
            item.link.key: previous.get(item.link.key) or LinkState(
                key=item.link.key,
                name=item.link.name,
                server=f"{item.link.address}:{item.link.port}",
                transport=item.link.transport,
                source=item.source,
            )
            for item in links
        }
        self._event(f"loaded {len(links)} links from {len(sources)} sources")

    async def ping_all(self) -> None:
        """Stage 1: all links in parallel."""
        await asyncio.gather(*(self._ping(item) for item in self._links))
        alive_count = sum(entry.status in ("alive", "active") for entry in self._state.links.values())
        self._event(f"ping: {alive_count} of {len(self._links)} links answer")

    async def select(self) -> SourcedLink | None:
        """Stage 2: the pinned link, then list order; it has to answer and pass data."""
        pinned = self._state.pinned
        for item in sorted(self._links, key=lambda item: item.link.key != pinned):
            key = self._take_request()
            if key == AUTO:
                self._pin(None)
            elif key:
                chosen = await self._switch_to(key)
                if chosen:
                    return chosen
            if (self._state.links[item.link.key].status == "alive"
                    and await self._test_traffic(item)):
                if pinned and item.link.key != pinned:
                    self._pin(None)
                return item
        return None

    def _record_traffic(self, entry: LinkState, result: TrafficResult) -> None:
        entry.traffic_at = time.time()
        entry.traffic_ok = result.ok
        entry.traffic_kb = result.received_kb
        entry.speed_mbps = result.mbps
        entry.traffic_method = result.method

    async def _test_traffic(self, item: SourcedLink) -> bool:
        entry = self._state.links[item.link.key]
        entry.measuring = True
        try:
            async with self._traffic_lock:
                result = await check_traffic(item.link, self._settings)
        except (XrayError, ValueError, OSError) as error:
            entry.status, entry.error = "invalid", str(error)
            return False
        finally:
            entry.measuring = False
        self._record_traffic(entry, result)
        if not result.ok:
            entry.error = "ping answers, data does not arrive"
            if not self._is_active(item.link.key):
                entry.status = "no traffic"
        elif entry.status == "no traffic":
            entry.status, entry.error = "alive", ""
        self._event(f"{item.link.name}: {'traffic ok' if result.ok else 'no traffic'}, "
                    f"{result.received_kb} KB, {result.mbps} Mbit/s ({result.method})")
        return result.ok

    async def _serve(self, item: SourcedLink) -> SourcedLink | None:
        """Run the proxy until the link fails or another one is chosen.

        Returns the link to switch to, None means select again.
        """
        settings = self._settings
        entry = self._state.links[item.link.key]
        async with XrayProcess(item.link, settings.proxy_port, listen="0.0.0.0") as xray:
            entry.status = "active"
            active = ActiveState(key=entry.key, name=entry.name, since=time.time(),
                                 ping_ms=entry.ping_ms)
            self._state.active = active
            self._state.phase = "connected"
            self._event(f"connected: {item.link.name}")
            refresher = asyncio.create_task(self._refresh(xray.url))
            traffic_checked = time.monotonic()
            try:
                while active.failures < settings.health_failures:
                    await self._idle(settings.health_interval)
                    key = self._take_request()
                    if key == AUTO:
                        self._pin(None)
                        self._event("automatic selection requested")
                        return None
                    if key == item.link.key:
                        self._pin(key)
                        continue
                    if key:
                        chosen = await self._switch_to(key)
                        if chosen:
                            entry.status = "alive"
                            return chosen
                        continue
                    if not xray.alive:
                        self._event("xray process died", logging.ERROR)
                        return None
                    result = await ping_through(xray.url, settings)
                    healthy = result.ok >= settings.ping_min_ok
                    # A failed traffic check is repeated at the next ping.
                    if healthy and (active.failures or
                                    time.monotonic() - traffic_checked >= settings.traffic_interval):
                        traffic = await http_traffic(xray.url, settings, stop_at_minimum=True)
                        self._record_traffic(self._state.links.get(entry.key, entry), traffic)
                        healthy = traffic.ok
                        if healthy:
                            traffic_checked = time.monotonic()
                    active.checked_at = time.time()
                    active.ping_ms = result.latency_ms
                    active.failures = 0 if healthy else active.failures + 1
                self._event(f"lost connection: {item.link.name}", logging.WARNING)
                if self._state.pinned == item.link.key:
                    self._pin(None)
                return None
            finally:
                refresher.cancel()
                await asyncio.gather(refresher, return_exceptions=True)
                self._state.active = None

    async def _refresh(self, proxy_url: str) -> None:
        """Keep subscriptions and pings fresh without touching the active link."""
        while True:
            await asyncio.sleep(self._settings.ping_refresh)
            try:
                stale = time.monotonic() - self._loaded_at >= self._settings.subscription_refresh
                # A failed source is retried at once instead of waiting for the full period.
                if stale or any(source.error for source in self._state.sources):
                    await self.reload(proxy_url)
                await self.ping_all()
            except Exception:
                logger.exception("background refresh failed")
