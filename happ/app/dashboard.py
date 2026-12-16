"""One page dashboard: GET /, GET /api/state, POST /api/select, POST /api/check, GET /healthz."""

from collections.abc import Callable
from pathlib import Path
from typing import Literal, TypeVar

from aiohttp import web
from pydantic import BaseModel, ValidationError

from state import AppState

PAGE = Path(__file__).with_name("dashboard.html")


class SelectRequest(BaseModel):
    key: str | None


class CheckRequest(BaseModel):
    key: str | None
    kind: Literal["ping", "traffic"]


Body = TypeVar("Body", bound=BaseModel)


async def _read(request: web.Request, model: type[Body]) -> Body:
    # Only JSON: a foreign web page cannot send it without a CORS preflight.
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    try:
        return model.model_validate_json(await request.read())
    except ValidationError as error:
        raise web.HTTPBadRequest() from error


async def start_dashboard(state: AppState, port: int,
                          select: Callable[[str | None], bool],
                          check: Callable[[str | None, str], bool]) -> web.AppRunner:
    async def page(_: web.Request) -> web.FileResponse:
        return web.FileResponse(PAGE)

    async def api_state(_: web.Request) -> web.Response:
        return web.Response(text=state.snapshot().model_dump_json(),
                            content_type="application/json")

    async def choose(request: web.Request) -> web.Response:
        body = await _read(request, SelectRequest)
        return web.Response(status=202 if select(body.key) else 404)

    async def test(request: web.Request) -> web.Response:
        body = await _read(request, CheckRequest)
        return web.Response(status=202 if check(body.key, body.kind) else 404)

    async def health(_: web.Request) -> web.Response:
        connected = state.active is not None
        return web.Response(text=state.phase, status=200 if connected else 503)

    app = web.Application()
    app.router.add_get("/", page)
    app.router.add_get("/api/state", api_state)
    app.router.add_get("/healthz", health)
    app.router.add_post("/api/select", choose)
    app.router.add_post("/api/check", test)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()
    return runner
