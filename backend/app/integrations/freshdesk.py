"""Freshdesk REST API v2 client (tickets + notes), with retry and backoff.

Auth is HTTP basic with the API key as username and "X" as password.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from app.integrations.ticketing import (  # noqa: F401 - re-exported for callers and tests
    PRIORITY,
    STATUS_CLOSED,
    STATUS_OPEN,
    STATUS_PENDING,
    STATUS_RESOLVED,
    TicketingError,
)

log = logging.getLogger("rozcare.freshdesk")

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class FreshdeskError(TicketingError):
    pass


def normalize_domain(domain: str) -> str:
    domain = domain.strip().removeprefix("https://").removeprefix("http://").rstrip("/")
    return domain if "." in domain else f"{domain}.freshdesk.com"


class FreshdeskClient:
    provider = "Freshdesk"

    def __init__(
        self,
        domain: str,
        api_key: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        max_attempts: int = 3,
        backoff_s: float = 0.5,
        timeout_s: float = 10.0,
    ) -> None:
        self.domain = normalize_domain(domain) if domain else ""
        self._api_key = api_key
        self._transport = transport
        self._max_attempts = max_attempts
        self._backoff_s = backoff_s
        self._timeout_s = timeout_s

    @property
    def enabled(self) -> bool:
        return bool(self.domain and self._api_key)

    @property
    def label(self) -> str:
        return f"Freshdesk · {self.domain}" if self.enabled else "Freshdesk not configured"

    def ticket_url(self, ticket_id: int | None) -> str | None:
        if not (self.domain and ticket_id):
            return None
        return f"https://{self.domain}/a/tickets/{ticket_id}"

    async def create_ticket(
        self,
        *,
        subject: str,
        description_html: str,
        priority: int,
        tags: list[str],
        requester_name: str,
        requester_phone: str,
        status: int = STATUS_OPEN,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/v2/tickets",
            {
                "subject": subject,
                "description": description_html,
                "priority": priority,
                "status": status,
                "tags": tags,
                "name": requester_name,
                "phone": requester_phone,
            },
        )

    async def add_note(self, ticket_id: int, body_html: str, private: bool = True) -> dict:
        return await self._request(
            "POST", f"/api/v2/tickets/{ticket_id}/notes", {"body": body_html, "private": private}
        )

    async def update_ticket(self, ticket_id: int, **fields: Any) -> dict[str, Any]:
        return await self._request("PUT", f"/api/v2/tickets/{ticket_id}", fields)

    async def ticket_status(self, ticket_id: int) -> dict[str, Any]:
        ticket = await self._request("GET", f"/api/v2/tickets/{ticket_id}", None)
        status = ticket.get("status")
        names = {2: "Open", 3: "Pending", 4: "Resolved", 5: "Closed"}
        return {"status": names.get(status, str(status)), "closed": status in (4, 5)}

    async def _request(
        self, method: str, path: str, payload: dict[str, Any] | None
    ) -> dict[str, Any]:
        if not self.enabled:
            raise FreshdeskError("Freshdesk is not configured (FRESHDESK_DOMAIN / API key)")
        url = f"https://{self.domain}{path}"
        last_error = "no attempt made"
        async with httpx.AsyncClient(
            auth=(self._api_key, "X"), timeout=self._timeout_s, transport=self._transport
        ) as client:
            for attempt in range(1, self._max_attempts + 1):
                log.info("freshdesk -> %s %s attempt %d payload=%s", method, path, attempt, payload)
                try:
                    resp = await client.request(method, url, json=payload)
                except httpx.TransportError as exc:
                    last_error = f"{type(exc).__name__}: {exc}"
                    log.warning("freshdesk <- %s %s transport error: %s", method, path, last_error)
                else:
                    log.info(
                        "freshdesk <- %s %s HTTP %s body=%s",
                        method,
                        path,
                        resp.status_code,
                        resp.text[:2000],
                    )
                    if resp.status_code < 300:
                        return resp.json() if resp.content else {}
                    last_error = f"HTTP {resp.status_code}: {resp.text[:300]}"
                    if resp.status_code not in RETRYABLE_STATUS:
                        break  # a 4xx other than 429 will not succeed on retry
                if attempt < self._max_attempts:
                    delay = self._backoff_s * 2 ** (attempt - 1)
                    log.warning(
                        "freshdesk %s %s failed (%s); retry in %.1fs",
                        method,
                        path,
                        last_error,
                        delay,
                    )
                    await asyncio.sleep(delay)
        raise FreshdeskError(f"{method} {path} failed: {last_error}")
