"""Every test gets a fresh, file-backed memory store in a temp dir and no Freshdesk.

Environment variables override any developer .env, so tests never touch real services.
"""

import pytest

from app import background, calls
from app.config import get_settings
from app.integrations import ticket_sync
from app.seed import seed
from app.store import get_store


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STORE_BACKEND", "memory")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FRESHDESK_DOMAIN", "")
    monkeypatch.setenv("FRESHDESK_API_KEY", "")
    monkeypatch.setenv("GEMINI_TEXT_MODEL", "")
    for cached in (get_settings, get_store, ticket_sync.get_freshdesk):
        cached.cache_clear()
    calls.ACTIVE.clear()
    yield
    for cached in (get_settings, get_store, ticket_sync.get_freshdesk):
        cached.cache_clear()


@pytest.fixture
async def seeded_store():
    store = get_store()
    await seed(store)
    yield store
    await background.drain()
