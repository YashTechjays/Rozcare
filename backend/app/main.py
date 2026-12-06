"""FastAPI entrypoint: routes, CORS, SSE, and (in the cloud) the built frontend."""

import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.adapters.twilio_stream import router as twilio_router
from app.adapters.web import router as web_call_router
from app.api import router as api_router
from app.background import spawn
from app.config import get_settings
from app.integrations import ticket_sync
from app.seed import seed_if_empty
from app.store import get_store

settings = get_settings()

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
logging.basicConfig(level=settings.log_level.upper(), format=LOG_FORMAT)
log = logging.getLogger("rozcare")
log_http = logging.getLogger("rozcare.http")


def _log_to_file() -> None:
    """Everything the console shows also goes to logs/backend.log (rotated at 10 MB)."""
    try:
        Path(settings.log_dir).mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            Path(settings.log_dir) / "backend.log", maxBytes=10_000_000, backupCount=5
        )
    except OSError:
        log.warning("cannot write %s/backend.log; logging to the console only", settings.log_dir)
        return
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    root = logging.getLogger()
    if not any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        root.addHandler(handler)
    # uvicorn's own loggers do not propagate to the root by default
    for name in ("uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        if handler not in logger.handlers:
            logger.addHandler(handler)


_log_to_file()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    if await seed_if_empty(get_store()):
        log.info("seeded the empty %s store with synthetic elders", settings.store_backend)
    pull = None
    client = ticket_sync.get_ticket_client()
    if settings.crm_pull_interval_s > 0 and client.enabled:
        pull = spawn(
            ticket_sync.pull_loop(get_store(), client, settings.crm_pull_interval_s), "crm-pull"
        )
    yield
    if pull is not None:
        pull.cancel()


app = FastAPI(title="RozCare", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(api_router)
app.include_router(twilio_router)

MAX_LOGGED_BODY = 2000


@app.middleware("http")
async def log_requests(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Log every API request: method, path, status, duration, and the body of writes."""
    if not request.url.path.startswith("/api/") or request.url.path == "/api/events":
        return await call_next(request)  # static files, and the never-ending SSE stream
    started = time.perf_counter()
    body = ""
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        body = (await request.body()).decode("utf-8", "replace")[:MAX_LOGGED_BODY]
    try:
        response = await call_next(request)
    except Exception:
        log_http.exception("%s %s failed body=%s", request.method, request.url.path, body)
        raise
    ms = (time.perf_counter() - started) * 1000
    log_http.info(
        "%s %s%s -> %s in %.0f ms%s",
        request.method,
        request.url.path,
        f"?{request.url.query}" if request.url.query else "",
        response.status_code,
        ms,
        f" body={body}" if body else "",
    )
    return response


app.include_router(web_call_router)


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "live_model": settings.gemini_live_model}


# Single-service deploy: serve the built React app; unknown paths fall back to index.html.
if settings.frontend_dist and (dist := Path(settings.frontend_dist)).is_dir():
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")
    app.mount("/worklets", StaticFiles(directory=dist / "worklets"), name="worklets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        if path.startswith(("api/", "ws/")):
            raise HTTPException(404, "not found")
        file = dist / path
        if path and file.is_file() and dist in file.resolve().parents:
            return FileResponse(file)
        return FileResponse(dist / "index.html")
