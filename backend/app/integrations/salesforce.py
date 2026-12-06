"""Salesforce client: RozCare alerts become Cases, updates become internal Case comments.

Auth is the OAuth 2.0 client-credentials flow of a Connected App (client id + secret, with a
run-as user set on the app): no user password is stored. The access token is cached and fetched
again once on a 401. Requests retry with backoff on 429 / 5xx / transport errors.

Mapping from the shared (Freshdesk-scale) vocabulary in ``ticketing.py``:
- priority 4 (red) -> High, 3 (amber) -> Medium, else Low
- status open -> Working (a new Case starts as New), pending -> Escalated (waiting for the care
  manager's decision), resolved / closed -> Closed
- tags and the elder's name/phone go into the description and SuppliedName / SuppliedPhone.
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
from typing import Any

import httpx

from app.integrations.ticketing import (
    STATUS_CLOSED,
    STATUS_OPEN,
    STATUS_PENDING,
    STATUS_RESOLVED,
    TicketingError,
)

log = logging.getLogger("rozcare.salesforce")

API_VERSION = "v62.0"
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
PRIORITY = {4: "High", 3: "Medium", 2: "Low", 1: "Low"}
STATUS = {
    STATUS_OPEN: "Working",
    STATUS_PENDING: "Escalated",
    STATUS_RESOLVED: "Closed",
    STATUS_CLOSED: "Closed",
}
COMMENT_MAX = 4000  # CaseComment.CommentBody limit


class SalesforceError(TicketingError):
    pass


def html_to_text(body: str) -> str:
    """Case Description and CaseComment are plain text: keep the structure, drop the tags."""
    text = re.sub(r"(?i)<li[^>]*>", "\n- ", body)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</ul>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


class SalesforceClient:
    provider = "Salesforce"

    def __init__(
        self,
        instance_url: str,
        client_id: str,
        client_secret: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        max_attempts: int = 3,
        backoff_s: float = 0.5,
        timeout_s: float = 10.0,
    ) -> None:
        url = instance_url.strip().rstrip("/")
        if url and not url.startswith("http"):
            url = f"https://{url}"
        self.instance_url = url
        self._client_id = client_id
        self._client_secret = client_secret
        self._transport = transport
        self._max_attempts = max_attempts
        self._backoff_s = backoff_s
        self._timeout_s = timeout_s
        self._token: str | None = None
        self._api_base: str | None = None  # instance_url returned with the token
        self._token_lock = asyncio.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.instance_url and self._client_id and self._client_secret)

    @property
    def label(self) -> str:
        host = re.sub(r"^https?://", "", self.instance_url)
        return f"Salesforce · {host}" if self.enabled else "Salesforce not configured"

    def ticket_url(self, ticket_id: Any) -> str | None:
        if not (self.instance_url and ticket_id):
            return None
        host = self.instance_url.replace(".my.salesforce.com", ".lightning.force.com")
        return f"{host}/lightning/r/Case/{ticket_id}/view"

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
        description = html_to_text(description_html) + f"\n\nTags: {', '.join(tags)}"
        created = await self._request(
            "POST",
            "/sobjects/Case",
            {
                "Subject": subject[:255],
                "Description": description[:32000],
                "Priority": PRIORITY.get(priority, "Medium"),
                "Status": "New",
                "Origin": "Phone",
                "SuppliedName": requester_name[:80],
                "SuppliedPhone": requester_phone[:40],
            },
        )
        case_id = created["id"]
        number = None
        try:  # the CaseNumber is what people read ("00001027"); the id is for the API
            case = await self._request("GET", f"/sobjects/Case/{case_id}?fields=CaseNumber")
            number = case.get("CaseNumber")
        except SalesforceError as exc:
            log.warning("case %s created, reading its number failed: %s", case_id, exc)
        return {"id": case_id, "number": number}

    async def add_note(self, ticket_id: Any, body_html: str, private: bool = True) -> dict:
        return await self._request(
            "POST",
            "/sobjects/CaseComment",
            {
                "ParentId": ticket_id,
                "CommentBody": html_to_text(body_html)[:COMMENT_MAX],
                "IsPublished": not private,
            },
        )

    async def update_ticket(self, ticket_id: Any, **fields: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if "status" in fields:
            payload["Status"] = STATUS.get(fields["status"], "Working")
        if "priority" in fields:
            payload["Priority"] = PRIORITY.get(fields["priority"], "Medium")
        if not payload:
            return {}
        return await self._request("PATCH", f"/sobjects/Case/{ticket_id}", payload)

    async def ticket_status(self, ticket_id: Any) -> dict[str, Any]:
        """The Case's status as people set it in Salesforce, for the pull back into RozCare."""
        case = await self._request("GET", f"/sobjects/Case/{ticket_id}?fields=Status,IsClosed")
        return {"status": case.get("Status"), "closed": bool(case.get("IsClosed"))}

    # --- internals ----------------------------------------------------------------------------

    async def _fetch_token(self, client: httpx.AsyncClient) -> None:
        resp = await client.post(
            f"{self.instance_url}/services/oauth2/token",
            data={
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
            },
        )
        if resp.status_code != 200:
            # never log the request (it holds the secret); the error body is safe
            raise SalesforceError(
                f"token request failed: HTTP {resp.status_code} {resp.text[:200]}"
            )
        body = resp.json()
        self._token = body["access_token"]
        self._api_base = body.get("instance_url", self.instance_url).rstrip("/")
        log.info("salesforce token acquired for %s", self._api_base)

    async def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if not self.enabled:
            raise SalesforceError("Salesforce is not configured (SALESFORCE_INSTANCE_URL / client)")
        last_error = "no attempt made"
        refreshed = False
        async with httpx.AsyncClient(timeout=self._timeout_s, transport=self._transport) as client:
            for attempt in range(1, self._max_attempts + 1):
                try:
                    async with self._token_lock:
                        if self._token is None:
                            await self._fetch_token(client)
                    url = f"{self._api_base}/services/data/{API_VERSION}{path}"
                    log.info("salesforce -> %s %s attempt %d payload=%s", method, path, attempt,
                             payload)  # fmt: skip
                    resp = await client.request(
                        method,
                        url,
                        json=payload,
                        headers={"Authorization": f"Bearer {self._token}"},
                    )
                except httpx.TransportError as exc:
                    last_error = f"{type(exc).__name__}: {exc}"
                    log.warning("salesforce <- %s %s transport error: %s", method, path, last_error)
                else:
                    log.info("salesforce <- %s %s HTTP %s body=%s", method, path,
                             resp.status_code, resp.text[:2000])  # fmt: skip
                    if resp.status_code < 300:
                        return resp.json() if resp.content else {}
                    last_error = f"HTTP {resp.status_code}: {resp.text[:300]}"
                    if resp.status_code == 401 and not refreshed:
                        self._token, refreshed = None, True  # expired token: fetch once more
                        continue
                    if resp.status_code not in RETRYABLE_STATUS:
                        break
                if attempt < self._max_attempts:
                    delay = self._backoff_s * 2 ** (attempt - 1)
                    log.warning("salesforce %s %s failed (%s); retry in %.1fs", method, path,
                                last_error, delay)  # fmt: skip
                    await asyncio.sleep(delay)
        raise SalesforceError(f"{method} {path} failed: {last_error}")
