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

    # Origins split into a list; also the authorized parties for Clerk tokens.
    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
