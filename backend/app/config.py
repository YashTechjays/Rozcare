"""Application settings, read from environment variables (and ../.env for local dev)."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", Path(__file__).resolve().parents[1] / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Google access: Vertex AI (Gemini Enterprise Agent Platform) by default, API key fallback.
    google_genai_use_vertexai: bool = True
    google_cloud_project: str = ""
    google_cloud_location: str = ""
    gemini_api_key: str = ""

    # Models: always from env, never hard-coded at call sites.
    gemini_live_model: str = "gemini-3.8-live"
    gemini_text_model: str = ""
    gemini_voice_name: str = ""

    # Live session tuning
    live_vad_silence_ms: int = 0  # 0 = use the Live API default
    # Dead air: seconds of quiet after the agent's turn before it checks in (0 = never). Older
    # people pause, cough and sigh; a silent line feels like being ignored.
    live_silence_checkin_s: float = 5.0
    # Off by default: a fixed speech language_code can fight Hinglish code-switching.
    live_set_language_code: bool = False
    vad_rms_threshold: float = 500.0  # PCM16 RMS above which a frame counts as speech (TTFA timer)
    # Gateway noise gate: in a noisy room, attenuate frames that are not clearly speech before
    # they reach Gemini (a steady TV otherwise holds its VAD "in speech" forever).
    noise_gate: bool = True
    noise_gate_attenuation_db: float = 60.0  # 30 dB: Gemini (HIGH start) still heard the TV
    noise_gate_hangover_ms: int = 300
    # Live API VAD sensitivity: "" (API default), "low" or "high". High start: with TV in the room
    # "low" committed to the elder's speech 0.6-2 s late and lost the start of an answer ("haan,
    # subah wali... nahi nahi" -> only the end heard). The noise gate keeps TV bursts out instead.
    live_vad_start_sensitivity: str = "high"
    live_vad_end_sensitivity: str = ""
    # Speech Gemini needs before it commits to "the user started talking" (0 = API default).
    # Higher values ignore short bursts (a loud TV syllable) at the cost of a later barge-in.
    live_vad_prefix_padding_ms: int = 300
    # Native-audio features, off by default and measured before turning on (DECISIONS.md):
    # affective dialog adapts tone to the caller's; proactive audio lets the model stay silent
    # for speech not meant for it (a TV); thinking budget -1 = API default, 0 = no thinking.
    live_affective_dialog: bool = False
    live_proactive_audio: bool = False
    live_thinking_budget: int = -1
    # Latency: on a turn that saves an entry, say a short acknowledgement before the tool call,
    # so the elder hears the agent before the function-call round trip (~1 s) completes.
    live_ack_before_tools: bool = False

    provider_name: str = "RozCare Care Partners"
    frontend_origin: str = "http://localhost:5173"
    timezone: str = "Asia/Kolkata"

    # Data: "firestore" in the cloud; "memory" (JSON file under data_dir) for local dev and tests.
    store_backend: str = "memory"
    firestore_database: str = "(default)"
    data_dir: str = str(REPO_ROOT / "backend" / ".data")

    # Ticketing / CRM: "salesforce", "freshdesk", or "" = Salesforce when its client is set,
    # else Freshdesk. Unconfigured = sync disabled, shown as such in the console.
    ticketing_provider: str = ""
    freshdesk_domain: str = ""
    freshdesk_api_key: str = ""
    # Salesforce Connected App, OAuth client-credentials flow (no user password stored)
    salesforce_instance_url: str = ""
    salesforce_client_id: str = ""
    salesforce_client_secret: str = ""
    # Pull CRM status back: every N seconds, ask the CRM for the status of each open alert's
    # ticket; a ticket closed there closes the alert here (0 = off).
    crm_pull_interval_s: float = 30.0

    # When the care manager promises to call back, by alert level (minutes from now)
    callback_minutes_red: int = 30
    callback_minutes_amber: int = 120

    # Debug logging: backend.log plus a full per-call trace (logs/calls/<call_id>/)
    log_level: str = "INFO"
    log_dir: str = str(REPO_ROOT / "backend" / "logs")
    call_trace: bool = True  # trace.jsonl: every message in and out of each call
    call_trace_audio: bool = True  # caller.wav + agent.wav (synthetic demo data only)

    # Built frontend served by FastAPI in the single-service deploy (empty = not served)
    frontend_dist: str = ""

    # Cost estimate inputs (used from step 5 onwards)
    rate_audio_in_usd_per_min: float = 0.005
    rate_audio_out_usd_per_min: float = 0.018
    rate_telephony_inr_per_min: float = 1.2

    # Phone calls through Twilio (outbound): RozCare dials, Twilio streams the call audio to
    # /ws/twilio/{call_id} (Media Streams, G.711 mu-law 8 kHz). PUBLIC_BASE_URL is this
    # service's https URL, which Twilio must reach. Calls go only to numbers in
    # TWILIO_ALLOWED_TO (comma-separated; default TWILIO_TEST_TO), never to the synthetic seed
    # numbers, which could belong to real people.
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""
    twilio_phone_number: str = ""  # same as TWILIO_FROM_NUMBER (the name Twilio examples use)
    twilio_test_to: str = ""
    twilio_allowed_to: str = ""
    public_base_url: str = ""
    inr_per_usd: float = 88.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
