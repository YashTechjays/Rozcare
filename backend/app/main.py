"""FastAPI entrypoint: routes, CORS, SSE, and (in the cloud) the built frontend."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.adapters.web import router as web_call_router
from app.api import router as api_router
from app.config import get_settings
from app.seed import seed_if_empty
from app.store import get_store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("rozcare")

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    if await seed_if_empty(get_store()):
        log.info("seeded the empty %s store with synthetic elders", settings.store_backend)
    yield


app = FastAPI(title="RozCare", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(api_router)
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
