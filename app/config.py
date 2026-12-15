from pathlib import Path
from typing import Literal
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore", env_ignore_empty=True)
    app_env: str = "local"
    public_base_url: str = "http://127.0.0.1:8017"
    database_url: str = "sqlite:///data/demo.sqlite3"
    salon_timezone: str = "Europe/Moscow"
    llm_provider: str = "gemini"
    niche_provider: Literal["openai", "gemini"] = "gemini"
    openai_api_key: str = ""
    niche_openai_model: str = "gpt-6-luna"
    niche_max_tool_calls: int = Field(default=3, ge=1, le=3)
    niche_debug_audit: bool = False
    gemini_api_key: str = ""
    gemini_mail_model: str = "gemini-3.5-flash-lite"
    gemini_research_model: str = "gemini-2.5-flash-lite"
    gemini_format_model: str = "gemini-3.5-flash-lite"
    live_llm_enabled: bool = False
    grounding_verified: bool = False
    gemini_rpm_limit: int = 0
    gemini_tpm_limit: int = 0
    gemini_rpd_limit: int = 0
    gemini_grounding_rpd_limit: int = 0
    gemini_daily_call_cap: int = 40
    rate_limit_hash_secret: str = ""
    elevenlabs_api_key: str = ""
    elevenlabs_agent_id: str = ""
    elevenlabs_tool_secret: str = ""
    elevenlabs_post_call_secret: str = ""
    live_voice_enabled: bool | None = None
    voice_safety_verified: bool = False
    elevenlabs_budget_period: str = ""
    salon_monthly_seconds_cap: int = 600
    salon_max_call_seconds: int = 120
    admin_token: str = ""
    vercel: str = ""

    @property
    def voice_mode(self) -> str:
        return "private" if self.elevenlabs_api_key else "public"

    @property
    def voice_ready(self) -> bool:
        # Empty switch means auto: an Agent ID is sufficient for a public call.
        # Explicit false remains an operator kill switch for both connection modes.
        return bool(
            self.elevenlabs_agent_id
            and self.live_voice_enabled is not False
            and self.salon_max_call_seconds == 120
        )

    @property
    def llm_ready(self) -> bool:
        return bool(
            self.live_llm_enabled
            and self.gemini_api_key
            and self.llm_provider == "gemini"
            and min(self.gemini_rpm_limit, self.gemini_tpm_limit, self.gemini_rpd_limit) > 0
        )
