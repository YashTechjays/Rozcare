"""CallTrace helpers and the caller-facing error messages."""

import json

from google.genai import types

from app.calltrace import CallTrace, NullTrace, scrub, trace_dir
from app.config import Settings
from app.live.session import explain_error


def test_scrub_replaces_audio_and_flattens_models() -> None:
    blob = types.Blob(data=b"\x00" * 960, mime_type="audio/pcm")
    out = scrub({"blob": blob, "raw": b"abc", "n": 1, "items": (1, None)})
    assert out == {
        "blob": {"data": "<960 bytes>", "mime_type": "audio/pcm"},
        "raw": "<3 bytes>",
        "n": 1,
        "items": [1, None],
    }


def test_trace_writes_ordered_json_lines_and_errors(tmp_path) -> None:
    trace = CallTrace(tmp_path / "c1", audio=False)
    trace.event("first", value=1)
    try:
        raise ValueError("boom")
    except ValueError as exc:
        trace.error("failed", exc)
    trace.close()
    trace.event("after_close")  # ignored, never raises

    lines = [json.loads(x) for x in (tmp_path / "c1" / "trace.jsonl").read_text().splitlines()]
    assert [x["kind"] for x in lines] == ["first", "failed"]
    assert lines[1]["error"] == "ValueError: boom" and "Traceback" in lines[1]["traceback"]
    assert not (tmp_path / "c1" / "caller.wav").exists()


def test_trace_dir_cannot_escape_the_log_dir(tmp_path) -> None:
    assert trace_dir(tmp_path, "../../etc") == tmp_path / "calls" / "etc"


def test_null_trace_is_a_no_op() -> None:
    trace = NullTrace()
    trace.event("x", a=1)
    trace.caller_audio(b"\x00\x00", 0.0, False)
    trace.close()


def test_permission_errors_explain_the_fix() -> None:
    settings = Settings(_env_file=None, google_cloud_project="demo-project")
    exc = RuntimeError("1008 None. Permission 'aiplatform.endpoints.predict' denied on resource")
    message = explain_error(exc, settings)
    assert "demo-project" in message and "gcloud auth application-default login" in message
    assert explain_error(ValueError("other"), settings) == "ValueError: other"
