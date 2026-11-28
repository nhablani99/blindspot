"""The LangGraph checkpointer: where a paused intake thread waits for the user's accept or reject.

PostgresSaver keeps its own tables (checkpoints, checkpoint_blobs, checkpoint_writes,
checkpoint_migrations), created by its setup() rather than by Alembic; alembic/env.py ignores them.
It writes on its own connection pool, so a checkpoint and the domain rows a node stages on the
request's session commit separately. The decision route treats the update's status as the truth
and falls back when the two disagree (see app/updates/routes.py).
"""

import logging
from dataclasses import dataclass
from functools import lru_cache

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from sqlalchemy.engine import make_url

from app.config import settings
from app.intake.linking import Link
from app.intake.schemas import ExtractedUpdate
from app.models import EventType

logger = logging.getLogger(__name__)

POOL_MAX_SIZE = 5  # one connection per in-flight intake run or decision is plenty for one process


# A serializer that revives only the types intake state holds. The default revives any importable
# class (with a warning), which turns write access to the checkpoint tables into code execution.
def checkpoint_serde() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=[ExtractedUpdate, Link, EventType])


@dataclass
class OpenSaver:
    saver: PostgresSaver
    pool: ConnectionPool

    # Close the saver's connection pool.
    def close(self) -> None:
        self.pool.close()


# A PostgresSaver on its own pool, with its tables created or migrated.
def open_postgres_saver(conninfo: str) -> OpenSaver:
    # PostgresSaver requires autocommit, dict rows, and no prepared statements (safe behind pgbouncer).
    pool = ConnectionPool(
        conninfo,
        max_size=POOL_MAX_SIZE,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        open=True,
    )
    saver = PostgresSaver(pool, serde=checkpoint_serde())
    saver.setup()
    return OpenSaver(saver, pool)


# psycopg's conninfo from the SQLAlchemy URL ("postgresql+psycopg://" -> "postgresql://").
def _conninfo(database_url: str) -> str:
    return make_url(database_url).set(drivername="postgresql").render_as_string(hide_password=False)


# The process-wide saver, opened at startup (app/main.py lifespan).
@lru_cache
def _shared_saver() -> OpenSaver:
    logger.info("checkpointer_open pool_max=%d", POOL_MAX_SIZE)
    return open_postgres_saver(_conninfo(settings.database_url))


# The checkpointer for routes; overridden in tests.
def get_checkpointer() -> BaseCheckpointSaver:
    return _shared_saver().saver


# Close the shared pool at shutdown, if it was ever opened.
def close_checkpointer() -> None:
    if _shared_saver.cache_info().currsize:
        _shared_saver().close()
        _shared_saver.cache_clear()
