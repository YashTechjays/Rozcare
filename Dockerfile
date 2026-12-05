# Single Cloud Run service: FastAPI (API, WebSocket calls, SSE) + the built React app.

# --- frontend build ---------------------------------------------------------------------------
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# --- backend runtime --------------------------------------------------------------------------
FROM python:3.12-slim AS app
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
WORKDIR /srv/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/app ./app
COPY --from=web /web/dist /srv/frontend
ENV FRONTEND_DIST=/srv/frontend STORE_BACKEND=firestore PORT=8080
RUN useradd --create-home rozcare
USER rozcare
EXPOSE 8080
CMD ["sh", "-c", "exec /srv/backend/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --ws-ping-interval 20 --proxy-headers --forwarded-allow-ips='*'"]
