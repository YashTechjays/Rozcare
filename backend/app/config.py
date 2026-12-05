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
    # Off by default: a fixed speech language_code can fight Hinglish code-switching.
    live_set_language_code: bool = False
    vad_rms_threshold: float = 500.0  # PCM16 RMS above which a frame counts as speech (TTFA timer)

    provider_name: str = "RozCare Care Partners"
    frontend_origin: str = "http://localhost:5173"
    timezone: str = "Asia/Kolkata"

    # Data: "firestore" in the cloud; "memory" (JSON file under data_dir) for local dev and tests.
    store_backend: str = "memory"
    firestore_database: str = "(default)"
    data_dir: str = str(REPO_ROOT / "backend" / ".data")

    # Ticketing (empty domain = Freshdesk sync disabled, shown as such in the console)
    freshdesk_domain: str = ""
    freshdesk_api_key: str = ""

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
    inr_per_usd: float = 88.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
