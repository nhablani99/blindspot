from logging.config import fileConfig

from sqlalchemy import create_engine, pool
from sqlmodel import SQLModel

from alembic import context
from app import models  # noqa: F401  (registers every table on SQLModel.metadata)
from app.config import settings

config = context.config

if config.config_file_name is not None:
    # Keep loggers that already exist: migrations also run inside the test process (tests/conftest.py),
    # and the default would silence every app logger created before them.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = SQLModel.metadata

# LangGraph's PostgresSaver creates and migrates these itself (app/checkpoint.py).
CHECKPOINT_TABLES = frozenset({"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"})


# Leave the checkpointer's tables out of autogenerate and `alembic check`.
def include_name(name, type_, parent_names) -> bool:
    return not (type_ == "table" and name in CHECKPOINT_TABLES)


# Tests pass their own URL via config attributes; everything else uses settings.
def _database_url() -> str:
    return config.attributes.get("database_url") or settings.database_url


# Emit SQL to stdout without connecting (alembic upgrade --sql).
def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        include_name=include_name,
    )
    with context.begin_transaction():
        context.run_migrations()


# Apply migrations against a live database.
def run_migrations_online() -> None:
    engine = create_engine(_database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True, include_name=include_name)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
