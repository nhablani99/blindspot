from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://inbound:inbound@localhost:5433/inbound"
    # Comma-separated so Railway can set it as a single env var.
    cors_origins: str = "http://localhost:3000"

    clerk_secret_key: str | None = None
    # PEM public key from Clerk's dashboard; when set, tokens are verified without a network call.
    clerk_jwt_key: str | None = None
    anthropic_api_key: str | None = None
    elevenlabs_api_key: str | None = None
    # The example voice in ElevenLabs' text-to-speech docs; change it to any voice id on your account.
    elevenlabs_voice_id: str = "JBFqnCBsd6RMkjVDRZzb"
    elevenlabs_model_id: str = "eleven_multilingual_v2"  # the documented default model

    # Stockout forecasting (app/impact/): days from ETA to sellable stock, and the promo sales multiplier.
    impact_customs_buffer_days: int = 3
    impact_delivery_buffer_days: int = 1
    impact_promo_factor: float = 3.0

    # Origins split into a list; also the authorized parties for Clerk tokens.
    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
