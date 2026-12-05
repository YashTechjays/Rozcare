"""Test helper: run a write tool through the real two-step read-back protocol."""

from typing import Any

from app import tools

READ_BACK = ("agent", "Aapne yeh bataya hai. Sahi hai?")


def speech_log(ctx: tools.ToolContext) -> list[tuple[str, str]]:
    """Give the context a transcript list the test controls (like a live call's)."""
    log = getattr(ctx, "_test_speech", None)
    if log is None:
        log = []
        ctx._test_speech = log  # type: ignore[attr-defined]
        ctx.speech = lambda: log
    return log


async def confirmed(
    ctx: tools.ToolContext, name: str, args: dict[str, Any], answer: str = "Haan ji, sahi hai."
) -> dict[str, Any]:
    """Stage the entry, play the agent's read-back and the elder's answer, then commit."""
    log = speech_log(ctx)
    first = await tools.dispatch(ctx, name, args)
    if first.get("status") != "read_back_required":
        return first
    log.extend([READ_BACK, ("user", answer)])
    return await tools.dispatch(ctx, name, args)
