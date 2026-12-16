"""In-memory state shown on the dashboard. Never holds secrets."""

import time
from collections import deque

from pydantic import BaseModel


class SourceState(BaseModel):
    label: str
    kind: str
    links: int = 0
    skipped: int = 0
    updated_at: float | None = None
    error: str = ""


class LinkState(BaseModel):
    key: str
    name: str
    server: str
    transport: str
    source: str
    status: str = "new"
    ping_ms: int | None = None
    ping_ok: int = 0
    ping_total: int = 0
    pinged_at: float | None = None
    traffic_ok: bool | None = None
    traffic_kb: int | None = None
    speed_mbps: float | None = None
    traffic_method: str = ""
    traffic_at: float | None = None
    error: str = ""
    pinging: bool = False
    measuring: bool = False


class ActiveState(BaseModel):
    key: str
    name: str
    since: float
    ping_ms: int | None = None
    failures: int = 0
    checked_at: float | None = None


class Event(BaseModel):
    at: float
    level: str
    message: str


class Snapshot(BaseModel):
    phase: str
    started_at: float
    now: float
    public_proxy: str
    active: ActiveState | None
    pinned: str | None
    pending: str | None
    sources: list[SourceState]
    links: list[LinkState]
    events: list[Event]


class AppState:
    def __init__(self, public_proxy: str) -> None:
        self.public_proxy = public_proxy
        self.started_at = time.time()
        self.phase = "starting"
        self.active: ActiveState | None = None
        self.pinned: str | None = None
        self.pending: str | None = None
        self.sources: list[SourceState] = []
        self.links: dict[str, LinkState] = {}
        self.events: deque[Event] = deque(maxlen=200)

    def snapshot(self) -> Snapshot:
        return Snapshot(
            phase=self.phase,
            started_at=self.started_at,
            now=time.time(),
            public_proxy=self.public_proxy,
            active=self.active,
            pinned=self.pinned,
            pending=self.pending,
            sources=self.sources,
            links=list(self.links.values()),
            events=list(self.events)[::-1],
        )
