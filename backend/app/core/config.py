from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    SUPABASE_URL: str = ""
    SUPABASE_SERVICE_KEY: str = ""

    GROQ_API_KEY: str = ""
    GROQ_MODEL: str = "qwen/qwen3.8-27b"

    OPENROUTER_API_KEY: str = ""
    OPENROUTER_MODEL: str = "nvidia/nemotron-3.5-lightning:free"

    EMBEDDING_MODEL: str = "intfloat/multilingual-e5-small"

    OPENWEATHER_API_KEY: str = ""
    OSRM_BASE_URL: str = "http://router.project-osrm.org"

    ALLOWED_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000"

    @property
    def allowed_origins_list(self) -> List[str]:
        origins = [
            origin.strip().rstrip("/")
            for origin in (self.ALLOWED_ORIGINS or "").split(",")
            if origin.strip() and origin.strip() != "*"
        ]
        return origins or ["http://localhost:3000", "http://127.0.0.1:3000"]


settings = Settings()
