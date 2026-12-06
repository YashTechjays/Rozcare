"""Twilio Programmable Voice: place an outbound call whose audio streams to our gateway.

The call is created with inline TwiML: <Connect><Stream> opens a bidirectional Media Stream to
``wss://<PUBLIC_BASE_URL host>/ws/twilio/{call_id}``; a per-call token travels as a Stream
<Parameter> (Twilio does not pass query strings) and the adapter checks it before any audio flows.
When the stream ends, the TwiML ends and Twilio hangs up.
"""

from __future__ import annotations

import logging
import re
import secrets
from typing import Any
from xml.sax.saxutils import quoteattr

import httpx

from app.config import Settings

log = logging.getLogger("rozcare.twilio")

API = "https://api.twilio.com/2010-04-01"
# call_id -> token for streams we started; one Cloud Run instance, so memory is enough
_tokens: dict[str, str] = {}


class TwilioError(RuntimeError):
    pass


def normalize_number(number: str) -> str:
    """'+91 90000-10001' -> '+919000010001' (E.164)."""
    digits = re.sub(r"[^\d+]", "", number.strip())
    return digits if digits.startswith("+") else f"+{digits}"


def allowed_numbers(settings: Settings) -> set[str]:
    raw = settings.twilio_allowed_to or settings.twilio_test_to
    return {normalize_number(n) for n in raw.split(",") if n.strip()}


def enabled(settings: Settings) -> bool:
    return bool(
        settings.twilio_account_sid
        and settings.twilio_auth_token
        and from_number(settings)
        and settings.public_base_url
        and allowed_numbers(settings)
    )


def from_number(settings: Settings) -> str:
    return settings.twilio_from_number or settings.twilio_phone_number


def stream_twiml(settings: Settings, call_id: str, token: str) -> str:
    host = re.sub(r"^https?://", "", settings.public_base_url.rstrip("/"))
    url = f"wss://{host}/ws/twilio/{call_id}"
    return (
        f"<Response><Connect><Stream url={quoteattr(url)}>"
        f'<Parameter name="token" value={quoteattr(token)}/>'
        "</Stream></Connect></Response>"
    )


def check_token(call_id: str, token: str | None) -> bool:
    expected = _tokens.pop(call_id, None)
    return bool(expected and token and secrets.compare_digest(expected, token))


async def place_call(
    settings: Settings,
    call_id: str,
    to: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Dial ``to`` (must be allowlisted) and connect its audio to /ws/twilio/{call_id}."""
    if not enabled(settings):
        raise TwilioError(
            "Twilio is not configured (TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / "
            "TWILIO_PHONE_NUMBER / TWILIO_TEST_TO / PUBLIC_BASE_URL)"
        )
    number = normalize_number(to)
    if number not in allowed_numbers(settings):
        raise TwilioError("that number is not in TWILIO_ALLOWED_TO")
    token = secrets.token_urlsafe(16)
    _tokens[call_id] = token
    sid = settings.twilio_account_sid
    async with httpx.AsyncClient(
        auth=(sid, settings.twilio_auth_token), timeout=10, transport=transport
    ) as client:
        resp = await client.post(
            f"{API}/Accounts/{sid}/Calls.json",
            data={
                "To": number,
                "From": normalize_number(from_number(settings)),
                "Twiml": stream_twiml(settings, call_id, token),
            },
        )
    if resp.status_code >= 300:
        _tokens.pop(call_id, None)
        # the body names the problem (e.g. unverified number on a trial account), never the token
        raise TwilioError(f"Twilio call failed: HTTP {resp.status_code} {resp.text[:300]}")
    body = resp.json()
    log.info("twilio call %s placed for %s (status %s)", body.get("sid"), call_id,
             body.get("status"))  # fmt: skip
    return {"call_sid": body.get("sid"), "status": body.get("status")}
