import base64
import json

import httpx
import pytest

from app.integrations.freshdesk import (
    STATUS_PENDING,
    FreshdeskClient,
    FreshdeskError,
    normalize_domain,
)


def make_client(handler, **kwargs) -> FreshdeskClient:
    return FreshdeskClient(
        "rozcare-demo", "test-key", transport=httpx.MockTransport(handler), backoff_s=0, **kwargs
    )


async def test_create_ticket_sends_auth_and_payload() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json={"id": 42})

    client = make_client(handler)
    ticket = await client.create_ticket(
        subject="[RED] Kamla Sharma — BP medicine plus dizziness",
        description_html="<p>x</p>",
        priority=4,
        tags=["rozcare", "red", "R-07"],
        requester_name="Kamla Sharma",
        requester_phone="+91-90000-10001",
    )

    assert ticket == {"id": 42}
    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == "https://rozcare-demo.freshdesk.com/api/v2/tickets"
    expected_auth = "Basic " + base64.b64encode(b"test-key:X").decode()
    assert request.headers["authorization"] == expected_auth
    body = json.loads(request.content)
    assert body["priority"] == 4 and body["status"] == 2
    assert body["tags"] == ["rozcare", "red", "R-07"]
    assert body["name"] == "Kamla Sharma"


async def test_retries_server_errors_then_succeeds() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(503, text="busy")
        return httpx.Response(200, json={"id": 7})

    client = make_client(handler)
    assert await client.add_note(7, "<p>note</p>") == {"id": 7}
    assert calls["n"] == 3


async def test_gives_up_after_three_attempts() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        raise httpx.ConnectError("down")

    with pytest.raises(FreshdeskError, match="ConnectError"):
        await make_client(handler).update_ticket(7, status=STATUS_PENDING)
    assert calls["n"] == 3


async def test_client_errors_are_not_retried() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400, json={"description": "Validation failed"})

    with pytest.raises(FreshdeskError, match="HTTP 400"):
        await make_client(handler).update_ticket(7, status=STATUS_PENDING)
    assert calls["n"] == 1


async def test_note_and_update_paths() -> None:
    seen: list[tuple[str, str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={})

    client = make_client(handler)
    await client.add_note(9, "<p>Visit pending approval</p>")
    await client.update_ticket(9, status=STATUS_PENDING)
    assert seen == [
        (
            "POST",
            "/api/v2/tickets/9/notes",
            {"body": "<p>Visit pending approval</p>", "private": True},
        ),
        ("PUT", "/api/v2/tickets/9", {"status": 3}),
    ]


async def test_disabled_without_configuration() -> None:
    client = FreshdeskClient("", "")
    assert not client.enabled
    assert client.ticket_url(5) is None
    with pytest.raises(FreshdeskError, match="not configured"):
        await client.add_note(1, "x")


def test_domain_normalization_and_ticket_url() -> None:
    assert normalize_domain("acme") == "acme.freshdesk.com"
    assert normalize_domain("https://acme.freshdesk.com/") == "acme.freshdesk.com"
    client = FreshdeskClient("acme", "k")
    assert client.ticket_url(12) == "https://acme.freshdesk.com/a/tickets/12"
