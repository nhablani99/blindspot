import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]


# Load backend/.env into os.environ without overriding real env vars.
def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv(BACKEND_DIR / ".env")

# Tests never call Voyage by accident: the app under test sees no key, so it builds no embedder and
# search is keyword-only unless a test injects a fake. The real key is kept only for the opt-in live
# test (the live_voyage_key fixture), which skips itself without one.
_LIVE_VOYAGE_API_KEY = os.environ.get("VOYAGE_API_KEY", "").strip().strip("\"'") or None  # .env may quote it
os.environ["VOYAGE_API_KEY"] = ""


# ---------- Database fixtures (only used by tests that request `db`) ----------

from collections.abc import Iterator  # noqa: E402

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import Engine, make_url  # noqa: E402
from sqlmodel import Session  # noqa: E402

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://inbound:inbound@localhost:5433/inbound_test"
)


# Create the throwaway test database if it does not exist yet.
def _ensure_test_database(url: str) -> None:
    target = make_url(url)
    admin = create_engine(target.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": target.database}).scalar()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{target.database}"'))
    admin.dispose()


# Alembic config aimed at the test database.
def _alembic_config() -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.attributes["database_url"] = TEST_DATABASE_URL
    return cfg


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    """Test database migrated to head once per run; rolled back to base afterwards."""
    _ensure_test_database(TEST_DATABASE_URL)
    cfg = _alembic_config()
    command.downgrade(cfg, "base")  # start clean even if a previous run crashed
    command.upgrade(cfg, "head")
    eng = create_engine(TEST_DATABASE_URL)
    yield eng
    eng.dispose()
    command.downgrade(cfg, "base")


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    """A session inside a transaction that is rolled back after each test."""
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def live_voyage_key() -> str:
    """The real Voyage key from backend/.env, only when asked for with VOYAGE_LIVE=1: a live run uses real
    requests, and keys without a payment method get 3 a minute, so it must not run on every pytest.
    Run it with: VOYAGE_LIVE=1 ./venv/bin/pytest tests/test_assistant_search_live.py"""
    if os.environ.get("VOYAGE_LIVE") != "1":
        pytest.skip("live Voyage test: run with VOYAGE_LIVE=1")
    if not _LIVE_VOYAGE_API_KEY:
        pytest.skip("VOYAGE_API_KEY is not set: live Voyage test skipped")
    return _LIVE_VOYAGE_API_KEY
