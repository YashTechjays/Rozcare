import json

import httpx
import pytest

from app.integrations.salesforce import SalesforceClient, SalesforceError, html_to_text
from app.integrations.ticketing import STATUS_PENDING, STATUS_RESOLVED, TicketingError

INSTANCE = "https://acme-dev-ed.develop.my.salesforce.com"


def make_client(handler, **kwargs) -> SalesforceClient:
    return SalesforceClient(
        INSTANCE, "cid", "secret", transport=httpx.MockTransport(handler), backoff_s=0, **kwargs
    )


def token_response(request: httpx.Request) -> httpx.Response | None:
    if request.url.path == "/services/oauth2/token":
        form = dict(x.split("=") for x in request.content.decode().split("&"))
        assert form == {"grant_type": "client_credentials", "client_id": "cid",
                        "client_secret": "secret"}  # fmt: skip
        return httpx.Response(200, json={"access_token": "tok", "instance_url": INSTANCE})
    return None


async def test_create_case_maps_fields_and_reads_the_case_number() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if (resp := token_response(request)) is not None:
            return resp
        seen.append(request)
        assert request.headers["Authorization"] == "Bearer tok"
        if request.method == "POST":
            return httpx.Response(201, json={"id": "500XX0000001", "success": True})
        return httpx.Response(200, json={"CaseNumber": "00001027"})

    client = make_client(handler)
    out = await client.create_ticket(
        subject="[RED] Kamla Sharma — BP medicine plus dizziness",
        description_html="<p><b>Rule R-07</b> &amp; more</p><ul><li>dose: Amlodipine</li></ul>",
        priority=4,
        tags=["rozcare", "red", "R-07"],
        requester_name="Kamla Sharma",
        requester_phone="+91-90000-10001",
    )
    assert out == {"id": "500XX0000001", "number": "00001027"}
    post = json.loads(seen[0].content)
    assert seen[0].url.path == "/services/data/v62.0/sobjects/Case"
    assert post["Priority"] == "High" and post["Status"] == "New" and post["Origin"] == "Phone"
    assert post["SuppliedName"] == "Kamla Sharma"
    assert "<" not in post["Description"] and "- dose: Amlodipine" in post["Description"]
    assert post["Description"].endswith("Tags: rozcare, red, R-07")
    assert client.ticket_url("500XX0000001") == (
        "https://acme-dev-ed.develop.lightning.force.com/lightning/r/Case/500XX0000001/view"
    )


async def test_note_is_an_internal_case_comment_and_status_maps() -> None:
    bodies: list[tuple[str, str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if (resp := token_response(request)) is not None:
            return resp
        bodies.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(204 if request.method == "PATCH" else 201, json={"id": "00a1"})

    client = make_client(handler)
    await client.add_note("500X", "<p><b>Visit requested</b> — pending approval.</p>")
    await client.update_ticket("500X", status=STATUS_PENDING)
    await client.update_ticket("500X", status=STATUS_RESOLVED)
    assert bodies[0] == ("POST", "/services/data/v62.0/sobjects/CaseComment",
                         {"ParentId": "500X", "CommentBody": "Visit requested — pending approval.",
                          "IsPublished": False})  # fmt: skip
    assert bodies[1][2] == {"Status": "Escalated"} and bodies[2][2] == {"Status": "Closed"}


async def test_expired_token_is_fetched_again_once() -> None:
    tokens = 0
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal tokens, calls
        if request.url.path == "/services/oauth2/token":
            tokens += 1
            return httpx.Response(
                200, json={"access_token": f"t{tokens}", "instance_url": INSTANCE}
            )
        calls += 1
        if request.headers["Authorization"] == "Bearer t1":
            return httpx.Response(401, json=[{"errorCode": "INVALID_SESSION_ID"}])
        return httpx.Response(204)

    await make_client(handler).update_ticket("500X", status=STATUS_PENDING)
    assert tokens == 2 and calls == 2


async def test_retries_server_errors_then_raises_a_ticketing_error() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        if (resp := token_response(request)) is not None:
            return resp
        attempts += 1
        return httpx.Response(503, text="busy")

    with pytest.raises(TicketingError, match="HTTP 503"):
        await make_client(handler).add_note("500X", "x")
    assert attempts == 3


async def test_bad_request_is_not_retried() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        if (resp := token_response(request)) is not None:
            return resp
        attempts += 1
        return httpx.Response(400, json=[{"errorCode": "INVALID_FIELD"}])

    with pytest.raises(SalesforceError, match="HTTP 400"):
        await make_client(handler).update_ticket("500X", status=STATUS_PENDING)
    assert attempts == 1


async def test_token_failure_and_unconfigured_client() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_client"})

    with pytest.raises(SalesforceError, match="token request failed"):
        await make_client(handler).add_note("500X", "x")
    off = SalesforceClient("", "", "")
    assert not off.enabled and off.ticket_url("500X") is None
    with pytest.raises(SalesforceError, match="not configured"):
        await off.add_note("500X", "x")


def test_html_to_text() -> None:
    assert (
        html_to_text("<p>a &amp; b</p><ul><li>one</li><li>two</li></ul>") == "a & b\n\n- one\n- two"
    )


async def test_ticket_status_reads_status_and_is_closed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if (resp := token_response(request)) is not None:
            return resp
        assert request.method == "GET"
        assert request.url.path == "/services/data/v62.0/sobjects/Case/500X"
        assert request.url.params["fields"] == "Status,IsClosed"
        return httpx.Response(200, json={"Status": "Closed", "IsClosed": True})

    assert await make_client(handler).ticket_status("500X") == {"status": "Closed", "closed": True}
