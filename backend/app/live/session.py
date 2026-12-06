"""CallSession: one live call.

Owns the Gemini Live connection, the audio pumps in both directions, transcript capture and
latency timing. It is transport-agnostic: an adapter (web now, Exotel in P1) pushes PCM16 16 kHz
frames in with ``push_audio`` and receives PCM16 24 kHz chunks and JSON-able events through the
``on_audio`` / ``on_event`` callbacks.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Any

from google import genai
from google.genai import types

from app.calltrace import NullTrace, Trace
from app.config import Settings, get_settings
from app.live.noise_gate import NoiseGate
from app.live.prompts import KICKOFF_TEXT, SILENCE_AGAIN_TEXT, SILENCE_TEXT, build_system_prompt
from app.live.tool_specs import live_tools
from app.metrics import TurnTimer

log = logging.getLogger("rozcare.live")

AudioSink = Callable[[bytes], Awaitable[None]]
EventSink = Callable[[dict[str, Any]], Awaitable[None]]
Connector = Callable[[types.LiveConnectConfig], AbstractAsyncContextManager[Any]]
ToolRunner = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]

INPUT_MIME = "audio/pcm;rate=16000"
UPLINK_QUEUE_FRAMES = 50  # ~1 s of 20 ms frames; older frames are dropped beyond this
UPLINK_BATCH_FRAMES = 5  # coalesce a backlog into one send of up to ~100 ms
_STREAM_END = b""  # queue sentinel: tell the Live API the mic stream paused (mute)
# After end_call, the browser hangs up once the goodbye has played; this is the server-side
# fallback if that never happens.
HANGUP_FALLBACK_S = 20.0

LANGUAGE_CODES = {"hi": "hi-IN", "en": "en-US"}
# The agent speaks as a woman ("main bol rahi hoon"), so the voice must be a female one. Warm,
# gentle prebuilt voices; GEMINI_VOICE_NAME overrides both. Prebuilt voices are multilingual.
DEFAULT_VOICES = {"hi": "Sulafat", "en": "Vindemiatrix"}
_START_SENSITIVITY = {
    "low": types.StartSensitivity.START_SENSITIVITY_LOW,
    "high": types.StartSensitivity.START_SENSITIVITY_HIGH,
}
_END_SENSITIVITY = {
    "low": types.EndSensitivity.END_SENSITIVITY_LOW,
    "high": types.EndSensitivity.END_SENSITIVITY_HIGH,
}
# Markup the model sometimes leaks into its transcript, e.g. "<speaker:default>",
# "<no speech detected>" or "{{pause}}". Spoken words never contain angle brackets or braces.
_TRANSCRIPT_MARKUP = re.compile(r"<[^<>\n]{1,40}>|\{\{[^}]*\}\}")
# A spoken farewell ends the call even if the model forgot end_call (it does, sometimes).
FAREWELL = re.compile(
    r"\b(alvida|goodbye|good bye|bye[- ]bye|khuda hafiz|(call|phone) (rakhti|rakh rahi|khatam))\b"
    r"|अलविदा",
    re.IGNORECASE,
)
MIN_CALL_S_FOR_FAREWELL = 20.0
# Within one reply, a pause this long between audio chunks is a stall on Gemini's side or the
# network (the elder hears the agent stop mid-sentence); log it so it can be told from a bug.
STREAM_GAP_S = 1.5
REPEAT_WORDS = 6  # a run of this many words said twice in one turn = the model is looping


def _says_again(said: str, new: str) -> bool:
    """True when the last REPEAT_WORDS words of `said + new` already appeared earlier in `said`.
    Short or one-word runs ("A, A, A" while spelling) never count."""
    words = re.findall(r"[\w']+", (said + new).lower())
    tail = words[-REPEAT_WORDS:]
    if len(tail) < REPEAT_WORDS or len(set(tail)) < 3 or sum(map(len, tail)) < 20:
        return False
    head = words[:-REPEAT_WORDS]
    return any(head[i : i + REPEAT_WORDS] == tail for i in range(len(head) - REPEAT_WORDS + 1))


class LiveConfigError(RuntimeError):
    """Missing or inconsistent Google credentials configuration."""


def explain_error(exc: BaseException, settings: Settings) -> str:
    """A caller-facing message for a failed call; adds the fix for the common Google errors."""
    text = f"{type(exc).__name__}: {exc}"
    if "aiplatform.endpoints.predict" in text or "PERMISSION_DENIED" in text:
        return (
            f"Google Cloud refused access to project '{settings.google_cloud_project}'. The "
            "account in your application-default login cannot use Vertex AI there. Run: gcloud "
            "auth application-default login (pick the account that owns the project), then try "
            f"again. Details: {text[:300]}"
        )
    if "Reauthentication" in text or "invalid_grant" in text or "RefreshError" in text:
        return (
            "Your Google login has expired. Run: gcloud auth application-default login, then "
            f"try again. Details: {text[:300]}"
        )
    return text


def make_genai_client(settings: Settings) -> genai.Client:
    if settings.google_genai_use_vertexai:
        if not (settings.google_cloud_project and settings.google_cloud_location):
            raise LiveConfigError(
                "Set GOOGLE_CLOUD_PROJECT and GOOGLE_CLOUD_LOCATION for Vertex AI, or set "
                "GOOGLE_GENAI_USE_VERTEXAI=false and GEMINI_API_KEY for local dev."
            )
        return genai.Client(
            vertexai=True,
            project=settings.google_cloud_project,
            location=settings.google_cloud_location,
        )
    if not settings.gemini_api_key:
        raise LiveConfigError("GOOGLE_GENAI_USE_VERTEXAI=false but GEMINI_API_KEY is empty.")
    # The Live API examples pin v1beta on the Developer API (SDK 3.x defaults to v1).
    return genai.Client(
        api_key=settings.gemini_api_key,
        http_options=types.HttpOptions(api_version="v1beta"),
    )


ACK_BEFORE_TOOLS = """

SPEAK FIRST, THEN SAVE
- When the elder's answer means you will call log_dose, log_symptom or log_mood, first say a very
  short warm acknowledgement in the language of the call ("Achha ji." / "Okay ji."), two or three
  words, and only then call the tool. Never say the read-back or the next question before the tool
  result arrives; they come after it, as usual.
"""


def build_live_config(
    settings: Settings,
    language: str,
    system_prompt: str | None = None,
    tools: list[types.Tool] | None = None,
) -> types.LiveConnectConfig:
    voice_name = settings.gemini_voice_name or DEFAULT_VOICES.get(language, "Sulafat")
    voice = types.VoiceConfig(
        prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name)
    )
    language_code = LANGUAGE_CODES.get(language) if settings.live_set_language_code else None
    speech = (
        types.SpeechConfig(voice_config=voice, language_code=language_code)
        if voice or language_code
        else None
    )
    vad: dict[str, Any] = {}
    if settings.live_vad_silence_ms > 0:
        vad["silence_duration_ms"] = settings.live_vad_silence_ms
    if settings.live_vad_prefix_padding_ms > 0:
        vad["prefix_padding_ms"] = settings.live_vad_prefix_padding_ms
    if start := _START_SENSITIVITY.get(settings.live_vad_start_sensitivity.lower()):
        vad["start_of_speech_sensitivity"] = start
    if end := _END_SENSITIVITY.get(settings.live_vad_end_sensitivity.lower()):
        vad["end_of_speech_sensitivity"] = end
    realtime_input = (
        types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(**vad)
        )
        if vad
        else None
    )
    instruction = system_prompt or build_system_prompt(settings.provider_name, language)
    if settings.live_ack_before_tools:
        instruction += ACK_BEFORE_TOOLS
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=instruction,
        tools=tools,
        speech_config=speech,
        realtime_input_config=realtime_input,
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        context_window_compression=types.ContextWindowCompressionConfig(
            sliding_window=types.SlidingWindow()
        ),
        enable_affective_dialog=True if settings.live_affective_dialog else None,
        proactivity=(
            types.ProactivityConfig(proactive_audio=True) if settings.live_proactive_audio else None
        ),
        thinking_config=(
            types.ThinkingConfig(thinking_budget=settings.live_thinking_budget)
            if settings.live_thinking_budget >= 0
            else None
        ),
    )


def default_connector(settings: Settings) -> Connector:
    client = make_genai_client(settings)

    def connect(config: types.LiveConnectConfig) -> AbstractAsyncContextManager[Any]:
        return client.aio.live.connect(model=settings.gemini_live_model, config=config)

    return connect


class CallSession:
    def __init__(
        self,
        call_id: str,
        language: str,
        on_audio: AudioSink,
        on_event: EventSink,
        settings: Settings | None = None,
        connector: Connector | None = None,
        system_prompt: str | None = None,
        tool_runner: ToolRunner | None = None,
        trace: Trace | None = None,
    ) -> None:
        self.call_id = call_id
        self.trace: Trace = trace or NullTrace()
        self.language = language if language in LANGUAGE_CODES else "hi"
        self._on_audio = on_audio
        self._on_event = on_event
        self._settings = settings or get_settings()
        self._connector = connector
        self.timer = TurnTimer(rms_threshold=self._settings.vad_rms_threshold)
        self.gate = (
            NoiseGate(
                self._settings.noise_gate_attenuation_db, self._settings.noise_gate_hangover_ms
            )
            if self._settings.noise_gate
            else None
        )
        self._system_prompt = system_prompt
        self._tool_runner = tool_runner
        self.transcript: list[dict[str, str]] = []
        # every transcript chunk in arrival order; tools use it to check read-back happened
        self.speech: list[tuple[str, str]] = []
        self.dropped_frames = 0
        self.summary: dict[str, Any] | None = None
        self.failed = False
        self.ended_by_agent = False
        self._uplink: asyncio.Queue[bytes] = asyncio.Queue(maxsize=UPLINK_QUEUE_FRAMES)
        self._closed = asyncio.Event()
        self._muted = False
        self._live: Any = None
        self._side_tasks: set[asyncio.Task[Any]] = set()
        self._tool_lock = asyncio.Lock()
        self._end_requested = False
        self._tools_before_reply = 0  # tool calls since the last measured reply started
        self._pending_updates: list[str] = []  # care-manager updates held until the agent pauses
        self._hangup_armed = False  # end_call answered; waiting for the spoken goodbye
        self._goodbye_spoken = False
        self._hangup_sent = False
        self._turn_agent_text = ""  # what the agent said in the current turn
        self._turn_said = ""  # same, for the repeat guard (also reset on barge-in)
        self._playback_end = 0.0  # when the caller will have heard everything sent so far
        self._cut_repeat = False  # the rest of this turn's audio is being dropped
        self._started_at: float | None = None
        self._turn_boundary = True  # next transcript text starts a new entry
        self._last_model_audio_at: float | None = None  # within the current reply
        self.stream_gaps = 0
        self._turn_done_at: float | None = None  # when the agent last finished a turn
        self._silence_nudges = 0
        self._last_nudge_at = 0.0

    # --- adapter-facing API -------------------------------------------------------------------

    def push_audio(self, frame: bytes) -> None:
        """Queue one PCM16 16 kHz mono frame from the caller. Never blocks."""
        if self._closed.is_set() or self._muted or not frame or self._live is None:
            return  # before the Live connection is up there is nobody to hear it
        rms = self.timer.on_user_audio(frame)
        self.trace.caller_audio(frame, rms, self.timer.last_frame_voiced)
        if self.gate is not None:
            frame = self.gate.process(frame, rms, self.timer.background_rms)
        self._enqueue(frame)

    def set_muted(self, muted: bool) -> None:
        self.trace.event("mute", on=muted)
        if muted and not self._muted:
            self._enqueue(_STREAM_END)
        self._muted = muted

    def close(self) -> None:
        self._closed.set()

    def request_end(self) -> None:
        """Called by the end_call tool: hang up after the agent's goodbye has been spoken."""
        self._end_requested = True
        self.ended_by_agent = True

    def inform(self, text: str) -> bool:
        """Push a text update into the live conversation (e.g. a care-manager approval)."""
        if self._live is None or self._closed.is_set():
            return False
        if self.timer.model_speaking:
            # Sending now would cut the agent off mid-sentence; deliver when its turn ends.
            self._pending_updates.append(text)
            self._log("inform_deferred", text=text)
        else:
            self._send_update(text)
        return True

    def _send_update(self, text: str) -> None:
        if self._live is None:
            return
        self.timer.on_kickoff(source="update")
        self._side(self._live.send_realtime_input(text=text), "inform")
        self._log("inform", text=text)
        self.trace.event("to_gemini", what="text", text=text)

    async def run(self) -> None:
        """Connect and pump audio until the caller hangs up or the Live connection ends."""
        self._log("call_start", language=self.language, model=self._settings.gemini_live_model)
        try:
            connector = self._connector or default_connector(self._settings)
            tools = live_tools() if self._tool_runner else None
            config = build_live_config(self._settings, self.language, self._system_prompt, tools)
            self.trace.event(
                "gemini_connect",
                model=self._settings.gemini_live_model,
                vertexai=self._settings.google_genai_use_vertexai,
                project=self._settings.google_cloud_project,
                location=self._settings.google_cloud_location,
                config=config,
            )
            async with connector(config) as live:
                self._live = live
                self._started_at = asyncio.get_running_loop().time()
                self.trace.event("gemini_connected")
                await self._emit({"type": "ready", "call_id": self.call_id})
                self.timer.on_kickoff()
                self.trace.event("to_gemini", what="text", text=KICKOFF_TEXT)
                await live.send_realtime_input(text=KICKOFF_TEXT)
                await self._pump_until_done(live)
        except asyncio.CancelledError:
            raise
        except LiveConfigError as exc:
            self.failed = True
            log.error("call %s: %s", self.call_id, exc)
            self.trace.error("call_failed", exc)
            await self._emit({"type": "error", "message": str(exc)})
        except Exception as exc:  # report any failure to the caller instead of a silent hang
            self.failed = True
            log.exception("call %s failed", self.call_id)
            self.trace.error("call_failed", exc)
            await self._emit({"type": "error", "message": explain_error(exc, self._settings)})
        finally:
            self._closed.set()
            self._live = None
            for task in list(self._side_tasks):
                task.cancel()
            summary = self.timer.summary() | {
                "dropped_frames": self.dropped_frames,
                "stream_gaps": self.stream_gaps,
                "gated_frames": self.gate.gated_frames if self.gate else 0,
            }
            self.summary = summary
            self._log("call_end", **summary)
            self.trace.event("call_end", summary=summary, transcript=self.transcript)
            await self._emit({"type": "closed", "summary": summary})

    # --- pumps --------------------------------------------------------------------------------

    async def _pump_until_done(self, live: Any) -> None:
        tasks = [
            asyncio.create_task(self._pump_up(live), name="uplink"),
            asyncio.create_task(self._pump_down(live), name="downlink"),
            asyncio.create_task(self._closed.wait(), name="hangup"),
        ]
        if (
            self._settings.live_silence_checkin_s > 0
        ):  # 0 = never; a finished task would end the call
            tasks.append(asyncio.create_task(self._watch_silence(), name="silence"))
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        for task in done:
            if not task.cancelled() and (exc := task.exception()) is not None:
                raise exc

    async def _watch_silence(self) -> None:
        """Dead air: nobody has spoken for a few seconds and the agent is not mid-turn or mid-tool.
        Send one gentle system nudge so the agent checks in (twice at most, the second after a
        longer wait), instead of leaving an older person wondering if anyone is there."""
        wait = self._settings.live_silence_checkin_s
        if wait <= 0:
            return
        clock = self.timer.clock
        while True:
            await asyncio.sleep(min(0.5, wait / 4))
            done = self._turn_done_at
            if (
                done is None
                or self.timer.model_speaking
                or self._tool_lock.locked()
                or self._goodbye_spoken
                or self._end_requested
                or self._muted
            ):
                continue
            voiced = self.timer.last_voiced_at or 0.0
            if voiced > self._last_nudge_at:
                self._silence_nudges = 0  # they spoke (or coughed): start counting again
            if self._silence_nudges >= 2:
                continue
            now = clock()
            if now - max(done, voiced) < wait * (1 + self._silence_nudges):
                continue
            self._silence_nudges += 1
            self._last_nudge_at = self._turn_done_at = now
            self._log("silence_checkin", nudge=self._silence_nudges)
            self._send_update(SILENCE_TEXT if self._silence_nudges == 1 else SILENCE_AGAIN_TEXT)

    async def _pump_up(self, live: Any) -> None:
        while True:
            frame = await self._uplink.get()
            if frame == _STREAM_END:
                self.trace.event("to_gemini", what="audio_stream_end")
                await live.send_realtime_input(audio_stream_end=True)
                continue
            batch = [frame]
            while len(batch) < UPLINK_BATCH_FRAMES and not self._uplink.empty():
                nxt = self._uplink.get_nowait()
                if nxt == _STREAM_END:
                    await self._send_audio(live, batch)
                    batch = []
                    self.trace.event("to_gemini", what="audio_stream_end")
                    await live.send_realtime_input(audio_stream_end=True)
                    break
                batch.append(nxt)
            if batch:
                await self._send_audio(live, batch)

    async def _send_audio(self, live: Any, frames: list[bytes]) -> None:
        await live.send_realtime_input(
            audio=types.Blob(data=b"".join(frames), mime_type=INPUT_MIME)
        )

    async def _pump_down(self, live: Any) -> None:
        # receive() yields one model turn and then stops, so loop around it.
        while True:
            got_any = False
            async for msg in live.receive():
                got_any = True
                await self._handle(msg)
            if not got_any:
                self._log("live_closed")
                self.trace.event("gemini_closed")
                return

    async def _handle(self, msg: Any) -> None:
        self.trace.event("from_gemini", message=msg)
        activity = getattr(msg, "voice_activity", None)
        if activity is not None and (
            activity.voice_activity_type == types.VoiceActivityType.ACTIVITY_END
        ):
            self.timer.on_user_activity_end()

        if msg.go_away is not None:
            self._log("go_away", time_left=str(msg.go_away.time_left))
            await self._emit({"type": "warning", "message": "Live session ending soon"})

        if msg.tool_call is not None and msg.tool_call.function_calls:
            # Off the receive loop, so audio keeps flowing; in order, so check_rules sees the
            # symptom that was logged in the same batch.
            self._side(self._run_tools(list(msg.tool_call.function_calls)), "tools")

        if msg.tool_call_cancellation is not None:
            # Our tools finish in milliseconds; a cancelled call has usually already run.
            self._log("tool_call_cancelled", ids=msg.tool_call_cancellation.ids)

        sc = msg.server_content
        if sc is None:
            return

        if sc.interrupted:
            self._last_model_audio_at = None
            self._turn_boundary = True
            self._turn_said, self._cut_repeat = "", False
            self._playback_end = 0.0
            self.timer.on_interrupted()
            self._log("barge_in", count=self.timer.barge_ins)
            await self._emit({"type": "interrupted"})

        if sc.input_transcription is not None and sc.input_transcription.text:
            await self._add_transcript("user", sc.input_transcription.text)

        out_text = sc.output_transcription.text if sc.output_transcription is not None else None
        if out_text:
            out_text = _TRANSCRIPT_MARKUP.sub("", out_text)
        if out_text and not self._cut_repeat and _says_again(self._turn_said, out_text):
            # The model said a sentence, paused, and began it again. Stop the caller hearing
            # it: drop the rest of this turn and flush what the browser has queued.
            self._cut_repeat = True
            self._log("repeat_cut", text=out_text)
            self.trace.event("repeat_cut", said=self._turn_said, again=out_text)
            await self._emit({"type": "flush"})
        if out_text and not self._cut_repeat:
            self._turn_said += out_text

        if sc.model_turn is not None:
            for part in sc.model_turn.parts or []:
                if part.inline_data is None or not part.inline_data.data:
                    continue
                if self._hangup_armed:
                    self._goodbye_spoken = True
                record = self.timer.on_model_audio(part.inline_data.data)
                self._check_stream_gap(first_of_reply=record is not None)
                if record is not None:
                    record.tool_calls = self._tools_before_reply
                    self._tools_before_reply = 0
                    self._log("turn_latency", **record.as_dict())
                    self.trace.event("turn_latency", **record.as_dict())
                    await self._emit({"type": "latency", **record.as_dict()})
                if self._cut_repeat:
                    continue
                # 24 kHz PCM16 mono = 48000 bytes/s; Gemini generates faster than it plays
                self._playback_end = max(self._playback_end, self.timer.clock()) + (
                    len(part.inline_data.data) / 48000
                )
                self.trace.agent_audio(part.inline_data.data)
                await self._safe(self._on_audio(part.inline_data.data))

        if out_text and not self._cut_repeat and out_text.strip(" -\n"):  # skip bare "---" lines
            await self._add_transcript("agent", out_text)

        if sc.turn_complete:
            self._last_model_audio_at = None
            self._turn_boundary = True
            self._turn_done_at = max(self.timer.clock(), self._playback_end)
            self._turn_said, self._cut_repeat = "", False
            self.timer.on_turn_complete()
            await self._emit({"type": "turn_complete"})
            while self._pending_updates and not self.timer.model_speaking:
                self._send_update(self._pending_updates.pop(0))
            if self._goodbye_spoken and not self._hangup_sent:
                # the goodbye has been generated; the client hangs up when its playback drains
                self._hangup_sent = True
                await self._emit({"type": "agent_hangup"})
            elif self._is_unannounced_farewell():
                self._log("farewell_without_end_call", text=self._turn_agent_text[-120:])
                self.trace.event("farewell_without_end_call", text=self._turn_agent_text)
                self.ended_by_agent = True
                self._hangup_sent = True
                await self._emit({"type": "agent_hangup"})
                asyncio.get_running_loop().call_later(HANGUP_FALLBACK_S, self.close)
            self._turn_agent_text = ""

    def _check_stream_gap(self, first_of_reply: bool) -> None:
        now = asyncio.get_running_loop().time()
        last, self._last_model_audio_at = self._last_model_audio_at, now
        if first_of_reply or last is None or now - last < STREAM_GAP_S:
            return
        self.stream_gaps += 1
        gap_ms = round((now - last) * 1000)
        log.warning("call %s: Gemini audio paused %d ms mid-reply", self.call_id, gap_ms)
        self.trace.event("gemini_stream_gap", gap_ms=gap_ms, count=self.stream_gaps)

    def _is_unannounced_farewell(self) -> bool:
        loop_time = asyncio.get_running_loop().time()
        return (
            not self._hangup_sent
            and not self._end_requested
            and self._started_at is not None
            and loop_time - self._started_at >= MIN_CALL_S_FOR_FAREWELL
            and FAREWELL.search(self._turn_agent_text) is not None
        )

    async def _run_tools(self, calls: list[Any]) -> None:
        responses: list[types.FunctionResponse] = []
        async with self._tool_lock:
            for call in calls:
                if not self.timer.model_speaking:
                    self._tools_before_reply += 1
                name = call.name or ""
                args = dict(call.args or {})
                self._log("tool_call", tool=name, args=args)
                started = asyncio.get_running_loop().time()
                if self._tool_runner is None:
                    result: dict[str, Any] = {"status": "error", "error": "tools are not available"}
                else:
                    result = await self._tool_runner(name, args)
                self.trace.event(
                    "tool",
                    id=call.id,
                    tool=name,
                    args=args,
                    result=result,
                    duration_ms=round((asyncio.get_running_loop().time() - started) * 1000, 1),
                )
                responses.append(types.FunctionResponse(id=call.id, name=name, response=result))
                await self._emit({"type": "tool", "name": name, "status": result.get("status")})
        live = self._live
        if live is None:
            self.trace.event("tool_response_dropped", reason="Live connection already closed")
            return
        self.trace.event("to_gemini", what="tool_response", responses=responses)
        await live.send_tool_response(function_responses=responses)
        if self._end_requested and not self._hangup_armed:
            self._hangup_armed = True
            asyncio.get_running_loop().call_later(HANGUP_FALLBACK_S, self.close)

    # --- helpers ------------------------------------------------------------------------------

    def _side(self, coro: Awaitable[Any], name: str) -> None:
        task = asyncio.ensure_future(coro)
        task.set_name(f"{self.call_id}-{name}")
        self._side_tasks.add(task)
        task.add_done_callback(self._side_done)

    def _side_done(self, task: asyncio.Task[Any]) -> None:
        self._side_tasks.discard(task)
        if not task.cancelled() and (exc := task.exception()) is not None:
            log.error("call %s: %s failed", self.call_id, task.get_name(), exc_info=exc)
            self.trace.error("background_task_failed", exc, task=task.get_name())

    def _enqueue(self, item: bytes) -> None:
        if self._uplink.full():
            self._uplink.get_nowait()
            self.dropped_frames += 1
            self.trace.event("mic_frame_dropped", total=self.dropped_frames)
        self._uplink.put_nowait(item)

    async def _add_transcript(self, speaker: str, text: str) -> None:
        if (
            self.transcript
            and self.transcript[-1]["speaker"] == speaker
            and not (speaker == "agent" and self._turn_boundary)
        ):
            self.transcript[-1]["text"] += text
        else:
            t = datetime.now(UTC).isoformat()
            self.transcript.append({"t": t, "speaker": speaker, "text": text})
        if speaker == "agent":
            self._turn_boundary = False
            self._turn_agent_text += text
        self.speech.append((speaker, text))
        await self._emit({"type": "transcript", "speaker": speaker, "text": text})

    async def _emit(self, event: dict[str, Any]) -> None:
        self.trace.event("to_caller", message=event)
        await self._safe(self._on_event(event))

    async def _safe(self, aw: Awaitable[None]) -> None:
        """Delivery to the caller is best effort: a gone client must not kill the session loop."""
        try:
            await aw
        except Exception:
            log.debug("delivery to caller failed (call %s)", self.call_id, exc_info=True)

    def _log(self, event: str, **fields: Any) -> None:
        log.info(json.dumps({"event": event, "call_id": self.call_id, **fields}, default=str))
