"""Data access layer (collections from CLAUDE.md §7).

Two interchangeable backends:
- ``FirestoreBackend``: Firestore Native mode, used in the cloud.
- ``MemoryBackend``: in-process dicts, optionally persisted to a JSON file. Used for local dev
  without GCP and in tests.

Queries are equality filters only, and sorting happens in Python, so Firestore needs no composite
indexes. Data volumes in this prototype are tiny.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import uuid
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from app.config import Settings, get_settings

log = logging.getLogger("rozcare.store")

Doc = dict[str, Any]


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


class Backend(Protocol):
    async def put(self, coll: str, doc_id: str, data: Doc) -> None: ...
    async def get(self, coll: str, doc_id: str) -> Doc | None: ...
    async def update(self, coll: str, doc_id: str, fields: Doc) -> None: ...
    async def query(self, coll: str, **equals: Any) -> list[Doc]: ...


class MemoryBackend:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._data: dict[str, dict[str, Doc]] = {}
        self._lock = asyncio.Lock()
        if path and path.exists():
            self._data = json.loads(path.read_text(encoding="utf-8"))

    async def put(self, coll: str, doc_id: str, data: Doc) -> None:
        async with self._lock:
            self._data.setdefault(coll, {})[doc_id] = copy.deepcopy(data)
            self._save()

    async def get(self, coll: str, doc_id: str) -> Doc | None:
        doc = self._data.get(coll, {}).get(doc_id)
        return copy.deepcopy(doc) if doc is not None else None

    async def update(self, coll: str, doc_id: str, fields: Doc) -> None:
        async with self._lock:
            doc = self._data.get(coll, {}).get(doc_id)
            if doc is None:
                raise KeyError(f"{coll}/{doc_id} not found")
            doc.update(copy.deepcopy(fields))
            self._save()

    async def query(self, coll: str, **equals: Any) -> list[Doc]:
        docs = self._data.get(coll, {}).values()
        return [copy.deepcopy(d) for d in docs if all(d.get(k) == v for k, v in equals.items())]

    def _save(self) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self._path)


class FirestoreBackend:
    def __init__(self, project: str | None, database: str) -> None:
        from google.cloud import firestore  # imported lazily: not needed for memory mode

        self._client = firestore.AsyncClient(project=project or None, database=database)

    async def put(self, coll: str, doc_id: str, data: Doc) -> None:
        await self._client.collection(coll).document(doc_id).set(data)

    async def get(self, coll: str, doc_id: str) -> Doc | None:
        snap = await self._client.collection(coll).document(doc_id).get()
        return snap.to_dict() if snap.exists else None

    async def update(self, coll: str, doc_id: str, fields: Doc) -> None:
        await self._client.collection(coll).document(doc_id).update(fields)

    async def query(self, coll: str, **equals: Any) -> list[Doc]:
        from google.cloud.firestore_v1 import FieldFilter

        q: Any = self._client.collection(coll)
        for key, value in equals.items():
            q = q.where(filter=FieldFilter(key, "==", value))
        return [snap.to_dict() async for snap in q.stream()]


class Store:
    """Domain-level access. Every document carries its own ``id``."""

    def __init__(self, backend: Backend) -> None:
        self.db = backend

    # --- generic ------------------------------------------------------------------------------

    async def _create(self, coll: str, prefix: str, data: Doc) -> Doc:
        doc = {"id": data.get("id") or new_id(prefix), **data}
        await self.db.put(coll, doc["id"], doc)
        return doc

    async def _update(self, coll: str, doc_id: str, **fields: Any) -> Doc:
        await self.db.update(coll, doc_id, fields)
        doc = await self.db.get(coll, doc_id)
        assert doc is not None
        return doc

    # --- elders & care managers ---------------------------------------------------------------

    async def list_elders(self) -> list[Doc]:
        return sorted(await self.db.query("elders"), key=lambda e: e["name"])

    async def get_elder(self, elder_id: str) -> Doc | None:
        return await self.db.get("elders", elder_id)

    async def put_elder(self, elder: Doc) -> None:
        await self.db.put("elders", elder["id"], elder)

    async def get_care_manager(self) -> Doc | None:
        managers = await self.db.query("care_managers")
        return managers[0] if managers else None

    async def put_care_manager(self, manager: Doc) -> None:
        await self.db.put("care_managers", manager["id"], manager)

    # --- calls --------------------------------------------------------------------------------

    async def create_call(self, elder_id: str, channel: str, language: str) -> Doc:
        return await self._create(
            "calls",
            "call",
            {
                "elder_id": elder_id,
                "channel": channel,
                "language": language,
                "status": "ringing",
                "started_at": now_iso(),
                "ended_at": None,
                "turns": [],
                "latency_ms": [],
                "latency_turns": [],
                "quality": None,
                "cost_inr": None,
                "summary": None,
            },
        )

    async def get_call(self, call_id: str) -> Doc | None:
        return await self.db.get("calls", call_id)

    async def update_call(self, call_id: str, **fields: Any) -> Doc:
        return await self._update("calls", call_id, **fields)

    async def list_calls(self, elder_id: str | None = None) -> list[Doc]:
        calls = await (
            self.db.query("calls", elder_id=elder_id) if elder_id else self.db.query("calls")
        )
        return sorted(calls, key=lambda c: c["started_at"], reverse=True)

    # --- care log -----------------------------------------------------------------------------

    async def add_care_log(
        self, elder_id: str, call_id: str, kind: str, value: Doc, at: str | None = None
    ) -> Doc:
        return await self._create(
            "care_log",
            "log",
            {
                "elder_id": elder_id,
                "call_id": call_id,
                "type": kind,
                "value": value,
                "at": at or now_iso(),
                "confirmed": True,
                "undone": False,
            },
        )

    async def list_care_log(self, elder_id: str) -> list[Doc]:
        return sorted(await self.db.query("care_log", elder_id=elder_id), key=lambda e: e["at"])

    async def care_log_for_call(self, call_id: str) -> list[Doc]:
        return sorted(await self.db.query("care_log", call_id=call_id), key=lambda e: e["at"])

    async def update_care_log(self, entry_id: str, **fields: Any) -> Doc:
        return await self._update("care_log", entry_id, **fields)

    # --- alerts & visits ----------------------------------------------------------------------

    async def create_alert(self, data: Doc) -> Doc:
        return await self._create(
            "alerts",
            "alert",
            {
                "state": "open",
                "freshdesk_ticket_id": None,
                "sync_status": "pending",
                "created_at": now_iso(),
                **data,
            },
        )

    async def get_alert(self, alert_id: str) -> Doc | None:
        return await self.db.get("alerts", alert_id)

    async def update_alert(self, alert_id: str, **fields: Any) -> Doc:
        return await self._update("alerts", alert_id, **fields)

    async def list_alerts(self, **equals: Any) -> list[Doc]:
        alerts = await self.db.query("alerts", **equals)
        return sorted(alerts, key=lambda a: a["created_at"], reverse=True)

    async def create_visit(self, data: Doc) -> Doc:
        return await self._create(
            "visits",
            "visit",
            {
                "state": "pending_approval",
                "approved_by": None,
                "approved_at": None,
                "created_at": now_iso(),
                **data,
            },
        )

    async def get_visit(self, visit_id: str) -> Doc | None:
        return await self.db.get("visits", visit_id)

    async def update_visit(self, visit_id: str, **fields: Any) -> Doc:
        return await self._update("visits", visit_id, **fields)

    async def list_visits(self, **equals: Any) -> list[Doc]:
        visits = await self.db.query("visits", **equals)
        return sorted(visits, key=lambda v: v["created_at"], reverse=True)

    # --- notifications & audit ----------------------------------------------------------------

    async def add_notification(self, data: Doc) -> Doc:
        return await self._create("notifications", "notif", {"sent_at": now_iso(), **data})

    async def list_notifications(self, **equals: Any) -> list[Doc]:
        notes = await self.db.query("notifications", **equals)
        return sorted(notes, key=lambda n: n["sent_at"])

    async def add_audit(self, data: Doc) -> Doc:
        return await self._create("audit", "audit", {"at": now_iso(), **data})

    async def list_audit(self, call_id: str) -> list[Doc]:
        return sorted(await self.db.query("audit", call_id=call_id), key=lambda a: a["at"])

    # --- scripted test runs (P1 test page) ----------------------------------------------------

    async def list_test_runs(self) -> list[Doc]:
        return await self.db.query("test_runs")

    async def put_test_run(self, run: Doc) -> None:
        await self.db.put("test_runs", run["id"], run)


def make_store(settings: Settings) -> Store:
    if settings.store_backend == "firestore":
        project = settings.google_cloud_project or None
        return Store(FirestoreBackend(project, settings.firestore_database))
    if settings.store_backend == "memory":
        return Store(MemoryBackend(Path(settings.data_dir) / "store.json"))
    raise ValueError(
        f"STORE_BACKEND must be 'firestore' or 'memory', not {settings.store_backend!r}"
    )


@lru_cache
def get_store() -> Store:
    return make_store(get_settings())
