"""Reads the links file and downloads subscriptions, with a disk cache fallback."""

import logging
import time
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from pydantic import BaseModel
from tinydb import Query, TinyDB

from settings import Settings
from state import SourceState
from vless import VlessLink, decode_subscription, parse_vless

logger = logging.getLogger("happ.sources")

MAX_SUBSCRIPTION_BYTES = 5_000_000


class SourcedLink(BaseModel):
    link: VlessLink
    source: str


class SourceLoader:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        Path(settings.state_file).parent.mkdir(parents=True, exist_ok=True)
        self._cache = TinyDB(settings.state_file)

    def pinned(self) -> str | None:
        rows = self._cache.table("choice").all()
        return rows[0]["key"] if rows else None

    def pin(self, key: str | None) -> None:
        table = self._cache.table("choice")
        table.truncate()
        if key:
            table.insert({"key": key})

    async def load(self, proxy_url: str | None) -> tuple[list[SourceState], list[SourcedLink]]:
        """Read all sources. proxy_url is a second way to reach a blocked subscription."""
        entries = self._read_entries()
        sources: list[SourceState] = []
        links: dict[str, SourcedLink] = {}

        # File order is the priority order, so entries are processed one by one.
        direct: SourceState | None = None
        subscriptions = 0
        for entry in entries:
            if entry.startswith("vless://"):
                if direct is None:
                    direct = SourceState(label="links file", kind="direct", updated_at=time.time())
                    sources.append(direct)
                self._collect([entry], direct, links)
            elif entry.startswith(("http://", "https://")):
                subscriptions += 1
                state = SourceState(label=f"#{subscriptions} {urlsplit(entry).hostname}",
                                    kind="subscription")
                self._collect(await self._fetch(entry, state, proxy_url), state, links)
                sources.append(state)

        return sources, list(links.values())

    def _read_entries(self) -> list[str]:
        try:
            text = Path(self._settings.links_file).read_text(encoding="utf-8-sig")
        except OSError as error:
            logger.error("cannot read links file: %s", error)
            return []
        return [line.strip() for line in text.splitlines()
                if line.strip() and not line.strip().startswith("#")]

    def _collect(self, lines: list[str], state: SourceState,
                 links: dict[str, SourcedLink]) -> None:
        for line in lines:
            try:
                link = parse_vless(line)
            except ValueError:
                state.skipped += 1
                continue
            state.links += 1
            links.setdefault(link.key, SourcedLink(link=link, source=state.label))

    async def _fetch(self, url: str, state: SourceState, proxy_url: str | None) -> list[str]:
        routes = [None] + ([proxy_url] if proxy_url else [])
        for proxy in routes:
            try:
                lines = await self._download(url, proxy)
            except (aiohttp.ClientError, TimeoutError, ValueError) as error:
                # The message of aiohttp errors contains the URL with its token.
                status = getattr(error, "status", "")
                reason = getattr(getattr(error, "certificate_error", None), "verify_message", "")
                state.error = f"{type(error).__name__} {status or reason}".strip()
                logger.warning("subscription %s failed: %s", state.label, state.error)
                continue
            state.error = ""
            state.updated_at = time.time()
            self._cache.upsert({"url": url, "lines": lines, "at": state.updated_at},
                               Query().url == url)
            return lines

        cached = self._cache.get(Query().url == url)
        if cached:
            state.updated_at = cached["at"]
            state.error = f"{state.error}, using cache"
            return cached["lines"]
        return []

    async def _download(self, url: str, proxy: str | None) -> list[str]:
        headers = {"User-Agent": self._settings.user_agent}
        if self._settings.hwid:
            headers["x-hwid"] = self._settings.hwid
        timeout = aiohttp.ClientTimeout(total=self._settings.subscription_timeout)
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            async with session.get(url, proxy=proxy) as response:
                response.raise_for_status()
                body = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    body.extend(chunk)
                    if len(body) > MAX_SUBSCRIPTION_BYTES:
                        raise ValueError("subscription is too large")
        lines = decode_subscription(body.decode("utf-8"))
        if not any(line.startswith("vless://") for line in lines):
            raise ValueError("no vless links in the subscription")
        return lines
