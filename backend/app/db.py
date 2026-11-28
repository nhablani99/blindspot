from collections.abc import Iterator

from sqlmodel import Session, create_engine

from app.config import settings

engine = create_engine(settings.database_url, pool_pre_ping=True)


# Yield a database session per request, closing it afterwards.
def get_session() -> Iterator[Session]:
    with Session(engine) as session:
        yield session
