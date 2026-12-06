"""Every test gets a fresh, file-backed memory store in a temp dir and no Freshdesk/Salesforce.

Environment variables override any developer .env, so tests never touch real services.
"""

import os
import tempfile

# Before any app import: app.main opens backend.log at import time, so keep it out of the repo.
os.environ["LOG_DIR"] = tempfile.mkdtemp(prefix="rozcare-test-logs-")

import pytest  # noqa: E402

from app import background, calls  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.integrations import ticket_sync  # noqa: E402
from app.seed import seed  # noqa: E402
from app.store import get_store  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STORE_BACKEND", "memory")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("FRESHDESK_DOMAIN", "")
    monkeypatch.setenv("FRESHDESK_API_KEY", "")
    monkeypatch.setenv("TICKETING_PROVIDER", "")
    monkeypatch.setenv("SALESFORCE_INSTANCE_URL", "")
    monkeypatch.setenv("SALESFORCE_CLIENT_ID", "")
    monkeypatch.setenv("SALESFORCE_CLIENT_SECRET", "")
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
