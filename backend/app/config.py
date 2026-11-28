from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://inbound:inbound@localhost:5432/inbound"
    # Comma-separated so Railway can set it as a single env var.
    cors_origins: str = "http://localhost:3000"


settings = Settings()
