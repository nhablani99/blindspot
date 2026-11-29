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
    # Speech-to-text model for the assistant's mic (the model ElevenLabs' examples use).
    elevenlabs_stt_model_id: str = "scribe_v2"

    # Embeddings for the assistant's semantic email search. Without a key, search is keyword-only.
    voyage_api_key: str | None = None
    voyage_model: str = "voyage-4"  # Voyage's general-purpose model; 1024 dimensions by default
    # Rerank the merged search candidates with Voyage. Off by default: it is a second request per search,
    # and keys without a payment method get 3 requests a minute in total.
    rerank_enabled: bool = False
    voyage_rerank_model: str = "rerank-3"  # Voyage's current most accurate reranker
    # GET /api/search/debug and the /search-debug page: every stage of email search, for demos. Off by
    # default (and on Railway): it exposes scores and internals.
    search_debug_enabled: bool = False

    # Automatic reminders (app/agents/). Without a key, reminders are not sent (and not logged as sent).
    resend_api_key: str | None = None
    # Must be on a domain verified in Resend; resend.dev only delivers to the Resend account's own address.
    resend_from: str = "Blindspot <onboarding@resend.dev>"
    # Runs check_overdue_tasks every 5 minutes inside the API process; turn off for one-off scripts.
    scheduler_enabled: bool = True

    # Stockout forecasting (app/impact/): days from ETA to sellable stock, and the promo sales multiplier.
    impact_customs_buffer_days: int = 3
    impact_delivery_buffer_days: int = 1
    impact_promo_factor: float = 3.0

    # Origins split into a list; also the authorized parties for Clerk tokens.
    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
