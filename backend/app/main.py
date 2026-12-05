"""FastAPI entrypoint: routes, CORS."""

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.adapters.web import router as web_call_router
from app.config import get_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

settings = get_settings()

app = FastAPI(title="RozCare", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(web_call_router)


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "live_model": settings.gemini_live_model}
