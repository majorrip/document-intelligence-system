from collections.abc import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


_settings = get_settings()
engine = create_engine(_settings.database_url, pool_pre_ping=True, pool_size=10, max_overflow=20)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Any fixed number: every process that starts (API workers, RQ workers) takes this lock first.
INIT_LOCK_KEY = 0x646F63696E74  # "docint"


def init_db() -> None:
    """Create the extensions, tables and indexes. Idempotent and safe to run from many processes at once.

    On a fresh database the API and the workers start together; without the lock they race on
    CREATE EXTENSION / CREATE TABLE and all but one fail with a unique violation in the catalog.
    The transaction-level advisory lock makes them run one after another, and the lock is released
    when the transaction ends.
    """
    from . import models  # noqa: F401  (register tables)

    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": INIT_LOCK_KEY})
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        Base.metadata.create_all(conn)
        for stmt in models.EXTRA_DDL:
            conn.execute(text(stmt))
