"""In-process pub/sub feeding the console's Server-Sent Events stream (/api/events)."""

from __future__ import annotations

import asyncio
import itertools
import logging
from datetime import UTC, datetime
from typing import Any

log = logging.getLogger("rozcare.events")

QUEUE_SIZE = 500


class EventBus:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._ids = itertools.count(1)

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=QUEUE_SIZE)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    def publish(self, event_type: str, **data: Any) -> dict[str, Any]:
        event = {
            "id": next(self._ids),
            "type": event_type,
            "at": datetime.now(UTC).isoformat(),
            **data,
        }
        for queue in list(self._subscribers):
            if queue.full():  # a stalled console must not block calls; it refetches on reconnect
                log.warning("dropping event for a slow subscriber")
                continue
            queue.put_nowait(event)
        return event


bus = EventBus()
