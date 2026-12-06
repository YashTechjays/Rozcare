"""What the ticket sync needs from a helpdesk / CRM client (Freshdesk or Salesforce).

Priorities and statuses use Freshdesk's numeric scale as the shared vocabulary; each client maps
them to its own values (Salesforce: priority High/Medium/Low, Case status New/Working/...).
"""

from __future__ import annotations

from typing import Any, Protocol

PRIORITY = {"low": 1, "medium": 2, "amber": 3, "red": 4}  # 3 = high, 4 = urgent
STATUS_OPEN, STATUS_PENDING, STATUS_RESOLVED, STATUS_CLOSED = 2, 3, 4, 5


class TicketingError(RuntimeError):
    """A helpdesk / CRM call failed after its retries."""


class TicketClient(Protocol):
    provider: str  # display name, e.g. "Salesforce"

    @property
    def enabled(self) -> bool: ...

    @property
    def label(self) -> str: ...  # e.g. "Salesforce · acme.my.salesforce.com"

    def ticket_url(self, ticket_id: Any) -> str | None: ...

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
    ) -> dict[str, Any]: ...  # {"id": ..., "number": display number or None}

    async def add_note(self, ticket_id: Any, body_html: str, private: bool = True) -> dict: ...

    async def update_ticket(self, ticket_id: Any, **fields: Any) -> dict[str, Any]: ...

    async def ticket_status(self, ticket_id: Any) -> dict[str, Any]: ...  # {"status", "closed"}
